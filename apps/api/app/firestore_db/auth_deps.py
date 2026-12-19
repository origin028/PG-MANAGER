"""Auth dependencies for DATA_BACKEND=firestore: decode the same JWTs app.dependencies issues,
but fetch the user from Firestore instead of a SQLAlchemy session. Kept separate from
app.dependencies so this backend never imports SQLAlchemy or app.db.session.
"""
from types import SimpleNamespace
from typing import Callable, Optional

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.exceptions import AuthenticationError, PermissionDeniedError, PortalOffError
from app.core.security import decode_token
from app.firestore_db import repo

security = HTTPBearer(auto_error=False)

# What a resident may still use while their app access is off (same list as the Postgres portal_service):
# enough to see why, send KYC and find who to call.
LOCKED_ALLOWED = ("/api/v1/auth/", "/api/v1/resident/portal", "/api/v1/resident/kyc", "/api/v1/resident/property-contacts")


class FSUser(SimpleNamespace):
    """Attribute shape mirrors the SQLAlchemy User model just enough for require_roles() etc."""

    @property
    def role(self):
        return SimpleNamespace(name=self.role_name)


def _to_fs_user(doc: dict) -> FSUser:
    return FSUser(
        id=doc["id"], company_id=doc["company_id"], role_name=doc["role_name"],
        full_name=doc.get("full_name"), email=doc.get("email"), phone=doc.get("phone"),
        is_active=doc.get("is_active", True), is_verified=doc.get("is_verified", True),
        property_ids=doc.get("property_ids") or [],
    )


def refuse_unless_current_resident(user_doc: dict) -> Optional[dict]:
    """For a RESIDENT login, returns the resident record, refusing anyone who hasn't moved in or has
    moved out. Used at sign-in, refresh and on every request. Kitchen logins are refused while the
    kitchen is switched off; other roles pass through (None)."""
    if user_doc.get("role_name") == "KITCHEN" and not repo.company_kitchen_on(user_doc["company_id"]):
        raise PermissionDeniedError("The kitchen module is switched off. The owner can turn it on in the app.")
    if user_doc.get("role_name") != "RESIDENT":
        return None
    resident = repo.get_resident_by_user_id(user_doc["id"])
    state = (resident or {}).get("status")
    if state == "PENDING_APPROVAL":
        raise PermissionDeniedError("Your account registration is pending admin approval.")
    if state == "REJECTED":
        raise PermissionDeniedError("Your account registration was rejected by the property administrator.")
    if state not in repo.LIVE_STATUSES:
        raise AuthenticationError("Account has been deactivated. Please contact administrator.")
    return resident


def get_current_fs_user(request: Request, credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> FSUser:
    if not credentials or not credentials.credentials:
        raise AuthenticationError("Authorization header with Bearer token is required.")
    try:
        payload = decode_token(credentials.credentials)
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Access token has expired. Please refresh your session.")
    except jwt.PyJWTError:
        raise AuthenticationError("Invalid access token.")
    if payload.get("type") != "access":
        raise AuthenticationError("Invalid token type. Access token expected.")
    user_id = payload.get("sub")
    if not user_id:
        raise AuthenticationError("Token missing user subject.")
    doc = repo.get_user(user_id)
    if not doc:
        raise AuthenticationError("User associated with token does not exist.")
    if not doc.get("is_active"):
        raise AuthenticationError("Account has been deactivated. Please contact administrator.")
    if not repo.token_is_current(doc, payload):
        raise AuthenticationError("Your session has ended. Please sign in again.")
    user = _to_fs_user(doc)
    user.claims = payload
    user.resident = refuse_unless_current_resident(doc)
    if user.resident and not user.resident.get("portal_enabled", True) and not request.url.path.startswith(LOCKED_ALLOWED):
        raise PortalOffError(
            "Your app access is paused until your KYC is verified." if user.resident.get("portal_reason") == repo.KYC_OVERDUE
            else "Your app access has been paused by your PG. Please contact them."
        )
    return user


def require_fs_roles(*allowed_roles: str) -> Callable[[FSUser], FSUser]:
    def checker(current_user: FSUser = Depends(get_current_fs_user)) -> FSUser:
        if current_user.role_name not in allowed_roles:
            raise PermissionDeniedError(f"Role '{current_user.role_name}' is not authorized. Required: {list(allowed_roles)}")
        return current_user

    return checker


def require_active_resident(current_user: FSUser = Depends(get_current_fs_user)) -> FSUser:
    """For /resident/* routes: a resident who lives here now (ACTIVE or serving notice) and whose app
    access is on; `current_user.resident` is their record. With access off they get 403 PORTAL_OFF
    everywhere except LOCKED_ALLOWED, so this is safe on the portal and KYC routes too."""
    if not current_user.resident:
        raise PermissionDeniedError("Only resident accounts can access this resource.")
    return current_user
