"""DATA_BACKEND=firestore: storing and using the "create your password" link of a login: staff get it
from "Forgot password?" or the owner invite, residents in their welcome email.

The link is one field on the user document, so a newer link replaces the older one, and every password
change (repo.set_user_password) removes it.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.core.logging import logger
from app.core.password_policy import ensure_staff_password
from app.firestore_db import repo
from app.services import password_links as links


def _ref(user_id: str):
    return repo.db().collection("users").document(user_id)


RESIDENT_MIN_LENGTH = 8


def is_staff(user: Optional[dict]) -> bool:
    return bool(user and user.get("is_active") and user.get("role_name") in links.STAFF_ROLES)


def may_use_link(user: Optional[dict]) -> bool:
    return is_staff(user) or bool(user and user.get("is_active") and user.get("role_name") == "RESIDENT")


def _new_record(user: dict) -> tuple[str, dict]:
    token = links.new_token(user["id"])
    return token, {"hash": links.token_hash(token), "email": user["email"].strip().lower(),
                   "expires_at": (datetime.now(timezone.utc) + timedelta(hours=settings.INVITE_CODE_HOURS)).isoformat()}


def issue(user: dict, site: str) -> str:
    """A new link for a resident's welcome email, which the caller sends. Replaces any older link."""
    token, record = _new_record(user)
    _ref(user["id"]).update({"password_link": record})
    return links.link_url(token, site)


def send(user: dict, *, first_time: bool = False, site: Optional[str] = None) -> None:
    """Emails the user a new link (to `site`, default the staff web app). Raises if it could not be sent, and
    then the link they had still works."""
    email = user["email"].strip().lower()
    token, record = _new_record(user)

    def swap(new: Optional[dict], expected: Optional[str] = None) -> Optional[dict]:
        def run(txn):
            current = (_ref(user["id"]).get(transaction=txn).to_dict() or {}).get("password_link")
            if expected is None or (current or {}).get("hash") == expected:
                txn.update(_ref(user["id"]), {"password_link": new})
            return current

        return repo.run_txn(run)

    before = swap(record)
    try:
        links.send_link(email, token, name=user.get("full_name"), first_time=first_time, site=site)
    except Exception:
        swap(before, expected=record["hash"])
        raise


def send_if_staff(identifier: str) -> None:
    """Forgot password. Says nothing about what it found, except in the log."""
    user = repo.get_user_by_email(identifier)
    if not is_staff(user):
        return
    if not user.get("email"):
        logger.error("Staff login %s asked for a password link but has no email address.", user["id"])
        return
    if settings.RATE_LIMIT_ENABLED and (
        repo.count_attempt(f"password-link:{user['id']}", links.LINKS_PER_ACCOUNT_HOURLY, 3600)
        or repo.count_attempt("password-link:all", links.LINKS_HOURLY, 3600)
    ):
        logger.warning("Password link limit reached for staff login %s; not sent.", user["id"])
        return
    send(user)


def _matches(user: Optional[dict], token: str) -> bool:
    link = (user or {}).get("password_link") or {}
    return bool(may_use_link(user) and link.get("hash") == links.token_hash(token)
                and link.get("email") == (user.get("email") or "").lower()
                and link.get("expires_at", "") > repo.now_iso())


def user_for(token: str) -> dict:
    """Whose link this is. Raises LINK_INVALID when it is expired, used, replaced or made up."""
    user_id = links.account_of(token)
    user = repo.get_user(user_id) if user_id else None
    if not _matches(user, token):
        raise links.invalid_link()
    return user


def use(token: str, password: str) -> dict:
    """Sets the password once, signs the account out everywhere, and returns the account."""
    user = user_for(token)
    if user.get("role_name") == "RESIDENT":
        if len(password) < RESIDENT_MIN_LENGTH:
            raise BadRequestError(f"Use at least {RESIDENT_MIN_LENGTH} characters.")
    else:
        ensure_staff_password(password, (user.get("full_name"), user.get("email"), user.get("phone"), user.get("username")))
    repo.ensure_password_allowed(user, password)
    patch = repo.password_patch(password)

    def run(txn):
        fresh = _ref(user["id"]).get(transaction=txn).to_dict() or {}
        if not _matches(fresh, token):
            return False
        # The sample address the login had before the owner's own one stops working now.
        ops = repo._plan_claims(txn, {"user_id": user["id"]}, [], [fresh.get("replaced_email")])
        repo._apply(txn, ops + [("update", _ref(user["id"]), {**patch, "is_verified": True, "replaced_email": None})])
        return True

    if not repo.run_txn(run):
        raise links.invalid_link()
    repo.clear_login_locks(user)
    repo.write_audit("PASSWORD_SET_BY_LINK", company_id=user.get("company_id"), resource_id=user["id"])
    return repo.get_user(user["id"])
