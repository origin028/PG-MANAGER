"""DATA_BACKEND=firestore: login/me/refresh, plus resident self-registration by email OTP
(matches apps/mobile's join.tsx). Admin registration-by-email and the OTP resident *login* path
are out of scope for the demo path: residents sign in with a password instead (also supported
by /login below), which the join/approve flow already sets at approval time."""
import re
import secrets
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field

from app.core.config import settings
from app.core.logging import logger
from app.core.exceptions import (
    AuthenticationError, BadRequestError, ConflictError, PermissionDeniedError, PGException, TooManyRequestsError,
)
from app.core.rate_limit import (
    auth_throttle, clear_failures, client_ip, failures_left, hit, lockout_seconds_remaining, record_failure,
)
from app.core.security import create_access_token, create_refresh_token, decode_token, verify_password
from app.core.password_policy import ensure_staff_password
from app.firestore_db import kyc, privacy, repo, staff_links
from app.firestore_db.auth_deps import FSUser, get_current_fs_user, refuse_unless_current_resident, security
from app.firestore_db.notifications import notify_admin_first_login, notify_admin_new_signup, send_registration_received_email
from app.integrations.email import get_email_provider, mask_email
from app.schemas.auth import (
    LoginRequest,
    PasswordLinkCheck,
    PasswordLinkRequest,
    PasswordLinkSet,
    RefreshRequest,
    TokenResponse,
)
from app.schemas.common import APIResponse
from app.schemas.user import PropertySummary, RoleRead, UserProfile
from app.services import password_links

router = APIRouter(dependencies=[Depends(auth_throttle)])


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


def _tokens(doc: dict, session: Optional[dict]) -> TokenResponse:
    if not session:
        raise AuthenticationError("Your session has ended. Please sign in again.")
    access = create_access_token(subject=doc["id"], claims={"role": doc["role_name"], "sid": session["sid"]})
    refresh = create_refresh_token(subject=doc["id"], claims=session)
    return TokenResponse(access_token=access, refresh_token=refresh, token_type="bearer",
                          expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, user=_profile(doc))


def _locked(wait: int) -> PGException:
    return PGException(status_code=429, message=f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s).",
                       code="ACCOUNT_LOCKED", details={"retry_after_seconds": wait})


def _verify_account_password(user: dict, password: str, limit: Optional[int] = None) -> bool:
    """Password check with a per-account limit, shared by every server. The attempt is counted before the check,
    so parallel guesses can't slip past the limit, and the count is wiped by a correct password. It is the
    ceiling across all addresses; the tighter per-address limit is in login()."""
    bucket = f"login:{user['id']}"
    if settings.RATE_LIMIT_ENABLED:
        wait = repo.count_attempt(bucket, limit or settings.LOGIN_MAX_ATTEMPTS_PER_ACCOUNT, settings.LOGIN_LOCKOUT_MINUTES * 60)
        if wait:
            raise _locked(wait)
    if not verify_password(password, user["password_hash"]):
        return False
    if settings.RATE_LIMIT_ENABLED:
        repo.clear_attempts(bucket)
    return True


def _refuse_default_password(user: dict, password: str) -> None:
    """The old bootstrap gave the owner "admin", and residents used to start with their own mobile
    number: both are public knowledge, so they prove nothing and no longer open the account."""
    if not repo.is_default_password(user, password):
        return
    if user.get("role_name") != "RESIDENT":
        how = "Tap 'Forgot password?' and we'll email you a link to create your own."
    elif user.get("email"):
        how = "Sign in with the code we email you, or tap 'Forgot password' to choose a new one."
    else:
        how = "Ask your PG to set a new password for you."
    raise PGException(status_code=403, code="PASSWORD_RESET_REQUIRED",
                      message=f"This account still has its original password, which is no longer accepted. {how}")


def _refuse_ended_password(user: dict) -> None:
    if repo.password_has_ended(user):
        raise PGException(status_code=403, code="PASSWORD_RESET_REQUIRED",
                          message="That password no longer works. Use the link we emailed you to create your own, or tap "
                                  "'Forgot password?' for a new link.")


