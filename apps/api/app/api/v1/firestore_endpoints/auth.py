"""DATA_BACKEND=firestore: login/me/refresh, plus resident self-registration by email OTP
(matches apps/mobile's join.tsx). Admin registration-by-email and the OTP resident *login* path
are out of scope for the demo path: residents sign in with a password instead (also supported
by /login below), which the join/approve flow already sets at approval time."""
import secrets
from typing import Optional
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, EmailStr, Field

from app.core.config import settings
from app.core.exceptions import AuthenticationError, BadRequestError, TooManyRequestsError
from app.core.rate_limit import hit
from app.core.security import create_access_token, create_refresh_token, decode_token
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user
from app.firestore_db.notifications import notify_admin_first_login, notify_admin_new_signup, send_registration_received_email
from app.integrations.email import get_email_provider, mask_email
from app.schemas.auth import LoginRequest, RefreshRequest, TokenResponse
from app.schemas.common import APIResponse
from app.schemas.user import PropertySummary, RoleRead, UserProfile

router = APIRouter()


class RegisterOtpVerify(BaseModel):
    phone: str = Field(min_length=10, max_length=15)
    otp: str = Field(min_length=4, max_length=10)

ROLE_DISPLAY = {
    "SUPER_ADMIN": "Owner", "PROPERTY_MANAGER": "Manager", "STAFF": "Staff",
    "KITCHEN": "Kitchen", "RESIDENT": "Resident",
}


def _profile(doc: dict) -> UserProfile:
    role_name = doc["role_name"]
    properties = [PropertySummary(id=pid, name="", code="", property_type="PG", city="", is_active=True)
                  for pid in (doc.get("property_ids") or [])]
    return UserProfile(
        id=doc["id"], company_id=doc["company_id"], full_name=doc.get("full_name") or "",
        email=doc.get("email"), phone=doc.get("phone") or "",
        # Firestore roles are string constants, not DB rows with a real UUID (unlike the Postgres
        # path) -- RoleRead.id is shared with that path, so derive a stable UUID from the name.
        role=RoleRead(id=uuid.uuid5(uuid.NAMESPACE_DNS, role_name), name=role_name,
                      display_name=ROLE_DISPLAY.get(role_name, role_name),
                      permissions=[], is_system_role=True),
        allowed_properties=properties, is_active=doc.get("is_active", True), is_verified=doc.get("is_verified", True),
        approval_status="APPROVED", created_at=doc.get("created_at") or "2026-01-01T00:00:00Z",
    )


def _tokens(doc: dict) -> TokenResponse:
    access = create_access_token(subject=doc["id"], claims={"role": doc["role_name"]})
    refresh = create_refresh_token(subject=doc["id"])
    return TokenResponse(access_token=access, refresh_token=refresh, token_type="bearer",
                          expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, user=_profile(doc))


