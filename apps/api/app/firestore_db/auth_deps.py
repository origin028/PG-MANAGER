"""Auth dependencies for DATA_BACKEND=firestore: decode the same JWTs app.dependencies issues,
but fetch the user from Firestore instead of a SQLAlchemy session. Kept separate from
app.dependencies so this backend never imports SQLAlchemy or app.db.session.
"""
from types import SimpleNamespace
from typing import Callable, Optional

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.exceptions import AuthenticationError, NotFoundError, PermissionDeniedError, PortalOffError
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


# Which homes someone may manage, as in the Postgres path (app.dependencies.accessible_property_ids):
# the owner (SUPER_ADMIN) every home of the company; a manager or staff member only the homes in their
# property_ids, or every home when none are assigned (self-registered owners rely on this); a resident theirs.
def homes_of(user: FSUser) -> Optional[set]:
    """None means every home of the user's company."""
    if user.role_name == "RESIDENT":  # where they live now, which their login's property_ids may not follow
        resident = getattr(user, "resident", None)
        return {resident["property_id"]} if resident and resident.get("property_id") else set(user.property_ids)
    if user.role_name == "SUPER_ADMIN":
        return None
    if not user.property_ids:
        # A manager with no homes assigned manages none (it used to mean all of them). Kitchen logins are made
        # without a home, so for them it still means the company's kitchens.
        return None if user.role_name == "KITCHEN" else set()
    return set(user.property_ids)


def may_manage(user: FSUser, property_id: Optional[str]) -> bool:
    """Whether `user` may reach a record of this home. A record without a home needs company-wide access."""
    homes = homes_of(user)
    return homes is None or (property_id is not None and property_id in homes)


def own_property(property_id: str, user: FSUser) -> dict:
    """The property, if it is in the user's company and among the homes they manage; 404 otherwise."""
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != user.company_id or not may_manage(user, prop["id"]):
        raise NotFoundError("Property not found.")
    return prop


def owns_record(doc: Optional[dict], user: FSUser) -> bool:
    """A company record (resident, payment, room, ...) the user may reach: same company, and its home is theirs."""
    return bool(doc) and doc.get("company_id") == user.company_id and may_manage(user, doc.get("property_id"))


def require_company_wide(user: FSUser) -> None:
    """For settings and records that belong to the whole company rather than one home."""
    if homes_of(user) is not None:
        raise PermissionDeniedError("Only someone who manages every home can do this. Please choose one of your homes.")


def only_my_homes(items: list[dict], user: FSUser, key: str = "property_id") -> list[dict]:
    """The items of a company-wide list that belong to the homes this user manages."""
    homes = homes_of(user)
    return items if homes is None else [i for i in items if i.get(key) in homes]
