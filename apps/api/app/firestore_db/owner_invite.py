"""DATA_BACKEND=firestore: gives the owner their login without anyone ever telling them a password.

Set OWNER_INVITE_EMAIL to the owner's own address and restart. This then
  1. finds the owner's login (or creates it when the database is empty) and moves it to that address,
  2. emails a "create your password" link there, and only then
  3. lets the password the login had run out: it ends when the owner sets their own, or when the link
     expires (INVITE_CODE_HOURS), whichever is first. If the email never arrives nobody is locked out:
     "Forgot password?" on the staff sign-in page sends another link, and so does a new
     OWNER_INVITE_RESEND value. A wrong address is corrected by changing OWNER_INVITE_EMAIL.

It runs in the background, retries when the mail service is down, and remembers in system/owner_invite
what it did, so a restart does not send it again.
"""
import asyncio
import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import EmailStr, TypeAdapter

from app.core.config import settings
from app.core.exceptions import ConflictError, PGException
from app.core.logging import logger
from app.firestore_db import repo, staff_links
from app.integrations.email import mask_email
from app.services import password_links as links

OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")
CLAIM_SECONDS = 120  # how long one server may be busy sending before another may try
RETRY_SECONDS = (30, 120, 600, 1800, 3600)

# For GET /health: not_requested | pending | sent | needs_attention (the log says what to do).
state = {"owner_invite": "not_requested"}


class NeedsAttention(Exception):
    """Only a changed setting or record can fix this; the message says which."""


def wanted_email() -> str:
    return settings.OWNER_INVITE_EMAIL.strip().strip("'\"").strip().lower()


def _marker():
    return repo.db().collection("system").document("owner_invite")


def _request_key(email: str) -> str:
    parts = (email, settings.OWNER_INVITE_USER_ID.strip(), settings.OWNER_INVITE_RESEND.strip())
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def _claim(key: str) -> str:
    """"sent" when this request was already carried out, "busy" while another server does it, else "mine"."""
    def run(txn):
        marker = _marker().get(transaction=txn).to_dict() or {}
        if marker.get("key") == key and marker.get("sent_at"):
            return "sent"
        if marker.get("busy_until", 0) > time.time():
            return "busy"
        txn.set(_marker(), {**marker, "busy_until": time.time() + CLAIM_SECONDS})
        return "mine"

    return repo.run_txn(run)


def _describe(user: dict) -> str:
    company = repo.get_company(user.get("company_id") or "-") or {}
    email = mask_email(user["email"]) if user.get("email") else "no email"
    return f"{user['id']} ({user['role_name']}, {email}, company '{company.get('name')}', created {str(user.get('created_at'))[:10]})"


def find_owner(email: str) -> Optional[dict]:
    """The login to invite, or None when the database has no accounts at all. Never guesses."""
    chosen = settings.OWNER_INVITE_USER_ID.strip()
    if chosen:
        user = repo.get_user(chosen) if "/" not in chosen else None
        if not user or not user.get("is_active") or user.get("role_name") not in OWNER_ROLES:
            raise NeedsAttention("OWNER_INVITE_USER_ID is not the id of an active owner or manager login. Correct it, "
                                 "or remove it to have the owner logins listed here")
        return user
    active = {role: [u for u in ({**s.to_dict(), "id": s.id} for s in
                                 repo.db().collection("users").where("role_name", "==", role).stream()) if u.get("is_active")]
              for role in OWNER_ROLES}
    everyone = [u for users in active.values() for u in users]
    same = [u for u in everyone if (u.get("email") or "").lower() == email]
    # The login that already has this address, else the only owner, else the only manager.
    candidates = same or active["SUPER_ADMIN"] or active["PROPERTY_MANAGER"]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        raise NeedsAttention("there are several owner logins, so nothing was changed. Set OWNER_INVITE_USER_ID to the id of "
                             f"the right one and restart. They are: {'; '.join(_describe(u) for u in everyone[:20])}")
    for collection in ("users", "companies"):
        if next(iter(repo.db().collection(collection).limit(1).stream()), None):
            raise NeedsAttention("the database has data but no active owner login, so nothing was changed. "
                                 "Check that this is the right database")
    return None


def create_owner(email: str, *, company_name: str = "Smart Group Living", full_name: str = "Owner") -> dict:
    """The company and its owner, together or not at all. The password is random and nobody is told it."""
    company_id, user_id = repo.new_id(), repo.new_id()
    company = {"name": company_name, "code": "ORIGIN", "email": email, "phone": "", "bed_limit": 250,
               "is_active": True, "created_at": repo.now_iso()}
    user = repo._user_doc(company_id=company_id, role_name="SUPER_ADMIN", full_name=full_name, email=email,
                          password=secrets.token_urlsafe(32))
    repo.claim_login_identifiers({"user_id": user_id}, [email], also=[
        ("set", repo.db().collection("companies").document(company_id), company),
        ("set", repo.db().collection("users").document(user_id), dict(user))])
    repo.write_audit("OWNER_CREATED", company_id=company_id, resource_id=user_id)
    return {**user, "id": user_id}


