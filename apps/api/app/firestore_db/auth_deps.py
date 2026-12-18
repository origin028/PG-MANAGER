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


def get_current_fs_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> FSUser:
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
    return _to_fs_user(doc)


def require_fs_roles(*allowed_roles: str) -> Callable[[FSUser], FSUser]:
    def checker(current_user: FSUser = Depends(get_current_fs_user)) -> FSUser:
        if current_user.role_name not in allowed_roles:
            raise PermissionDeniedError(f"Role '{current_user.role_name}' is not authorized. Required: {list(allowed_roles)}")
        return current_user

    return checker


# Screens a resident still needs while their app access is paused (same list as services/portal_service.py).
_ALLOWED_WHILE_PAUSED = ("/api/v1/resident/portal", "/api/v1/resident/kyc", "/api/v1/resident/property-contacts")


def require_active_resident(request: Request, current_user: FSUser = Depends(require_fs_roles("RESIDENT"))) -> FSUser:
    """A resident who lives here now (ACTIVE or on notice) and whose app access is not paused."""
    resident = repo.get_resident_by_user_id(current_user.id)
    if not resident or resident.get("status") not in ("ACTIVE", "NOTICE_PERIOD"):
        raise PermissionDeniedError("Your resident account is not active.")
    if resident.get("portal_enabled") is False and not request.url.path.startswith(_ALLOWED_WHILE_PAUSED):
        raise PortalOffError("Your app access has been paused by your PG. Please contact them.")
    return current_user