@router.post("/login", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def login(payload: LoginRequest):
    doc = repo.authenticate(payload.identifier, payload.password)
    if not doc:
        raise AuthenticationError("Incorrect email/phone or password.")
    if doc.get("role_name") == "RESIDENT":
        resident = repo.get_resident_by_user_id(doc["id"])
        if resident and not resident.get("first_login_notified"):
            notify_admin_first_login(resident)
            repo.mark_first_login_notified(resident["id"])
    return APIResponse(success=True, message="Signed in.", data=_tokens(doc))


@router.post("/refresh", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def refresh_token(payload: RefreshRequest):
    try:
        claims = decode_token(payload.refresh_token)
    except Exception:
        raise AuthenticationError("Invalid or expired refresh token.")
    if claims.get("type") != "refresh":
        raise AuthenticationError("Invalid token type.")
    doc = repo.get_user(claims["sub"])
    if not doc or not doc.get("is_active"):
        raise AuthenticationError("Account is no longer active.")
    return APIResponse(success=True, message="Refreshed.", data=_tokens(doc))


@router.post("/logout", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def logout():
    return APIResponse(success=True, message="Signed out.", data={})


@router.get("/me", response_model=APIResponse[UserProfile], status_code=status.HTTP_200_OK)
def get_current_user_profile(current_user: FSUser = Depends(get_current_fs_user)):
    doc = repo.get_user(current_user.id)
    return APIResponse(success=True, message="Current user.", data=_profile(doc))


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


@router.post("/change-password", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def change_password(payload: ChangePasswordRequest, current_user: FSUser = Depends(get_current_fs_user)):
    from app.core.security import verify_password

    doc = repo.get_user(current_user.id)
    if not doc or not verify_password(payload.current_password, doc["password_hash"]):
        raise AuthenticationError("Current password is incorrect.")
    repo.set_user_password(current_user.id, payload.new_password)
    return APIResponse(success=True, message="Password changed.", data={})


class PasswordOtpRequest(BaseModel):
    email: EmailStr


class PasswordResetWithOtp(BaseModel):
    email: EmailStr
    otp: str = Field(min_length=4, max_length=10)
    new_password: str = Field(min_length=8)


@router.post("/change-password/request-otp", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def request_password_change_otp(payload: PasswordOtpRequest):
    """First-time 'set your password' and 'forgot password' both land here. Answers the same way
    whether or not the email has an account, so this screen can't be used to find out who lives
    in the PG -- matching the Postgres path's request_password_change_otp."""
    norm_email = payload.email.strip().lower()
    wait = hit(f"fs-pwd-otp-request:{norm_email}", 1, 60)
    if wait:
        raise TooManyRequestsError(f"Please wait {wait} seconds before requesting a new code.")
    user = repo.get_user_by_email(norm_email)
    # Owner/manager/staff/kitchen accounts are provisioned directly in the database and must
    # never be reachable through this self-service flow -- only residents sign themselves up,
    # so only residents may set/reset a password this way. Staying silent (same generic
    # response either way) keeps this screen from revealing who has which kind of account.
    if user and user.get("is_active") and user.get("role_name") == "RESIDENT":
        otp = f"{secrets.randbelow(1_000_000):06d}"
        repo.save_password_otp(norm_email, otp, expires_minutes=15)
        get_email_provider().send_email(
            norm_email, "Your Smart Group PGs verification code",
            f"Your verification code is {otp}. It expires in 15 minutes.",
        )
    return APIResponse(success=True, message="If that email has an account, a code was sent.",
                        data={"email": norm_email, "email_masked": mask_email(norm_email)})


@router.post("/change-password/reset-with-otp", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def reset_password_with_otp(payload: PasswordResetWithOtp):
    norm_email = payload.email.strip().lower()
    wait = hit(f"fs-pwd-otp-verify:{norm_email}", 5, 900)
    if wait:
        raise TooManyRequestsError(f"Too many attempts. Please wait {wait // 60 + 1} minutes and request a new code.")
    record = repo.get_password_otp(norm_email)
    if not record or not secrets.compare_digest(str(record.get("otp") or ""), payload.otp):
        raise AuthenticationError("Incorrect or expired code.")
    try:
        expires = datetime.fromisoformat(record["expires_at"]) if record.get("expires_at") else None
    except ValueError:
        expires = None
    if not expires or datetime.now(timezone.utc) > expires:
        repo.clear_password_otp(norm_email)
        raise AuthenticationError("Incorrect or expired code.")
    user = repo.get_user_by_email(norm_email)
    if not user or user.get("role_name") != "RESIDENT":
        raise AuthenticationError("Incorrect or expired code.")
    repo.set_user_password(user["id"], payload.new_password)
    repo.clear_password_otp(norm_email)
    return APIResponse(success=True, message="Password updated.", data={})


@router.get("/resident/properties", status_code=status.HTTP_200_OK)
def resident_join_properties():
    """Unauthenticated: which homes a prospective resident can pick on the Join screen."""
    props = repo.list_all_active_properties()
    return [{"id": p["id"], "name": p["name"], "city": p.get("city")} for p in props]


@router.post("/resident/register/otp/request", status_code=status.HTTP_200_OK)
async def request_resident_registration_otp(request: Request):
    """Multipart form (matches join.tsx's FormData, KYC doc files included but not stored in
    this demo path — see module docstring). Emails a 6-digit code to the address given."""
    form = await request.form()
    data = {k: v for k, v in form.items() if isinstance(v, str)}
    phone = "".join(ch for ch in str(data.get("primary_phone", "")) if ch.isdigit())[-10:]
    email = str(data.get("email", "")).strip().lower()
    if len(phone) != 10 or "@" not in email:
        raise BadRequestError("A valid phone number and email are required.")
    wait = hit(f"fs-reg-otp-request:{phone}", 1, 60)
    if wait:
        raise TooManyRequestsError(f"Please wait {wait} seconds before requesting a new code.")
    otp = f"{secrets.randbelow(1_000_000):06d}"
    repo.save_pending_registration(phone, otp, {**data, "primary_phone": phone, "email": email})
    get_email_provider().send_email(email, "Your Smart Group PGs verification code", f"Your verification code is {otp}. It expires in 15 minutes.")
    return {"email_masked": mask_email(email)}


@router.post("/resident/register/otp/verify", status_code=status.HTTP_200_OK)
def verify_resident_registration_otp(payload: RegisterOtpVerify):
    phone = "".join(ch for ch in payload.phone if ch.isdigit())[-10:]
    wait = hit(f"fs-reg-otp-verify:{phone}", 5, 900)
    if wait:
        raise TooManyRequestsError(f"Too many attempts. Please wait {wait // 60 + 1} minutes and request a new code.")
    pending = repo.get_pending_registration(phone)
    if not pending or not secrets.compare_digest(str(pending.get("otp") or ""), payload.otp):
        raise AuthenticationError("Incorrect or expired code.")
    created_at = pending.get("created_at")
    try:
        created = datetime.fromisoformat(created_at) if created_at else None
    except ValueError:
        created = None
    if not created or datetime.now(timezone.utc) - created > timedelta(minutes=15):
        repo.clear_pending_registration(phone)
        raise AuthenticationError("Incorrect or expired code.")
    d = pending["data"]
    prop = repo.get_property(d.get("property_id", "")) or {}
    resident = repo.request_resident_signup(
        company_id=prop.get("company_id", ""), property_id=d.get("property_id", ""),
        property_name=prop.get("name", ""), full_name=d.get("full_name", ""), phone=phone, email=d.get("email"),
        extra={"date_of_birth": d.get("date_of_birth"), "gender": d.get("gender"),
               "occupation": d.get("occupation"), "emergency_contact": d.get("emergency_contact")},
    )
    repo.clear_pending_registration(phone)
    send_registration_received_email(resident)
    notify_admin_new_signup(resident)
    return APIResponse(success=True, message="Registered. Pending owner approval.", data={"resident_id": resident["id"]})


class ResidentOtpRequest(BaseModel):
    phone: str = Field(min_length=10, max_length=15)


class ResidentOtpVerify(BaseModel):
    phone: str = Field(min_length=10, max_length=15)
    otp: str = Field(min_length=4, max_length=10)


def _resident_user_by_phone(phone: str) -> Optional[dict]:
    """The resident's login plus the email to send codes to. The owner can edit a resident's email
    on the resident record after the login was made, so fall back to that address."""
    user = repo.get_user_by_email(phone)  # login_index is keyed by email, phone and username alike
    if not user or not user.get("is_active") or user.get("role_name") != "RESIDENT":
        return None
    if not user.get("email"):
        resident = repo.get_resident_by_user_id(user["id"]) or {}
        user = {**user, "email": resident.get("email")}
    return user if user.get("email") else None


@router.post("/resident/login/otp/request", status_code=status.HTTP_200_OK)
def request_resident_login_otp(payload: ResidentOtpRequest):
    """Resident sign-in without a password: a 6-digit code goes to the email on their account.
    Answers the same way for unknown numbers, so it can't be used to find out who lives here."""
    phone = "".join(ch for ch in payload.phone if ch.isdigit())[-10:]
    wait = hit(f"fs-login-otp-request:{phone}", 1, 60)
    if wait:
        raise TooManyRequestsError(f"Please wait {wait} seconds before requesting a new code.")
    user = _resident_user_by_phone(phone)
    masked = None
    if user:
        otp = f"{secrets.randbelow(1_000_000):06d}"
        repo.save_password_otp(f"login-{phone}", otp, expires_minutes=10)
        get_email_provider().send_email(user["email"], "Your Smart Group PGs sign-in code",
                                        f"Your sign-in code is {otp}. It expires in 10 minutes.")
        masked = mask_email(user["email"])
    return APIResponse(success=True, message="If that number has an account, a code was sent.",
                        data={"email_masked": masked or "the email on your account"})


@router.post("/resident/login/otp/verify", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def verify_resident_login_otp(payload: ResidentOtpVerify):
    phone = "".join(ch for ch in payload.phone if ch.isdigit())[-10:]
    wait = hit(f"fs-login-otp-verify:{phone}", 5, 900)
    if wait:
        raise TooManyRequestsError(f"Too many attempts. Please wait {wait // 60 + 1} minutes and request a new code.")
    key = f"login-{phone}"
    record = repo.get_password_otp(key)
    try:
        expires = datetime.fromisoformat(record["expires_at"]) if record and record.get("expires_at") else None
    except ValueError:
        expires = None
    if not record or not expires or datetime.now(timezone.utc) > expires \
            or not secrets.compare_digest(str(record.get("otp") or ""), payload.otp.strip()):
        raise AuthenticationError("Incorrect or expired code.")
    user = _resident_user_by_phone(phone)
    if not user:
        raise AuthenticationError("Incorrect or expired code.")
    repo.clear_password_otp(key)
    return APIResponse(success=True, message="Signed in.", data=_tokens(user))