def _move_login(user: dict, email: str) -> dict:
    """The owner signs in with their own address from now on. The address it replaces keeps working until
    they have set a password, in case the new one turns out to be wrong."""
    old = (user.get("email") or "").lower()
    if old == email:
        return user
    ref = repo.db().collection("users").document(user["id"])
    company_ref = repo.db().collection("companies").document(user["company_id"])

    def run(txn):
        fresh = ref.get(transaction=txn).to_dict() or {}
        company = company_ref.get(transaction=txn)
        owner = {"user_id": user["id"]}
        # Moved twice (a corrected typo): give up the address in between, keep the first one.
        keep = fresh.get("replaced_email") or old or None
        drop = old if old and old != keep else None
        ops = repo._plan_claims(txn, owner, [email], [drop])
        ops.append(("update", ref, {"email": email, "replaced_email": keep if keep != email else None}))
        # Notices about sign-ups and payments go to the company's address: not to the sample one any more.
        if company.exists and ((company.to_dict() or {}).get("email") or "").lower() in ("", old):
            ops.append(("update", company_ref, {"email": email}))
        repo._apply(txn, ops)

    try:
        repo.run_txn(run)
    except ConflictError as exc:
        if exc.message != repo.IDENTIFIER_TAKEN:
            raise
        raise NeedsAttention("OWNER_INVITE_EMAIL is already used by another login (a resident, perhaps). Use a different "
                             "address, or change the email on that other login first") from exc
    repo.write_audit("OWNER_EMAIL_CHANGED", company_id=user.get("company_id"), resource_id=user["id"],
                     details={"from": old or None, "to": email})
    return repo.get_user(user["id"])


def run_once() -> bool:
    """True when there is nothing left to do, False to try again soon. Raises NeedsAttention or whatever
    went wrong; the caller logs it."""
    email = wanted_email()
    try:
        TypeAdapter(EmailStr).validate_python(email)
    except ValueError:
        raise NeedsAttention("OWNER_INVITE_EMAIL is not a valid email address") from None
    if email in links.PLACEHOLDER_EMAILS:
        raise NeedsAttention("OWNER_INVITE_EMAIL is still the sample address. Set it to the owner's own email")
    if problem := links.setup_problem():  # before anything is changed
        raise NeedsAttention(problem)
    key = _request_key(email)
    claimed = _claim(key)
    if claimed == "sent":
        logger.info("Owner invite: already sent to %s. Set OWNER_INVITE_RESEND to any new value to send it again.", mask_email(email))
        return True
    if claimed == "busy":
        return False
    try:
        user = find_owner(email)
        user = _move_login(user, email) if user else create_owner(email)
        staff_links.send(user, first_time=True)
    except BaseException:
        _marker().set({"busy_until": 0}, merge=True)
        raise
    ends = datetime.now(timezone.utc) + timedelta(hours=settings.INVITE_CODE_HOURS)
    _let_password_end(user, ends.isoformat())
    _marker().set({"key": key, "email": email, "user_id": user["id"], "sent_at": repo.now_iso(), "busy_until": 0})
    repo.write_audit("OWNER_INVITE_SENT", company_id=user.get("company_id"), resource_id=user["id"])
    logger.info("Owner invite: a 'create your password' link was emailed to %s for login %s. It works for %s hours.",
                mask_email(email), user["id"], settings.INVITE_CODE_HOURS)
    return True


def _let_password_end(user: dict, ends_at: str) -> None:
    """Not when the owner was quicker than us and has already used the link."""
    ref = repo.db().collection("users").document(user["id"])

    def run(txn):
        fresh = ref.get(transaction=txn).to_dict() or {}
        if fresh.get("password_hash") == user["password_hash"]:
            txn.update(ref, {"password_ends_at": min(filter(None, (fresh.get("password_ends_at"), ends_at)))})

    repo.run_txn(run)


async def invite_loop() -> None:
    """Started with the server. Never raises, so it cannot stop the server from starting."""
    if not settings.OWNER_INVITE_EMAIL.strip():
        return
    state["owner_invite"] = "pending"
    for attempt in range(10**9):
        try:
            if await asyncio.to_thread(run_once):
                state["owner_invite"] = "sent"
                return
        except NeedsAttention as exc:
            state["owner_invite"] = "needs_attention"
            logger.error("OWNER INVITE NOT SENT: %s.", exc)
            return
        except PGException as exc:
            logger.error("OWNER INVITE NOT SENT YET: %s It will be tried again by itself.", exc.message)
        except Exception as exc:
            logger.error("OWNER INVITE NOT SENT YET (%s). It will be tried again by itself.", type(exc).__name__)
        await asyncio.sleep(RETRY_SECONDS[min(attempt, len(RETRY_SECONDS) - 1)])