@router.post("/login", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def login(payload: LoginRequest, request: Request):
    # Wrong tries lock this account from this address first (5), so a stranger can't lock out the kitchen
    # mid-meal; the account as a whole locks only after many more (LOGIN_MAX_ATTEMPTS_PER_ACCOUNT).
    account_key = f"login:{repo.normalize_identifier(payload.identifier)}"
    lock_key = f"{account_key}|{client_ip(request)}"
    per_account = settings.LOGIN_MAX_ATTEMPTS_PER_ACCOUNT
    if settings.RATE_LIMIT_ENABLED and (wait := lockout_seconds_remaining(lock_key) or lockout_seconds_remaining(account_key, per_account)):
        raise _locked(wait)

    def wrong() -> AuthenticationError:
        record_failure(lock_key)
        record_failure(account_key)
        left = failures_left(lock_key)
        warn = (f" {left} more wrong {'try' if left == 1 else 'tries'} will lock sign-in here for "
                f"{settings.LOGIN_LOCKOUT_MINUTES} minutes.") if settings.RATE_LIMIT_ENABLED and 0 < left <= 2 else ""
        # Said the same way to everyone, so it never reveals who has signed up.
        return AuthenticationError("Incorrect email/phone or password. Just signed up? You can sign in once your PG "
                                   "approves you; they will email you." + warn)

    doc = repo.get_user_by_email(payload.identifier)
    if not doc:
        repo.authenticate(payload.identifier, payload.password)  # takes as long as a real check
        raise wrong()
    if not _verify_account_password(doc, payload.password) or not doc.get("is_active"):
        raise wrong()
    clear_failures(lock_key)
    clear_failures(account_key)
    _refuse_default_password(doc, payload.password)
    _refuse_ended_password(doc)
    # Only when the app says so: "admin_web" is also what an older resident app ends up with by saying nothing.
    if doc.get("role_name") == "RESIDENT" and "client_type" in payload.model_fields_set and payload.client_type.startswith("admin"):
        raise PermissionDeniedError("This is the staff app. Please sign in on the resident app or website instead.")
    resident = refuse_unless_current_resident(doc)
    tokens = _tokens(doc, repo.start_session(doc))
    _note_first_login(resident)
    return APIResponse(success=True, message="Signed in.", data=tokens)


def _note_first_login(resident: Optional[dict]) -> None:
    if resident and not resident.get("first_login_notified"):
        notify_admin_first_login(resident)
        repo.mark_first_login_notified(resident["id"])


@router.post("/refresh", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def refresh_token(payload: RefreshRequest):
    try:
        claims = decode_token(payload.refresh_token)
    except Exception:
        raise AuthenticationError("Invalid or expired refresh token.")
    if claims.get("type") != "refresh":
        raise AuthenticationError("Invalid token type.")
    # Per account, not only per address: a whole PG can share one router.
    if settings.RATE_LIMIT_ENABLED and (wait := hit(f"fs-refresh:{claims['sub']}", 60, 60)):
        raise TooManyRequestsError(f"Too many requests. Try again in {wait} seconds.")
    doc = repo.get_user(claims["sub"])
    if not doc or not doc.get("is_active"):
        raise AuthenticationError("Account is no longer active.")
    refuse_unless_current_resident(doc)
    if not claims.get("sid") and doc["role_name"] != "RESIDENT" and repo.has_published_password(doc):
        raise AuthenticationError("Please sign in again.")  # a session opened with the published password
    if repo.password_has_ended(doc):
        raise AuthenticationError("Please sign in again.")
    return APIResponse(success=True, message="Refreshed.", data=_tokens(doc, repo.rotate_session(claims)))


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None
    device_token: Optional[str] = Field(default=None, max_length=255)  # this phone's push token, to stop its alerts


@router.post("/logout", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def logout(payload: Optional[LogoutRequest] = None,
           credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)):
    """Ends the session behind whichever tokens are sent. Always succeeds: the app signs out regardless."""
    for token in (payload.refresh_token if payload else None, credentials.credentials if credentials else None):
        try:
            claims = decode_token(token) if token else None
        except Exception:
            continue
        if claims:
            repo.end_session(claims)
    if payload and payload.device_token:
        from app.firestore_db import ops

        try:
            ops.forget_device_token(payload.device_token)
        except Exception as exc:  # noqa: BLE001 -- signing out always succeeds
            logger.warning(f"[auth] push token not removed at sign-out: {type(exc).__name__}")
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
    """Ends every session, this one included: the reason to change a password is often that someone
    else has the session. The reply carries new tokens so this device can carry on."""
    doc = repo.get_user(current_user.id)
    if not doc or not _verify_account_password(doc, payload.current_password, settings.LOGIN_MAX_ATTEMPTS):  # signed in already: 5 tries
        raise AuthenticationError("Current password is incorrect.")
    if doc.get("password_ends_at"):
        # Someone else may know the current one, so it can't be used to pick the next.
        raise BadRequestError("We emailed the owner a link to create a new password. Please use that link, or sign out and "
                              "tap 'Forgot password?' to get another one.")
    if doc["role_name"] in password_links.STAFF_ROLES:
        ensure_staff_password(payload.new_password, (doc.get("full_name"), doc.get("email"), doc.get("phone"), doc.get("username")))
    repo.ensure_password_allowed(doc, payload.new_password)
    repo.set_user_password(current_user.id, payload.new_password)
    repo.write_audit("PASSWORD_CHANGED", company_id=doc["company_id"], resource_id=doc["id"], actor={"id": doc["id"], "name": doc.get("full_name")})
    fresh = repo.get_user(current_user.id)
    tokens = _tokens(fresh, repo.start_session(fresh))
    return APIResponse(success=True, message="Password changed.", data={
        "access_token": tokens.access_token, "refresh_token": tokens.refresh_token,
        "token_type": "bearer", "expires_in": tokens.expires_in})


@router.post("/sign-out-everywhere", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def sign_out_everywhere(current_user: FSUser = Depends(get_current_fs_user)):
    """For a lost or shared phone: ends every session, then starts a new one for this device so the person
    stays signed in here. Changing the password is still what stops someone who knows it."""
    doc = repo.get_user(current_user.id)
    if not doc:
        raise AuthenticationError("Please sign in again.")
    repo.revoke_sessions(current_user.id)
    repo.write_audit("SIGNED_OUT_EVERYWHERE", company_id=doc["company_id"], resource_id=doc["id"],
                     actor={"id": doc["id"], "name": doc.get("full_name")})
    fresh = repo.get_user(current_user.id)
    tokens = _tokens(fresh, repo.start_session(fresh))
    return APIResponse(success=True, message="Signed out of every other device.", data={
        "access_token": tokens.access_token, "refresh_token": tokens.refresh_token,
        "token_type": "bearer", "expires_in": tokens.expires_in})


# Two daily budgets: anyone can ask for a sign-up code, so sign-ups must never use up the codes that let
# residents sign in or reset their password.
_DAILY_MAIL = {
    "signup": ("otp-mail:all", "SIGNUP_EMAILS_DAILY", "sign-up", "Sign-up code emails paused for today",
               "New residents can't get a sign-up code until tomorrow. If this was not expected, someone may be "
               "misusing the sign-up form."),
    "login": ("otp-mail:login-all", "LOGIN_CODE_EMAILS_DAILY", "sign-in and password reset",
              "Sign-in code emails paused for today",
              "Residents can still sign in with their password. If this was not expected, someone may be "
              "asking for codes for many accounts."),
}


def _mail_wait(email: str, company_id: Optional[str] = None, *, signup: bool = False) -> int:
    """Codes per inbox, whatever phone or screen asked for them, and for the whole server per day (sign-up
    codes and sign-in/reset codes each have their own day's budget). Protects the inbox and the mail quota.
    The sign-in and reset screens stay silent when it is reached: an error there would reveal that the
    account exists."""
    if not settings.RATE_LIMIT_ENABLED:
        return 0
    if wait := repo.count_attempt(f"otp-mail:{email}", 6, 3600):
        return wait
    kind = "signup" if signup else "login"
    counter, setting = _DAILY_MAIL[kind][:2]
    if wait := repo.count_attempt(counter, getattr(settings, setting), 86400):
        _daily_mail_cap_reached(company_id, kind)
    return wait


def _daily_mail_cap_reached(company_id: Optional[str], kind: str) -> None:
    """Logged every time, and the owner is told once a day per budget: those codes stop until the day is over."""
    from app.core.logging import logger
    from app.firestore_db import ops

    counter, setting, what, title, advice = _DAILY_MAIL[kind]
    limit = getattr(settings, setting)
    logger.error("Daily limit of %s %s code emails reached; no more are sent today (%s).", limit, what, setting)
    if company_id and not repo.count_attempt(f"{counter}:cap-alert", 1, 86400):
        ops.notify_owners(company_id, kind="SYSTEM", title=title,
                          body=f"The app sent {limit} {what} code emails today, its daily limit ({setting}). {advice}",
                          dedupe_key=f"otp-mail-cap:{kind}")


def _limit_code_guesses(key: str, user: Optional[dict] = None) -> None:
    """Guesses per account across codes, so asking for a new code doesn't buy more of them. Known
    accounts are counted in Firestore too, which survives a restart."""
    wait = hit(key, 5, 900)
    if not wait and user and settings.RATE_LIMIT_ENABLED:
        wait = repo.count_attempt(f"otp-guess:{user['id']}", 10, 3600)
    if wait:
        raise TooManyRequestsError(f"Too many attempts. Please wait {wait // 60 + 1} minutes and request a new code.")


class PasswordOtpRequest(BaseModel):
    email: EmailStr


class PasswordResetWithOtp(BaseModel):
    email: EmailStr
    otp: str = Field(min_length=4, max_length=10)
    new_password: str = Field(min_length=8)


@router.post("/password-link/request", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
async def request_password_link(payload: PasswordLinkRequest):
    """Staff "Forgot password?": emails a one-time link. Residents use the 6-digit code instead."""
    identifier = repo.normalize_identifier(payload.identifier)
    data = await password_links.request_link(identifier, lambda: staff_links.send_if_staff(identifier))
    return APIResponse(success=True, message=password_links.REQUESTED, data=data)


@router.post("/password-link/check", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def check_password_link(payload: PasswordLinkCheck):
    """Lets the page say at once that a link has expired, and whose login it is for."""
    user = staff_links.user_for(payload.token)
    refuse_unless_current_resident(user)
    return APIResponse(success=True, message="This link works.", data={"email": user["email"], "role": user["role_name"]})


@router.post("/password-link/set", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def set_password_by_link(payload: PasswordLinkSet):
    refuse_unless_current_resident(staff_links.user_for(payload.token))  # someone who has moved out gets nothing
    user = staff_links.use(payload.token, payload.new_password)
    return APIResponse(success=True, message="Password created.", data=_tokens(user, repo.start_session(user)))


@router.post("/change-password/request-otp", response_model=APIResponse[dict], status_code=status.HTTP_200_OK)
def request_password_change_otp(payload: PasswordOtpRequest):
    """First-time 'set your password' and 'forgot password' both land here. Answers the same way
    whether or not the email has an account, so this screen can't be used to find out who lives
    in the PG -- matching the Postgres path's request_password_change_otp."""
    norm_email = payload.email.strip().lower()
    password_links.ensure_email_works()
    wait = hit(f"fs-pwd-otp-request:{norm_email}", 1, 60)
    if wait:
        raise TooManyRequestsError(f"Please wait {wait} seconds before requesting a new code.")
    user = repo.get_user_by_email(norm_email)
    # Six digits are enough for a resident's own account. An owner's login opens everybody's data, so
    # owners, managers and staff get a one-time link instead (older apps still ask for it here). Sent
    # in the background, and with the same reply, so this screen doesn't reveal who has which account.
    if staff_links.is_staff(user):
        password_links.in_background(lambda: staff_links.send_if_staff(norm_email))
    if user and user.get("is_active") and user.get("role_name") == "RESIDENT" and not _mail_wait(norm_email, user.get("company_id")):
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
    user = repo.get_user_by_email(norm_email)
    _limit_code_guesses(f"fs-pwd-otp-verify:{norm_email}", user)
    if not user or not user.get("is_active") or user.get("role_name") != "RESIDENT":
        raise AuthenticationError("Incorrect or expired code.")
    repo.ensure_password_allowed(user, payload.new_password)
    if not repo.consume_password_otp(norm_email, payload.otp):
        raise AuthenticationError("Incorrect or expired code.")
    repo.set_user_password(user["id"], payload.new_password)
    repo.clear_login_locks(user)
    repo.write_audit("PASSWORD_RESET_BY_CODE", company_id=user["company_id"], resource_id=user["id"])
    return APIResponse(success=True, message="Password updated.", data={})


@router.get("/resident/properties", status_code=status.HTTP_200_OK)
def resident_join_properties():
    """Unauthenticated: which homes a prospective resident can pick on the Join screen."""
    props = repo.list_all_active_properties()
    return [{"id": p["id"], "name": p["name"], "city": p.get("city")} for p in props]


REGISTRATION_FIELDS = ("primary_phone", "email", "full_name", "property_id", "date_of_birth", "gender", "occupation",
                       "emergency_contact")
ADDRESS_FIELDS = ("house_flat_no", "street", "landmark", "city", "state", "pincode")


def _joinable_property(property_id: str) -> dict:
    prop = repo.get_property(property_id) if re.fullmatch(r"[\w-]{1,64}", property_id) else None
    if not prop or not prop.get("company_id") or prop.get("is_active") is False:
        raise BadRequestError("Pick the home you are joining.")
    return prop


@router.post("/resident/register/otp/request", status_code=status.HTTP_200_OK)
async def request_resident_registration_otp(request: Request):
    """Multipart form (matches join.tsx's FormData). Emails a 6-digit code to the address given; the
    details and ID photos are held until that code comes back."""
    password_links.ensure_email_works()
    form = await request.form(max_files=10, max_fields=40)
    # "<" and ">" are dropped, not refused: nobody needs them in a name or address, and without them nothing
    # typed here can become markup in an email, a receipt PDF or a web page later.
    data = {k: " ".join(v.replace("<", " ").replace(">", " ").split()) for k, v in form.items()
            if k in REGISTRATION_FIELDS + ADDRESS_FIELDS and isinstance(v, str)}
    phone = "".join(ch for ch in str(data.get("primary_phone", "")) if ch.isdigit())[-10:]
    email = str(data.get("email", "")).strip().lower()
    if len(phone) != 10 or not re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+", email) or len(email) > 254:
        raise BadRequestError("A valid phone number and email are required.")
    if not 2 <= len(data.get("full_name", "")) <= 150 or any(len(v) > 255 for v in data.values()):
        raise BadRequestError("Enter your full name, and keep each answer under 255 characters.")
    emergency_digits = "".join(ch for ch in str(data.get("emergency_contact", "")) if ch.isdigit())
    if len(emergency_digits) >= 10 and emergency_digits[-10:] == phone:
        raise BadRequestError("Emergency mobile number must be different from the main mobile number.")
    if data.get("date_of_birth"):
        kyc.check_birth_date(data["date_of_birth"])
    photos = await kyc.read_photos(form)
    consent = privacy.photo_consent(photos, form.get("consent_version"))  # the "I agree" box ticked before sending ID photos
    prop = await run_in_threadpool(_joinable_property, data.get("property_id", ""))
    # One address may not use up the day's sign-up emails for every PG (SIGNUP_EMAILS_DAILY is shared).
    if settings.RATE_LIMIT_ENABLED and (wait := await run_in_threadpool(repo.count_attempt, f"signup-mail-ip:{client_ip(request)}", 40, 86400)):
        raise TooManyRequestsError(f"Too many sign-ups from this connection today. Try again in {wait // 3600 + 1} hours, or use mobile data.")
    if await run_in_threadpool(repo.signup_waiting, prop["company_id"], phone):
        raise ConflictError("A sign-up with this mobile number is already waiting for approval. If it wasn't you, contact the PG.")
    wait = hit(f"fs-reg-otp-request:{phone}", 1, 60)
    if wait:
        raise TooManyRequestsError(f"Please wait {wait} seconds before requesting a new code.")
    if wait := _mail_wait(email, prop["company_id"], signup=True):
        raise TooManyRequestsError(f"Too many codes requested. Try again in {wait // 60 + 1} minutes.")
    otp = f"{secrets.randbelow(1_000_000):06d}"
    photos_key = await run_in_threadpool(kyc.hold_photos, photos) if photos else ""
    repo.save_pending_registration(phone, otp, {**data, **consent, "primary_phone": phone, "email": email, "photos_key": photos_key})
    get_email_provider().send_email(email, "Your Smart Group PGs verification code", f"Your verification code is {otp}. It expires in 15 minutes.")
    return {"email_masked": mask_email(email)}


@router.post("/resident/register/otp/verify", status_code=status.HTTP_200_OK)
def verify_resident_registration_otp(payload: RegisterOtpVerify):
    phone = "".join(ch for ch in payload.phone if ch.isdigit())[-10:]
    _limit_code_guesses(f"fs-reg-otp-verify:{phone}")
    d = repo.consume_pending_registration(phone, payload.otp)
    if not d:
        raise AuthenticationError("Incorrect or expired code.")
    photos = kyc.take_photos(d["photos_key"]) if d.get("photos_key") else {}
    if repo.identifier_in_use(phone):
        raise ConflictError("This mobile number is already registered. Please log in instead.")
    if repo.identifier_in_use(d["email"]):
        raise ConflictError("This email address is already registered.")
    prop = _joinable_property(d.get("property_id", ""))
    resident = repo.request_resident_signup(
        company_id=prop["company_id"], property_id=prop["id"],
        property_name=prop.get("name", ""), full_name=d.get("full_name", ""), phone=phone, email=d.get("email"),
        extra={"date_of_birth": d.get("date_of_birth"), "gender": d.get("gender"),
               "occupation": d.get("occupation"), "emergency_contact": d.get("emergency_contact"),
               **{k: d.get(k) for k in ADDRESS_FIELDS},
               **{k: d[k] for k in ("kyc_consent_version", "kyc_consent_at") if d.get(k)}},
        photos=photos,
    )
    send_registration_received_email(resident)
    notify_admin_new_signup(resident)
    return APIResponse(success=True, message="Registered. Pending owner approval.", data={"resident_id": resident["id"]})


class ResidentOtpRequest(BaseModel):
    """The code always goes to the email. The app sends the email; older app versions send the phone,
    which only finds the account (no SMS is ever sent)."""
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, max_length=15)


class ResidentOtpVerify(ResidentOtpRequest):
    otp: str = Field(min_length=4, max_length=10)


def _login_key(payload: ResidentOtpRequest) -> str:
    """The account a sign-in code is for: the email, or for older apps the last 10 digits of the phone."""
    if payload.email:
        return str(payload.email).strip().lower()
    digits = "".join(ch for ch in (payload.phone or "") if ch.isdigit())[-10:]
    if len(digits) != 10:
        raise BadRequestError("Enter the email on your account.")
    return digits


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
    phone = _login_key(payload)
    password_links.ensure_email_works()
    wait = hit(f"fs-login-otp-request:{phone}", 1, 60)
    if wait:
        raise TooManyRequestsError(f"Please wait {wait} seconds before requesting a new code.")
    user = _resident_user_by_phone(phone)
    if user and not _mail_wait(user["email"], user.get("company_id")):
        otp = f"{secrets.randbelow(1_000_000):06d}"
        repo.save_password_otp(f"login-{phone}", otp, expires_minutes=10)
        get_email_provider().send_email(user["email"], "Your Smart Group PGs sign-in code",
                                        f"Your sign-in code is {otp}. It expires in 10 minutes.")
    # The same reply for every number: a masked email only for real accounts told strangers who lives here.
    return APIResponse(success=True, message="If that email has an account, a code was sent.",
                        data={"email_masked": "the email on your account"})


@router.post("/resident/login/otp/verify", response_model=APIResponse[TokenResponse], status_code=status.HTTP_200_OK)
def verify_resident_login_otp(payload: ResidentOtpVerify):
    phone = _login_key(payload)
    user = _resident_user_by_phone(phone)
    _limit_code_guesses(f"fs-login-otp-verify:{phone}", user)
    if not user or not repo.consume_password_otp(f"login-{phone}", payload.otp):
        raise AuthenticationError("Incorrect or expired code.")
    resident = refuse_unless_current_resident(user)
    tokens = _tokens(user, repo.start_session(user))
    _note_first_login(resident)
    return APIResponse(success=True, message="Signed in.", data=tokens)
