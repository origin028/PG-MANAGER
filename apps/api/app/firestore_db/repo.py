"""Firestore reads/writes for the no-cost demo path. Every function here does the minimum number
of document reads for its screen (no joins): residents, payments and beds carry denormalized copies
of the fields their list screens show (room number, resident name, ...).
"""
import hashlib
import hmac
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.exceptions import (
    BadRequestError,
    BedCapacityExceededError,
    ConflictError,
    NotFoundError,
    TooManyRequestsError,
)
from app.core.rate_limit import clear_account_failures
from app.core.security import clean_identifier, get_password_hash, verify_password
from app.firestore_db import summaries
from app.firestore_db.client import db
from app.firestore_db.fsutil import (
    is_repeat, month_start_utc, newest, newest_first_id, run_transaction, stream_all, this_month, to_local, today_iso,
)

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def new_id() -> str:
    return str(uuid.uuid4())


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _with_id(snap) -> dict:
    d = snap.to_dict() or {}
    d["id"] = snap.id
    return d


def _is_doc_id(raw: Optional[str]) -> bool:
    """Whether a value sent by a client can be one of our ids; Firestore raises on things like "" and "a/b"."""
    return bool(re.fullmatch(r"(?!__)[\w-]{1,128}", raw or ""))


def run_txn(fn: Callable) -> Any:
    """Runs fn(txn) as one Firestore transaction (all reads must come before the writes)."""
    return run_transaction(fn)


def _apply(txn, ops: list[tuple]) -> None:
    """Writes ops (op, ref, *data); "sum" ops are summary updates, merged into one write per document."""
    for op, ref, *data in ops:
        if op != "sum":
            getattr(txn, op)(ref, *data)
    summaries.write(txn, [o for o in ops if o[0] == "sum"])


def write_audit(action: str, *, company_id: Optional[str], resource_id: str, actor: Optional[dict] = None,
                details: Optional[dict] = None, txn=None) -> None:
    """Append-only trail of who changed access, credentials or money."""
    ref = db().collection("audit_logs").document(newest_first_id())  # newest first: GET /audit-logs reads one page
    doc = {"action": action, "company_id": company_id, "resource_id": resource_id,
           "actor_id": (actor or {}).get("id"), "actor_name": (actor or {}).get("name"),
           "details": details or {}, "created_at": now_iso()}
    txn.set(ref, doc) if txn else ref.set(doc)


# ---------------------------------------------------------------------------
# users / auth
# ---------------------------------------------------------------------------

# login_index maps every sign-in identifier (email, phone, username) to the one account that owns it.
# It is a single namespace across all companies, so an entry may only be written through
# claim_login_identifiers/_plan_claims, which refuse an identifier that belongs to someone else.

IDENTIFIER_TAKEN = "Another account already uses this mobile number, email or username."
MAX_SESSIONS = 20
MAX_REVOKED_JTIS = 100
KNOWN_DEFAULT_PASSWORDS = {"admin"}  # shipped by the old bootstrap script


def normalize_phone(raw: Optional[str]) -> Optional[str]:
    """Last 10 digits of a mobile number ("+91 98765 43210" -> "9876543210"); None if it isn't one."""
    digits = re.sub(r"\D", "", raw or "")
    return digits[-10:] if len(digits) >= 10 else None


def normalize_identifier(raw: str) -> str:
    s = clean_identifier(raw).lower()
    if re.fullmatch(r"\+?[\d\s().-]+", s):
        return normalize_phone(s) or s
    return s


def _doc_key(raw: str) -> str:
    """A Firestore document id for arbitrary text ("/" would otherwise address another document)."""
    if not raw or "/" in raw or raw in (".", "..") or raw.startswith("__") or len(raw.encode()) > 700:
        return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
    return raw


def _index_refs(identifier: str) -> list:
    """The entry for an identifier, plus the un-normalized spelling older versions stored."""
    keys = [_doc_key(normalize_identifier(identifier))]
    legacy = _doc_key((identifier or "").strip().lower())
    if legacy not in keys:
        keys.append(legacy)
    return [db().collection("login_index").document(k) for k in keys]


def _claim_is_stale(txn, claim: dict) -> bool:
    """True when the account behind an index entry is gone, or is a resident who no longer lives
    anywhere or a switched-off kitchen login, so the person (or the number's next owner) can be registered again."""
    if claim.get("kitchen_staff_id"):
        return not db().collection("kitchen_staff").document(claim["kitchen_staff_id"]).get(transaction=txn).exists
    if not claim.get("user_id"):
        return True
    snap = db().collection("users").document(claim["user_id"]).get(transaction=txn)
    if not snap.exists:
        return True
    user = snap.to_dict() or {}
    if user.get("role_name") == "KITCHEN":  # switched off by the owner
        return user.get("is_active") is False
    if user.get("role_name") != "RESIDENT":
        return False
    homes = db().collection("residents").where("user_id", "==", claim["user_id"]).stream(transaction=txn)
    return not any((h.to_dict() or {}).get("status") in (*LIVE_STATUSES, "PENDING_APPROVAL") for h in homes)


def _plan_claims(txn, owner: dict, identifiers: Iterable[Optional[str]], release: Iterable[Optional[str]] = ()) -> list[tuple]:
    """Reads only: checks every identifier is free (or already ours) and returns the writes to make."""
    ops: dict[str, tuple] = {}
    for ident in filter(None, identifiers):
        refs = _index_refs(ident)
        for ref in refs:
            snap = ref.get(transaction=txn)
            if snap.exists:
                if snap.to_dict() != owner and not _claim_is_stale(txn, snap.to_dict() or {}):
                    raise ConflictError(IDENTIFIER_TAKEN)
                if ref is not refs[0]:
                    ops[ref.id] = ("delete", ref)
        ops[refs[0].id] = ("set", refs[0], owner)
    for ident in filter(None, release):
        for ref in _index_refs(ident):
            if ref.id not in ops:
                snap = ref.get(transaction=txn)
                if snap.exists and snap.to_dict() == owner:
                    ops[ref.id] = ("delete", ref)
    return list(ops.values())


def claim_login_identifiers(owner: dict, identifiers: Iterable[Optional[str]], release: Iterable[Optional[str]] = (),
                            also: Iterable[tuple] = ()) -> None:
    """Atomically points sign-in identifiers at `owner` ({"user_id": id} or {"kitchen_staff_id": id}).
    Raises ConflictError if any belongs to another account, in any company. `release` gives up old
    identifiers; `also` is extra writes ("set"|"update"|"delete", ref[, data]) for the same transaction,
    so an account and its sign-in are created together or not at all."""
    identifiers, release, also = list(identifiers), list(release), list(also)
    run_txn(lambda txn: _apply(txn, _plan_claims(txn, owner, identifiers, release) + also))


def repoint_login(identifier: str, user_id: str) -> None:
    """Operator repair only (scripts/reset_firestore_password.py): takes an identifier back from a
    duplicate account. Request handlers must use claim_login_identifiers."""
    first, *legacy = _index_refs(identifier)
    first.set({"user_id": user_id})
    for ref in legacy:
        ref.delete()


def find_login(identifier: str) -> Optional[dict]:
    """The index entry for an identifier: {"user_id": ...} or {"kitchen_staff_id": ...}."""
    for ref in _index_refs(identifier):
        snap = ref.get()
        if snap.exists:
            return snap.to_dict()
    return None


def identifier_in_use(identifier: str) -> bool:
    def run(txn):
        try:
            _plan_claims(txn, {}, [identifier])
            return False
        except ConflictError:
            return True

    return run_txn(run)


def _user_doc(*, company_id: str, role_name: str, full_name: str, password: str, email: Optional[str] = None,
              phone: Optional[str] = None, username: Optional[str] = None, property_ids: Optional[list] = None,
              is_active: bool = True, is_verified: bool = True) -> dict:
    return {
        "company_id": company_id, "role_name": role_name, "full_name": full_name.strip(),
        "email": email.strip().lower() if email else None,
        "phone": phone.strip() if phone else None,
        "username": username.strip().lower() if username else None,
        "password_hash": get_password_hash(password),
        "is_active": is_active, "is_verified": is_verified,
        "property_ids": property_ids or [], "created_at": now_iso(),
        "token_version": 0, "sessions": {},
    }


def create_user(
    *, company_id: str, role_name: str, full_name: str, password: str,
    email: Optional[str] = None, phone: Optional[str] = None, username: Optional[str] = None,
    property_ids: Optional[list] = None, is_active: bool = True, is_verified: bool = True,
) -> dict:
    """Raises ConflictError, creating nothing, if the email, phone or username is already taken."""
    uid = new_id()
    doc = _user_doc(company_id=company_id, role_name=role_name, full_name=full_name, password=password, email=email,
                    phone=phone, username=username, property_ids=property_ids, is_active=is_active, is_verified=is_verified)
    claim_login_identifiers({"user_id": uid}, [doc["email"], doc["phone"], doc["username"]],
                            also=[("set", db().collection("users").document(uid), dict(doc))])
    doc["id"] = uid
    return doc


def get_user(user_id: str) -> Optional[dict]:
    snap = db().collection("users").document(user_id).get()
    return _with_id(snap) if snap.exists else None


def authenticate(identifier: str, password: str) -> Optional[dict]:
    user = get_user_by_email(identifier)
    # Always run one password check, so timing does not reveal whether the account exists.
    ok = verify_password(password, (user or {}).get("password_hash") or _dummy_hash())
    return user if user and ok and user.get("is_active") else None


_DUMMY_HASH: Optional[str] = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = get_password_hash(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def is_default_password(user: dict, password: str) -> bool:
    """Passwords this product once handed out itself: "admin", and a resident's own mobile number."""
    if password.strip().lower() in KNOWN_DEFAULT_PASSWORDS:
        return True
    phone = normalize_phone(user.get("phone"))
    return bool(user.get("role_name") == "RESIDENT" and phone and normalize_phone(password) == phone
                and re.fullmatch(r"[+\d\s().-]+", password.strip()))


def has_published_password(user: dict) -> bool:
    """Whether the account's current password is still one that was published with the product."""
    return any(verify_password(p, user.get("password_hash") or "") for p in KNOWN_DEFAULT_PASSWORDS)


COMMON_PASSWORDS = {"password", "password1", "password123", "12345678", "123456789", "1234567890", "qwerty123",
                    "iloveyou", "welcome1", "welcome123", "abcd1234", "admin123", "india123", "letmein1"}


def ensure_password_allowed(user: dict, password: str) -> None:
    """One rule for every login (owner, resident, kitchen): at least 8 characters, not only digits, not a
    common password, and not their mobile, email, username or first name."""
    if len(password or "") < 8:
        raise BadRequestError("Use at least 8 characters for the password.")
    if password.isdigit():
        raise BadRequestError("Use letters as well as numbers in the password.")
    known = {normalize_identifier(v) for v in (user.get("email"), user.get("phone"), user.get("username")) if v}
    if is_default_password(user, password) or normalize_identifier(password) in known or password.lower() in COMMON_PASSWORDS:
        raise BadRequestError("That password is too easy to guess. Don't use your mobile number, email or username.")
    first = "".join(ch for ch in ((user.get("full_name") or "").split() or [""])[0].lower() if ch.isalpha())
    if len(first) >= 3 and first in password.lower():
        raise BadRequestError("That password is too easy to guess. Don't put your name in it.")


def sync_login_identifiers(user_id: str, *, email: Optional[str], phone: Optional[str]) -> None:
    """Keep a login's email/phone (and the sign-in index) in step with its resident record."""
    def run(txn):
        _apply(txn, _plan_identifier_change(txn, user_id, email=email, phone=phone))

    run_txn(run)


def _plan_identifier_change(txn, user_id: str, *, email: Optional[str], phone: Optional[str]) -> list[tuple]:
    ref = db().collection("users").document(user_id)
    snap = ref.get(transaction=txn)
    if not snap.exists:
        return []
    user = snap.to_dict()
    email = (email or "").strip().lower() or None
    phone = normalize_phone(phone) or (phone or "").strip() or None
    # Only what changed is claimed: an untouched identifier must not block an unrelated edit.
    claim = [new for old, new in ((user.get("email"), email), (user.get("phone"), phone)) if new != old]
    release = [old for old, new in ((user.get("email"), email), (user.get("phone"), phone)) if old and new != old]
    return _plan_claims(txn, {"user_id": user_id}, claim, release) + [("update", ref, {"email": email, "phone": phone})]


def password_patch(password: str) -> dict:
    """A new password ends every session, so a stolen token does not outlive the password it came from, and
    uses up any "create your password" link."""
    return {"password_hash": get_password_hash(password), "password_changed_at": now_iso(),
            "password_link": None, "password_ends_at": None, **_revoke_patch()}


def set_user_password(user_id: str, password: str) -> None:
    db().collection("users").document(user_id).update(password_patch(password))


def clear_login_locks(user: dict) -> None:
    """After a reset the new password must work at once, however many wrong guesses came before it."""
    clear_attempts(f"login:{user['id']}")
    for ident in filter(None, (user.get("email"), user.get("phone"), user.get("username"))):
        clear_account_failures(f"login:{normalize_identifier(ident)}")


def password_has_ended(user: dict) -> bool:
    """The password someone else once handed to the owner stops working a while after the owner was
    emailed the link to choose their own (see owner_invite.py)."""
    return bool(user.get("password_ends_at") and user["password_ends_at"] <= now_iso())


def get_user_by_email(email: str) -> Optional[dict]:
    """By any sign-in identifier: login_index is keyed by email, phone and username alike."""
    claim = find_login(email) or {}
    if claim.get("kitchen_staff_id"):
        return get_kitchen_staff(claim["kitchen_staff_id"])
    return get_user(claim["user_id"]) if claim.get("user_id") else None


# --- sessions -------------------------------------------------------------
# Each sign-in is an entry in the user document's `sessions` map ({sid: {jti, exp}}), so checking it
# costs no extra read. Tokens carry the sid; the refresh token's jti changes on every refresh.
# Tokens issued before sessions existed have no sid: they count as version 0 and stop working as soon
# as `token_version` moves, which every credential change does.

def _revoke_patch() -> dict:
    from google.cloud import firestore

    return {"token_version": firestore.Increment(1), "sessions": {}}


def revoke_sessions(user_id: str) -> None:
    db().collection("users").document(user_id).update(_revoke_patch())


def _live_sessions(user: dict) -> dict:
    now = time.time()
    return {sid: v for sid, v in (user.get("sessions") or {}).items() if v.get("exp", 0) > now}


def token_is_current(user: dict, claims: dict) -> bool:
    if claims.get("sid"):
        return claims["sid"] in _live_sessions(user)
    return not user.get("token_version") and claims.get("jti") not in (user.get("revoked_jtis") or [])


def _add_session(user: dict) -> tuple[dict, str, str]:
    sid, jti = uuid.uuid4().hex, uuid.uuid4().hex
    live = sorted(_live_sessions(user).items(), key=lambda kv: kv[1]["exp"])[-(MAX_SESSIONS - 1):]
    exp = int(time.time()) + settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    return {**dict(live), sid: {"cur": [_jti_hash(jti)], "exp": exp}}, sid, jti


# A refresh token is stored only as a hash of its id. A session can hold up to MAX_BRANCHES current
# tokens: two tabs or a retry can each swap the same token within REFRESH_GRACE_SECONDS, and both carry on.
REFRESH_GRACE_SECONDS = 30
MAX_BRANCHES = 3


def _jti_hash(jti: str) -> str:
    return hashlib.sha256(f"refresh:{jti}".encode()).hexdigest()


def _swap(session: dict, jti: str) -> Optional[dict]:
    """The session after swapping refresh token `jti` for a new one, plus that new id under "new";
    None when `jti` is not one this session will accept (a copy of an old token is in circulation)."""
    now = time.time()
    cur = list(session.get("cur") or ([_jti_hash(session["jti"])] if session.get("jti") else []))  # older entries kept it plain
    grace = {h: t for h, t in (session.get("grace") or {}).items() if t > now}
    h = _jti_hash(jti)
    if h in cur:
        cur.remove(h)
        grace[h] = now + REFRESH_GRACE_SECONDS
    elif h not in grace:
        return None
    new = uuid.uuid4().hex
    cur = (cur + [_jti_hash(new)])[-MAX_BRANCHES:]
    return {"cur": cur, "grace": grace, "exp": int(now) + settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400, "new": new}


def start_session(user: dict) -> Optional[dict]:
    """Returns {"sid", "jti"} for a user who has just proved who they are, or None if their
    credentials were changed or the account was closed while they did."""
    ref = db().collection("users").document(user["id"])

    def run(txn):
        fresh = ref.get(transaction=txn).to_dict() or {}
        if not fresh.get("is_active") or (fresh.get("token_version") or 0) != (user.get("token_version") or 0):
            return None
        sessions, sid, jti = _add_session(fresh)
        txn.update(ref, {"sessions": sessions, "last_login_at": now_iso()})
        return {"sid": sid, "jti": jti}

    return run_txn(run)


def rotate_session(claims: dict) -> Optional[dict]:
    """Swaps a refresh token for the next one. Returns {"sid", "jti"}, or None if it is not valid.
    Replaying a token that was already swapped means a copy is in circulation: every session ends."""
    ref = db().collection("users").document(str(claims.get("sub")))

    def run(txn):
        snap = ref.get(transaction=txn)
        user = snap.to_dict() or {}
        if not snap.exists or not user.get("is_active"):
            return None
        sid, jti = claims.get("sid"), claims.get("jti")
        if not sid:  # issued before sessions existed: good for one swap
            used = user.get("revoked_jtis") or []
            if user.get("token_version"):
                return None
            if not jti or jti in used:
                txn.update(ref, _revoke_patch())
                return None
            sessions, sid, new_jti = _add_session(user)
            txn.update(ref, {"sessions": sessions, "revoked_jtis": (used + [jti])[-MAX_REVOKED_JTIS:]})
            return {"sid": sid, "jti": new_jti}
        sessions = _live_sessions(user)
        if sid not in sessions:
            return None
        swapped = _swap(sessions[sid], jti or "")
        if swapped is None:
            txn.update(ref, _revoke_patch())
            return None
        new_jti = swapped.pop("new")
        sessions[sid] = swapped
        txn.update(ref, {"sessions": sessions})
        return {"sid": sid, "jti": new_jti}

    return run_txn(run)


def end_session(claims: dict) -> None:
    """Sign-out for the session an access or refresh token belongs to."""
    ref = db().collection("users").document(str(claims.get("sub")))

    def run(txn):
        snap = ref.get(transaction=txn)
        if not snap.exists:
            return
        user = snap.to_dict()
        if claims.get("sid"):
            if claims["sid"] in (user.get("sessions") or {}):
                txn.update(ref, {"sessions": {k: v for k, v in _live_sessions(user).items() if k != claims["sid"]}})
        elif claims.get("jti") and claims["jti"] not in (user.get("revoked_jtis") or []):
            txn.update(ref, {"revoked_jtis": ((user.get("revoked_jtis") or []) + [claims["jti"]])[-MAX_REVOKED_JTIS:]})

    run_txn(run)


# --- attempt counters and one-time codes ----------------------------------
# Kept in Firestore because Cloud Run recycles instances, which would reset an in-memory count.

def count_attempt(bucket: str, limit: int, window_seconds: int) -> int:
    """Counts one attempt. Returns 0 if it is allowed, otherwise the seconds until the next one is."""
    ref = db().collection("auth_counters").document(hashlib.sha256(bucket.encode()).hexdigest())

    def run(txn):
        now = time.time()
        cur = ref.get(transaction=txn).to_dict() or {}
        if cur.get("resets_at", 0) <= now:
            cur = {"count": 0, "resets_at": now + window_seconds}
        if cur["count"] >= limit:
            return max(1, int(cur["resets_at"] - now))
        txn.set(ref, {"count": cur["count"] + 1, "resets_at": cur["resets_at"],
                      "delete_after": datetime.fromtimestamp(cur["resets_at"], timezone.utc)})
        return 0

    return run_txn(run)


def clear_attempts(bucket: str) -> None:
    db().collection("auth_counters").document(hashlib.sha256(bucket.encode()).hexdigest()).delete()


OTP_MAX_ATTEMPTS = 5


def _hash_otp(key: str, otp: str) -> str:
    # Keyed, because a bare hash of six digits can be reversed by trying them all.
    return hmac.new(settings.SECRET_KEY.encode(), f"otp:{key}:{otp.strip()}".encode(), hashlib.sha256).hexdigest()


def _consume_otp(ref, key: str, otp: str, max_age_minutes: Optional[int] = None) -> Optional[dict]:
    """Returns the stored record once for the right, unexpired code and deletes it. A wrong guess
    counts against the code, which dies after OTP_MAX_ATTEMPTS."""
    def run(txn):
        snap = ref.get(transaction=txn)
        rec = snap.to_dict() if snap.exists else None
        if not rec:
            return None
        try:
            expires = datetime.fromisoformat(rec["expires_at"]) if rec.get("expires_at") \
                else datetime.fromisoformat(rec["created_at"]) + timedelta(minutes=max_age_minutes or 0)
        except (KeyError, TypeError, ValueError):
            expires = None
        if not expires or datetime.now(timezone.utc) > expires or rec.get("attempts", 0) >= OTP_MAX_ATTEMPTS:
            txn.delete(ref)
            return None
        # Codes mailed before this version are stored in the clear; they expire within INVITE_CODE_HOURS.
        stored = rec.get("otp_hash") or (_hash_otp(key, str(rec["otp"])) if rec.get("otp") else "")
        if not hmac.compare_digest(stored, _hash_otp(key, otp)):
            txn.update(ref, {"attempts": rec.get("attempts", 0) + 1})
            return None
        txn.delete(ref)
        return rec

    return run_txn(run)


def save_password_otp(email: str, otp: str, expires_minutes: int) -> None:
    """One PASSWORD_CHANGE-purpose code per email -- backs both the welcome-email invite link
    (long expiry) and the ad-hoc forgot-password screen (short expiry); a new one overwrites
    any unused prior code for that email, same as the Postgres path's OTPVerification table."""
    norm = email.strip().lower()
    now = datetime.now(timezone.utc)
    db().collection("password_otps").document(_doc_key(norm)).set({
        "otp_hash": _hash_otp(norm, otp), "attempts": 0, "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=expires_minutes)).isoformat(),
    })


def consume_password_otp(email: str, otp: str) -> bool:
    norm = email.strip().lower()
    return _consume_otp(db().collection("password_otps").document(_doc_key(norm)), norm, otp) is not None


def clear_password_otp(email: str) -> None:
    db().collection("password_otps").document(_doc_key(email.strip().lower())).delete()


# ---------------------------------------------------------------------------
# KYC document photos
# ---------------------------------------------------------------------------
# No object storage is configured for this deployment (no billing account on the
# GCP project the Firestore database lives in, and the owner has no card to add one) --
# so a resident's ID photos are stored as base64 directly on a Firestore document instead
# of in a bucket. MAX_KYC_DOC_BYTES keeps each one safely under Firestore's 1 MiB/doc limit
# once base64's ~33% size overhead is added.
MAX_KYC_DOC_BYTES = 740_000


def seal_photo(data: bytes) -> bytes:
    """An ID photo encrypted with ENCRYPTION_KEY (Fernet), kept as raw bytes rather than Fernet's base64
    text so a 740 KB photo stays about 740 KB and its document under Firestore's 1 MiB limit."""
    import base64

    from app.core.crypto import encrypt_bytes
    return base64.urlsafe_b64decode(encrypt_bytes(data))


def open_photo(doc: dict) -> bytes:
    """The photo bytes of a stored ID photo; older records hold them unencrypted as data_b64."""
    import base64

    from app.core.crypto import decrypt_bytes
    if doc.get("data_enc") is not None:
        return decrypt_bytes(base64.urlsafe_b64encode(bytes(doc["data_enc"])))
    return base64.b64decode(doc["data_b64"])


def _kyc_doc(resident_id: str, doc_type: str, content_type: str, data: bytes) -> dict:
    return {"resident_id": resident_id, "doc_type": doc_type, "content_type": content_type,
            "data_enc": seal_photo(data), "uploaded_at": now_iso()}


def id_proof_type(photos: Optional[dict]) -> Optional[str]:
    return "PASSPORT" if "passport" in (photos or {}) else "AADHAAR" if "aadhaar_front" in (photos or {}) else None


def save_kyc_document(resident_id: str, doc_type: str, content_type: str, data: bytes) -> None:
    db().collection("kyc_documents").document(f"{resident_id}_{doc_type}").set(_kyc_doc(resident_id, doc_type, content_type, data))


def list_kyc_document_types(resident_id: str) -> list[str]:
    """Which ID photos exist, reading only the doc_type field (not the base64 image data)."""
    q = db().collection("kyc_documents").where("resident_id", "==", resident_id).select(["doc_type"])
    return sorted({snap.get("doc_type") for snap in q.stream() if snap.get("doc_type")})


def get_kyc_document(resident_id: str, doc_type: str) -> Optional[dict]:
    snap = db().collection("kyc_documents").document(f"{resident_id}_{doc_type}").get()
    return snap.to_dict() if snap.exists else None


# ---------------------------------------------------------------------------
# companies / properties
# ---------------------------------------------------------------------------

def create_company(*, name: str, code: str, email: str, phone: str, bed_limit: int = 250) -> dict:
    cid = new_id()
    doc = {"name": name.strip(), "code": code, "email": email.strip().lower(), "phone": phone.strip(),
           "bed_limit": bed_limit, "is_active": True, "created_at": now_iso()}
    db().collection("companies").document(cid).set(doc)
    doc["id"] = cid
    return doc


def create_property(*, company_id: str, name: str, code: str, city: str = "", property_type: str = "PG",
                     address_line1: str = "", state: str = "", pincode: str = "",
                     contact_phone: Optional[str] = None, contact_email: Optional[str] = None,
                     total_floors: int = 1) -> dict:
    pid = new_id()
    doc = {"company_id": company_id, "name": name.strip(), "code": code, "city": city,
           "property_type": property_type, "address_line1": address_line1, "state": state, "pincode": pincode,
           "contact_phone": contact_phone, "contact_email": contact_email, "total_floors": total_floors,
           "is_active": True, "created_at": now_iso()}
    db().collection("properties").document(pid).set(doc)
    doc["id"] = pid
    return doc


def list_properties(company_id: str) -> list[dict]:
    q = db().collection("properties").where("company_id", "==", company_id).where("is_active", "==", True)
    return [_with_id(d) for d in q.stream()]


def get_property(property_id: str) -> Optional[dict]:
    if not _is_doc_id(property_id):
        return None
    snap = db().collection("properties").document(property_id).get()
    return _with_id(snap) if snap.exists else None


def update_property(property_id: str, patch: dict) -> dict:
    db().collection("properties").document(property_id).update(patch)
    if "name" in patch:  # residents carry a copy of it, shown in their app and emails
        batch = db().batch()
        for i, snap in enumerate(stream_all(db().collection("residents").where("property_id", "==", property_id).select([])), 1):
            batch.update(snap.reference, {"property_name": patch["name"]})
            if i % 400 == 0:
                batch.commit()
                batch = db().batch()
        batch.commit()
    return get_property(property_id)


def deactivate_property(property_id: str) -> dict:
    """Only once nobody lives there or is waiting: the home disappears from every screen, and they with it."""
    ref = db().collection("properties").document(property_id)

    def body(txn):
        ref.get(transaction=txn)
        people = db().collection("residents").where("property_id", "==", property_id)
        living, waiting = (sum(1 for st in group for _ in people.where("status", "==", st).stream(transaction=txn))
                           for group in (LIVE_STATUSES, ("PENDING_APPROVAL",)))
        if living:
            raise BadRequestError(f"{living} resident(s) still live in this home. Check them out before deactivating it.")
        if waiting:
            raise BadRequestError(f"{waiting} sign-up(s) are waiting for this home. Approve or reject them before deactivating it.")
        txn.update(ref, {"is_active": False})

    run_transaction(body)
    return get_property(property_id)


def _open_property(txn, property_id: str) -> dict:
    prop = db().collection("properties").document(property_id).get(transaction=txn).to_dict()
    if not prop or prop.get("is_active") is False:
        raise BadRequestError("This home has been deactivated.")
    return prop


def list_all_active_properties() -> list[dict]:
    """Unauthenticated "which home are you joining" picker: every active property, any company
    (there's only ever been one company seeded in this demo, so this is also company-scoped in practice)."""
    q = db().collection("properties").where("is_active", "==", True)
    return [_with_id(d) for d in q.stream()]


# ---------------------------------------------------------------------------
# rooms / beds
# ---------------------------------------------------------------------------

def create_room(*, property_id: str, room_number: str, floor: int = 0, room_type: str = "DOUBLE_SHARING",
                 total_beds: int = 2, base_rent: float = 8000, deposit_amount: float = 0) -> dict:
    rid = new_id()
    doc = {"property_id": property_id, "room_number": room_number, "floor": floor, "room_type": room_type,
           "total_beds": total_beds, "base_rent": base_rent, "deposit_amount": deposit_amount, "is_active": True}
    db().collection("rooms").document(rid).set(doc)
    doc["id"] = rid
    return doc


def list_rooms(property_id: str) -> list[dict]:
    q = db().collection("rooms").where("property_id", "==", property_id).where("is_active", "==", True)
    return sorted((_with_id(d) for d in q.stream()), key=lambda r: _natural(r.get("room_number")))


def get_room(room_id: str) -> Optional[dict]:
    snap = db().collection("rooms").document(_doc_key(room_id)).get()
    return _with_id(snap) if snap.exists else None


def create_bed(*, property_id: str, room_id: str, room_number: str, bed_number: str, monthly_rent: float) -> dict:
    bid = new_id()
    doc = {"property_id": property_id, "room_id": room_id, "room_number": room_number,
           "bed_number": bed_number, "monthly_rent": monthly_rent, "status": "AVAILABLE", "is_active": True}
    db().collection("beds").document(bid).set(doc)
    doc["id"] = bid
    return doc


def _in_bed_order(query) -> list[dict]:
    return sorted((_with_id(d) for d in query.stream()), key=lambda b: (_natural(b.get("room_number")), _natural(b.get("bed_number"))))


def list_available_beds(property_id: str) -> list[dict]:
    q = (db().collection("beds").where("property_id", "==", property_id)
         .where("status", "==", "AVAILABLE").where("is_active", "==", True))
    return _in_bed_order(q)


def list_beds_by_room(room_id: str) -> list[dict]:
    q = db().collection("beds").where("room_id", "==", room_id).where("is_active", "==", True)
    return _in_bed_order(q)


def list_beds_by_property(property_id: str) -> list[dict]:
    q = db().collection("beds").where("property_id", "==", property_id).where("is_active", "==", True)
    return _in_bed_order(q)


def get_bed(bed_id: str) -> Optional[dict]:
    if not _is_doc_id(bed_id):
        return None
    snap = db().collection("beds").document(bed_id).get()
    return _with_id(snap) if snap.exists else None


def set_bed_status(bed_id: str, status: str) -> None:
    db().collection("beds").document(bed_id).update({"status": status})


def archive_room(room_id: str) -> None:
    """Soft-delete: used when the room has resident history, so past rent/resident records keep
    a valid room_id to point at instead of a dangling reference."""
    db().collection("rooms").document(room_id).update({"is_active": False})


def deactivate_bed(bed_id: str) -> None:
    db().collection("beds").document(bed_id).update({"is_active": False})


def delete_room(room_id: str) -> bool:
    """Removes a room nobody lives in, with its beds. Returns True if it was archived instead, because
    someone's record still points at it."""
    ref = db().collection("rooms").document(room_id)

    def body(txn):
        if not ref.get(transaction=txn).exists:
            raise NotFoundError("Room not found.")
        beds = list(db().collection("beds").where("room_id", "==", room_id).stream(transaction=txn))
        people = [s.to_dict() for s in db().collection("residents").where("room_id", "==", room_id).stream(transaction=txn)]
        in_use = any(b.to_dict().get("status") == "OCCUPIED" and b.to_dict().get("is_active", True) for b in beds)
        if in_use or any(p.get("status") in LIVE_STATUSES for p in people):
            raise BadRequestError("This room has an active resident. Move them out before deleting it.")
        for doc_ref in [ref, *(b.reference for b in beds)]:
            if people:
                txn.update(doc_ref, {"is_active": False})
            else:
                txn.delete(doc_ref)
        return bool(people)

    return run_transaction(body)


def delete_bed(bed_id: str) -> None:
    ref = db().collection("beds").document(bed_id)

    def body(txn):
        bed = ref.get(transaction=txn).to_dict()
        if not bed:
            raise NotFoundError("Bed not found.")
        if bed.get("status") == "OCCUPIED" or _others_in_bed(txn, bed_id, ""):
            raise BadRequestError("This bed is occupied. Move the resident out before removing it.")
        txn.delete(ref)

    run_transaction(body)


def _bed_limit(company: dict) -> int:
    return int(company.get("bed_limit") or 250)


def _provisioned_beds(company_id: str, txn=None) -> int:
    """Every bed set up in any of the company's homes, occupied or not. A count query, so it costs about one read per home."""
    homes = db().collection("properties").where("company_id", "==", company_id).stream(transaction=txn)
    return sum(int(db().collection("beds").where("property_id", "==", h.id).where("is_active", "==", True)
                   .count().get(transaction=txn)[0][0].value) for h in homes)


def _natural(value: Any) -> list:
    """Sort key that puts room 2 before room 10."""
    return [(0, int(p), "") if p.isdigit() and p.isascii() else (1, 0, p) for p in re.split(r"([0-9]+)", str(value or "").lower()) if p]


def _free_bed_names(beds: list[dict], count: int) -> list[str]:
    """The next unused letters (A to Z, then numbers). Older beds may be called "101-A"."""
    used = {str(b.get("bed_number") or "").rsplit("-", 1)[-1].strip().upper() for b in beds}
    names = (chr(65 + i) if i < 26 else str(i + 1) for i in range(len(used) + count + 26))
    return [n for n in names if n not in used][:count]


def save_room(company_id: str, room: dict, *, patch: Optional[dict] = None, add_beds: int = 0, new_room: bool = False) -> dict:
    """Creates a room, or changes one, together with its new beds: all or nothing. Refuses a number another
    room of the home already has, and going over the company's bed limit. The company document is the lock:
    two requests cannot both take the last free places."""
    company_ref = db().collection("companies").document(company_id)
    room_ref = db().collection("rooms").document(room["id"])
    patch = patch or {}

    def body(txn):
        company = company_ref.get(transaction=txn).to_dict() or {}
        _open_property(txn, room["property_id"])
        before = None if new_room else room_ref.get(transaction=txn).to_dict()
        if not new_room and (not before or before.get("is_active") is False):
            raise BadRequestError("This room has been deleted.")
        after = {**(before or {k: v for k, v in room.items() if k != "id"}), **patch}
        renamed = new_room or after["room_number"] != before["room_number"]
        if renamed:
            rooms = db().collection("rooms").where("property_id", "==", room["property_id"]).where("is_active", "==", True)
            if any(s.id != room["id"] and str(s.to_dict().get("room_number")).strip().lower() == after["room_number"].lower()
                   for s in rooms.stream(transaction=txn)):
                raise ConflictError(f"This home already has a room {after['room_number']}.")
        here = [] if new_room else list(db().collection("beds").where("room_id", "==", room["id"])
                                        .where("is_active", "==", True).stream(transaction=txn))
        people = [] if new_room or not renamed else list(
            db().collection("residents").where("room_id", "==", room["id"]).stream(transaction=txn))
        limit = _bed_limit(company)
        if add_beds and _provisioned_beds(company_id, txn) + add_beds > limit:
            raise BedCapacityExceededError(f"Your organization has reached its maximum bed capacity of {limit}. Please contact Origin for assistance.")
        if new_room:
            txn.set(room_ref, after)
        elif patch:
            txn.update(room_ref, patch)
        if renamed:  # beds and residents carry a copy of the number
            for snap in [*here, *people]:
                txn.update(snap.reference, {"room_number": after["room_number"]})
            summaries.write(txn, [op for snap in people for op in summaries.resident_ops(
                _with_id(snap), {**_with_id(snap), "room_number": after["room_number"]})])
        for name in _free_bed_names([b.to_dict() for b in here], add_beds):
            txn.set(db().collection("beds").document(new_id()), {
                "property_id": room["property_id"], "room_id": room["id"], "room_number": after["room_number"],
                "bed_number": name, "monthly_rent": after.get("base_rent", 0), "status": "AVAILABLE", "is_active": True})
        if add_beds or renamed:
            txn.update(company_ref, {"beds_changed_at": now_iso()})
        return {**after, "id": room["id"]}

    return run_transaction(body)


def company_bed_capacity(company_id: str) -> dict:
    company = db().collection("companies").document(company_id).get().to_dict() or {}
    total, used = _bed_limit(company), _provisioned_beds(company_id)
    return {
        "total_capacity": total, "used_beds": used, "remaining_beds": max(total - used, 0),
        "usage_percentage": round(used / total * 100, 1), "is_warning_threshold": used >= int(0.9 * total),
        "is_capacity_reached": used >= total, "company_id": company_id, "company_name": company.get("name"),
    }


# ---------------------------------------------------------------------------
# residents
# ---------------------------------------------------------------------------

LIVE_STATUSES = ("ACTIVE", "NOTICE_PERIOD")
KYC_OVERDUE, PAUSED_BY_OWNER = "KYC_OVERDUE", "OWNER"
BED_TAKEN = "That bed is no longer free. Pick another."


def _parse_dt(value: Any) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(value) if isinstance(value, str) else value
        return dt.replace(tzinfo=timezone.utc) if dt and not dt.tzinfo else dt
    except (TypeError, ValueError):
        return None


def _with_portal(r: dict) -> dict:
    """Adds the KYC countdown and, once it has run out, shows app access as paused. Same rules as the
    Postgres portal_service. Worked out on read, so it is exact and needs no scheduled job. Residents
    added before there was a deadline have no kyc_due_at and are never paused by it."""
    due = _parse_dt(r.get("kyc_due_at"))
    r["kyc_days_left"] = None
    if not due or r.get("kyc_status") == "VERIFIED":
        r["kyc_due_at"] = None
        return r
    if r.get("kyc_status") == "SUBMITTED":
        # They sent their ID: the wait is now the owner's, so it must not lock them out of the app.
        r["kyc_days_left"] = None
        return r
    left = (due - datetime.now(timezone.utc)).total_seconds()
    r["kyc_days_left"] = max(0, int(-(-left // 86400)))
    if left <= 0 and r.get("status") in LIVE_STATUSES and r.get("portal_enabled", True):
        r["portal_enabled"], r["portal_reason"] = False, KYC_OVERDUE
    return r


def kyc_deadline(company_id: str) -> str:
    """A new KYC deadline from now, the company's number of days away."""
    return _kyc_due_at(company_id)


def company_kyc_days(company_id: str) -> int:
    company = db().collection("companies").document(company_id).get().to_dict() or {}
    return max(1, int(company.get("kyc_deadline_days") or 7))


def _kyc_due_at(company_id: str) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=company_kyc_days(company_id))).isoformat()


def _plan_bed(txn, resident: dict, bed_id: str, room_id: Optional[str] = None) -> tuple[dict, list[tuple]]:
    """The one place a bed is given to a resident. Reads only: checks the bed exists, is in use, is free,
    and belongs to the resident's own home and company, then returns (resident fields, writes).
    `resident` needs id, company_id, property_id and, for a move, its current status and bed_id."""
    ref = db().collection("beds").document(_doc_key(bed_id))
    bed = ref.get(transaction=txn).to_dict()
    if not bed or bed.get("is_active") is False:
        raise BadRequestError(BED_TAKEN)
    prop = db().collection("properties").document(bed["property_id"]).get(transaction=txn).to_dict()
    if not prop or prop.get("company_id") != resident["company_id"] or prop.get("is_active") is False:
        raise BadRequestError(BED_TAKEN)
    if bed.get("property_id") != resident["property_id"]:
        # Only said for the business's own beds, so another company's beds stay invisible.
        raise BadRequestError("That bed is in another PG. Residents can only move to a bed in their own PG for now.")
    if room_id and room_id != bed.get("room_id"):
        raise BadRequestError("That bed is not in the selected room.")
    room = db().collection("rooms").document(bed["room_id"]).get(transaction=txn).to_dict()
    if not room or room.get("is_active") is False:
        raise BadRequestError(BED_TAKEN)
    if bed.get("status") != "AVAILABLE" or _others_in_bed(txn, bed_id, resident["id"]):
        raise BadRequestError(BED_TAKEN)
    ops = [("update", ref, {"status": "OCCUPIED"}), *summaries.bed_ops(bed["property_id"], bed.get("room_id"), 1)]
    if resident.get("status") in LIVE_STATUSES and resident.get("bed_id") != bed_id:
        ops += _plan_bed_release(txn, resident)
    return {"room_id": bed["room_id"], "room_number": bed.get("room_number"),
            "bed_id": bed_id, "bed_number": bed.get("bed_number")}, ops


def _others_in_bed(txn, bed_id: str, resident_id: str) -> bool:
    q = db().collection("residents").where("bed_id", "==", bed_id)
    return any(s.id != resident_id and (s.to_dict() or {}).get("status") in LIVE_STATUSES for s in q.stream(transaction=txn))


def _plan_bed_release(txn, resident: dict) -> list[tuple]:
    """Frees the resident's bed, unless an old double booking means someone else still lives in it."""
    if not resident.get("bed_id"):
        return []
    ref = db().collection("beds").document(_doc_key(resident["bed_id"]))
    bed = ref.get(transaction=txn).to_dict()
    if bed is None or _others_in_bed(txn, resident["bed_id"], resident["id"]):
        return []
    freed = bed.get("status") == "OCCUPIED" and bed.get("is_active", True)
    return [("update", ref, {"status": "AVAILABLE"}),
            *(summaries.bed_ops(bed.get("property_id"), bed.get("room_id"), -1) if freed and bed.get("property_id") else [])]


def _resident_login_doc(resident: dict, password: str) -> dict:
    return _user_doc(company_id=resident["company_id"], role_name="RESIDENT", full_name=resident["full_name"],
                     email=resident.get("email"), phone=resident.get("phone"), password=password,
                     property_ids=[resident["property_id"]])


def onboard_resident(*, company_id: str, property_id: str, property_name: str, full_name: str,
                      phone: str, email: Optional[str], extra: dict) -> dict:
    """Owner-created resident: active immediately (mirrors POST /residents onboard_resident).
    The resident, their login and their bed are written together or not at all. The login gets a random
    password nobody is told: they set their own from the emailed code, or the owner sets one.
    Raises ConflictError for a phone/email already in use, BadRequestError for a bed that isn't free."""
    new = new_resident(company_id=company_id, property_id=property_id, property_name=property_name,
                       full_name=full_name, phone=phone, email=email, extra=extra)

    def run(txn):
        _open_property(txn, property_id)
        doc, ops = plan_onboard(txn, new)
        _apply(txn, ops)
        return doc

    return _with_portal(run_txn(run))


def new_resident(*, company_id: str, property_id: str, property_name: str, full_name: str,
                 phone: str, email: Optional[str], extra: dict) -> dict:
    """An owner-added resident as it will be stored, before any check: {"doc", "user", "extra"}.
    extra may also hold rent_due_day, kyc_due_at (None: no deadline) and deposit_received (held from the start)."""
    phone = normalize_phone(phone)
    if not phone:
        raise BadRequestError("Enter a valid 10-digit mobile number.")
    rid, uid = new_id(), new_id()
    doc = {
        "company_id": company_id, "property_id": property_id, "property_name": property_name,
        "user_id": uid, "full_name": full_name.strip(), "phone": phone,
        "email": (email or "").strip().lower() or None,
        "room_id": None, "room_number": None, "bed_id": None, "bed_number": None,
        # security_deposit is what is actually held, and moves only through the deposit ledger.
        "monthly_rent": float(extra.get("monthly_rent") or 0), "security_deposit": 0.0,
        "deposit_agreed": float(extra.get("security_deposit") or 0),
        "check_in_date": extra.get("check_in_date"), "status": "ACTIVE", "approval_status": "APPROVED",
        "kyc_status": "PENDING", "kyc_due_at": extra["kyc_due_at"] if "kyc_due_at" in extra else _kyc_due_at(company_id),
        "portal_enabled": True, "rent_due_day": int(extra.get("rent_due_day") or 5),
        "date_of_birth": extra.get("date_of_birth"), "gender": extra.get("gender"), "occupation": extra.get("occupation"),
        "emergency_contact_name": extra.get("emergency_contact_name"), "emergency_contact_phone": extra.get("emergency_contact_phone"),
        **({"import_key": extra["import_key"]} if extra.get("import_key") else {}),
        "created_at": now_iso(), "updated_at": now_iso(),
    }
    doc["id"] = rid
    return {"doc": doc, "user": _resident_login_doc(doc, secrets.token_urlsafe(16)), "extra": extra}


def plan_onboard(txn, new: dict, actor: Optional[dict] = None) -> tuple[dict, list[tuple]]:
    """Reads only: claims the sign-in, places the bed and returns (the stored resident, writes)."""
    doc, extra = dict(new["doc"]), new["extra"]
    rid, uid = doc.pop("id"), doc["user_id"]
    ops = _plan_claims(txn, {"user_id": uid}, [doc["phone"], doc["email"]])
    if extra.get("bed_id"):
        placed, bed_ops = _plan_bed(txn, {"id": rid, "company_id": doc["company_id"], "property_id": doc["property_id"]},
                                    extra["bed_id"], extra.get("room_id"))
        doc.update(placed)
        ops += bed_ops
    paise = _paise(extra.get("deposit_received"))
    if paise > 0:
        fields, dep_ops = _plan_deposit({**doc, "id": rid}, [("DEPOSIT_RECEIVED", paise, "Deposit received at joining")], actor)
        dep_ops[-1][2]["repeat_key"] = f"{rid}:joining"
        doc.update(fields)
        ops += dep_ops
    ops += [("set", db().collection("users").document(uid), new["user"]),
            ("set", db().collection("residents").document(rid), doc),
            *summaries.resident_ops(None, {**doc, "id": rid})]
    return {**doc, "id": rid}, ops


def signup_waiting(company_id: str, phone: str) -> bool:
    """Whether a sign-up with this mobile number is already waiting for this business's approval."""
    q = db().collection("residents").where("phone", "==", phone.strip()).where("status", "==", "PENDING_APPROVAL")
    return any((s.to_dict() or {}).get("company_id") == company_id for s in q.stream())


def request_resident_signup(*, company_id: str, property_id: str, property_name: str, full_name: str,
                             phone: str, email: Optional[str], extra: Optional[dict] = None,
                             photos: Optional[dict[str, tuple[str, bytes]]] = None) -> dict:
    """Self/registration-style signup: lands PENDING_APPROVAL, same shape as onboard_resident, saved
    together with any ID photos ({doc_type: (content type, bytes)})."""
    rid = new_id()
    extra = extra or {}
    doc = {
        "company_id": company_id, "property_id": property_id, "property_name": property_name,
        "user_id": None, "full_name": full_name.strip(), "phone": phone.strip(),
        "email": (email or "").strip().lower() or None,
        "room_id": None, "room_number": None, "bed_id": None, "bed_number": None,
        "monthly_rent": 0.0, "security_deposit": 0.0, "check_in_date": None,
        "status": "PENDING_APPROVAL", "approval_status": "PENDING_APPROVAL",
        "kyc_status": "SUBMITTED" if photos else "PENDING", "kyc_submitted": bool(photos),
        "portal_enabled": True, "rent_due_day": 5,
        "date_of_birth": extra.get("date_of_birth"), "gender": extra.get("gender"), "occupation": extra.get("occupation"),
        "emergency_contact_name": extra.get("emergency_contact"), "id_proof_type": id_proof_type(photos),
        **{k: extra.get(k) for k in ("house_flat_no", "street", "landmark", "city", "state", "pincode")},
        **{k: extra[k] for k in ("kyc_consent_version", "kyc_consent_at") if extra.get(k)},
        "created_at": now_iso(), "updated_at": now_iso(),
    }

    def body(txn):
        _open_property(txn, property_id)
        # The email is proven by now, so this is the same person, not someone who typed their number.
        same = db().collection("residents").where("email", "==", doc["email"]).where("status", "==", "PENDING_APPROVAL")
        same_email = [s.to_dict() or {} for s in same.stream(transaction=txn)] if doc["email"] else []
        if any(x.get("property_id") == property_id for x in same_email):
            raise ConflictError("You have already signed up here. Your PG will email you once they have checked it.")
        if any(x.get("company_id") == company_id for x in same_email):
            raise ConflictError("You have already signed up at another of our PGs. Wait for that PG's answer, or ask them to reject it first.")
        # One waiting request per mobile number: a second one (often someone else's number) would sit next to it.
        by_phone = db().collection("residents").where("phone", "==", doc["phone"]).where("status", "==", "PENDING_APPROVAL")
        if any((s.to_dict() or {}).get("company_id") == company_id for s in by_phone.stream(transaction=txn)):
            raise ConflictError("A sign-up with this mobile number is already waiting for approval. "
                                "If it wasn't you, contact the PG.")
        _apply(txn, [("set", db().collection("residents").document(rid), doc),
                     *summaries.resident_ops(None, {**doc, "id": rid})] + [
            ("set", db().collection("kyc_documents").document(f"{rid}_{kind}"), _kyc_doc(rid, kind, *photo))
            for kind, photo in (photos or {}).items()])

    run_transaction(body)
    doc["id"] = rid
    return doc


# ---------------------------------------------------------------------------
# resident self-registration OTP (pending, pre-account) + resident login accounts
# ---------------------------------------------------------------------------

def save_pending_registration(phone: str, otp: str, data: dict) -> None:
    db().collection("pending_registrations").document(_doc_key(phone)).set(
        {"otp_hash": _hash_otp(phone, otp), "attempts": 0, "data": data, "created_at": now_iso()})


def consume_pending_registration(phone: str, otp: str) -> Optional[dict]:
    """The submitted form, once, for the right code within 15 minutes."""
    rec = _consume_otp(db().collection("pending_registrations").document(_doc_key(phone)), phone, otp, max_age_minutes=15)
    return rec["data"] if rec else None


def clear_pending_registration(phone: str) -> None:
    db().collection("pending_registrations").document(_doc_key(phone)).delete()


def link_resident_login(resident_id: str, password: str) -> dict:
    """Sets the password on a current resident's login (creating the login if it is missing), e.g. so
    the owner can hand out credentials. Only ever touches a RESIDENT account of the same company."""
    resident = get_resident(resident_id)
    if not resident:
        raise ValueError("resident not found")
    if resident.get("status") not in LIVE_STATUSES:
        raise BadRequestError("Only a current resident can have a login.")
    if resident.get("user_id"):
        user = get_user(resident["user_id"])
        if not user or user.get("role_name") != "RESIDENT" or user.get("company_id") != resident["company_id"]:
            raise BadRequestError("This resident has no login of their own.")
        ensure_password_allowed(user, password)
        set_user_password(user["id"], password)
        return get_user(user["id"])
    user = _resident_login_doc(resident, password)
    ensure_password_allowed(user, password)
    uid = new_id()
    claim_login_identifiers({"user_id": uid}, [user["phone"], user["email"]], also=[
        ("set", db().collection("users").document(uid), dict(user)),
        ("update", db().collection("residents").document(resident_id), {"user_id": uid})])
    return {**user, "id": uid}


def list_residents(property_id: str, status: Optional[str] = None) -> list[dict]:
    """Everyone, by name. Never truncated."""
    q = db().collection("residents").where("property_id", "==", property_id)
    if status:
        q = q.where("status", "==", status)
    return sorted((_with_portal(_with_id(d)) for d in stream_all(q)), key=lambda r: ((r.get("full_name") or "").lower(), r["id"]))


def list_residents_in_room(room_id: str) -> list[dict]:
    q = db().collection("residents").where("room_id", "==", room_id)
    return [r for r in map(_with_id, q.stream()) if r.get("status") in LIVE_STATUSES]


def list_pending_approvals(property_id: str) -> list[dict]:
    """Longest waiting first."""
    return sorted(list_residents(property_id, status="PENDING_APPROVAL"), key=lambda r: r.get("created_at") or "")


def get_resident(resident_id: str) -> Optional[dict]:
    snap = db().collection("residents").document(_doc_key(resident_id)).get()
    return _with_portal(_with_id(snap)) if snap.exists else None


def get_resident_by_user_id(user_id: str) -> Optional[dict]:
    q = db().collection("residents").where("user_id", "==", user_id).limit(1)
    docs = list(q.stream())
    return _with_portal(_with_id(docs[0])) if docs else None


def _resident_in_txn(txn, resident_id: str) -> tuple[Any, dict]:
    ref = db().collection("residents").document(resident_id)
    snap = ref.get(transaction=txn)
    if not snap.exists:
        raise NotFoundError("Resident not found.")
    return ref, _with_id(snap)


def approve_resident(resident_id: str, *, room_id: Optional[str], bed_id: Optional[str], monthly_rent: float, rent_due_day: int,
                     check_in_date: Optional[str] = None) -> dict:
    """Pending sign-up -> resident with a bed and a login, all in one transaction."""
    if not bed_id:
        raise BadRequestError("Pick a room and bed first.")
    pending = get_resident(resident_id)
    if not pending:
        raise NotFoundError("Resident not found.")
    uid = new_id()
    user = _resident_login_doc(pending, secrets.token_urlsafe(16))
    patch = {
        "status": "ACTIVE", "approval_status": "APPROVED", "monthly_rent": monthly_rent, "rent_due_day": rent_due_day,
        "check_in_date": today_iso(), "updated_at": now_iso(),
        "kyc_due_at": _kyc_due_at(pending["company_id"]),
    }
    if check_in_date:
        patch["check_in_date"] = check_in_date

    def run(txn):
        ref, r = _resident_in_txn(txn, resident_id)
        if r.get("status") != "PENDING_APPROVAL":
            raise BadRequestError("This sign-up has already been dealt with.")
        ops: list[tuple] = []
        login = {}
        if not r.get("user_id"):
            ops += _plan_claims(txn, {"user_id": uid}, [user["phone"], user["email"]])
            ops.append(("set", db().collection("users").document(uid), user))
            login = {"user_id": uid}
        placed, bed_ops = _plan_bed(txn, r, bed_id, room_id)
        change = {**patch, **placed, **login}
        _apply(txn, ops + bed_ops + [("update", ref, change), *summaries.resident_ops(r, {**r, **change})])

    run_txn(run)
    return get_resident(resident_id) or {}


def reject_resident(resident_id: str, reason: str, *, actor: Optional[dict] = None) -> dict:
    """Turns a sign-up down. They may sign up again."""
    def run(txn):
        ref, r = _resident_in_txn(txn, resident_id)
        if r.get("status") != "PENDING_APPROVAL":
            raise BadRequestError("This sign-up has already been dealt with.")
        photos = list(db().collection("kyc_documents").where("resident_id", "==", resident_id).select([]).stream(transaction=txn))
        change = {"status": "REJECTED", "approval_status": "REJECTED", "rejection_reason": reason,
                  "kyc_status": "REJECTED", "kyc_submitted": False, "updated_at": now_iso()}
        txn.update(ref, change)
        summaries.write(txn, summaries.resident_ops(r, {**r, **change}))
        for photo in photos:  # ID documents are not kept for someone who never moved in
            txn.delete(photo.reference)
        write_audit("SIGNUP_REJECTED", company_id=r["company_id"], resource_id=resident_id, actor=actor,
                    details={"reason": reason, "photos_deleted": len(photos)}, txn=txn)

    run_transaction(run)
    return get_resident(resident_id) or {}


# --- deposit ledger ---------------------------------------------------------
# Append-only entries in deposit_ledger. The resident's security_deposit is the running balance,
# written only in the same transaction as the entry that changes it.

DEPOSIT_SIGN = {"DEPOSIT_OPENING": 1, "DEPOSIT_RECEIVED": 1, "DEPOSIT_INCREASED": 1, "DEPOSIT_REDUCED": -1,
                "DEPOSIT_REFUNDED": -1, "DEPOSIT_FORFEITED": -1, "DEPOSIT_DEDUCTED": -1}


def _paise(amount: Any) -> int:
    return int(round(float(amount or 0) * 100))


def _plan_deposit(resident: dict, entries: list[tuple[str, int, Optional[str]]], actor: Optional[dict]) -> tuple[dict, list[tuple]]:
    """(resident fields, writes) for ledger entries given as (type, paise, note)."""
    held, at, ops = _paise(resident.get("security_deposit")), datetime.now(timezone.utc), []
    if held and not resident.get("deposit_ledger_started"):
        # Recorded before the ledger existed: carry the single figure over as the first entry.
        entries, held = [("DEPOSIT_OPENING", held, "Balance before the deposit history began"), *entries], 0
    counted = []
    for i, (kind, paise, note) in enumerate(entries):
        held += DEPOSIT_SIGN[kind] * paise
        e = {"resident_id": resident["id"], "company_id": resident["company_id"], "property_id": resident.get("property_id"),
             "type": kind, "amount": paise / 100, "note": note, "balance_after": held / 100,
             "created_by": (actor or {}).get("id"), "created_by_name": (actor or {}).get("name"),
             "created_at": (at + timedelta(microseconds=i)).isoformat()}
        ops.append(("set", db().collection("deposit_ledger").document(new_id()), e))
        counted += summaries.deposit_ops(e)
    # Callers may change the last entry (ops[-1]) before writing it, so the summary updates go first.
    return {"security_deposit": held / 100, "deposit_ledger_started": True}, counted + ops


def record_deposit(resident_id: str, amount: float, *, note: Optional[str] = None, actor: Optional[dict] = None,
                   key: Optional[str] = None) -> dict:
    """Adds money received to the deposit held (it never replaces it). The same request sent twice counts once."""
    paise = _paise(amount)
    if paise <= 0:
        raise BadRequestError("Enter the amount received.")

    def run(txn):
        ref, r = _resident_in_txn(txn, resident_id)
        if r.get("status") not in LIVE_STATUSES:
            raise BadRequestError("A deposit can only be recorded for a current resident.")
        before = db().collection("deposit_ledger").where("resident_id", "==", resident_id).stream(transaction=txn)
        same = next((e for e in map(_with_id, before)
                     if is_repeat(e, key, type="DEPOSIT_RECEIVED", amount=paise / 100, note=note)), None)
        if same:
            return {"deposit_held": float(r.get("security_deposit") or 0), "entry_id": same["id"]}
        fields, ops = _plan_deposit(r, [("DEPOSIT_RECEIVED", paise, note)], actor)
        ops[-1][2]["repeat_key"] = key
        _apply(txn, ops + [("update", ref, {**fields, "updated_at": now_iso()})])
        write_audit("DEPOSIT_RECEIVED", company_id=r["company_id"], resource_id=resident_id, actor=actor,
                    details={"amount": paise / 100, "deposit_held": fields["security_deposit"]}, txn=txn)
        return {"deposit_held": fields["security_deposit"], "entry_id": ops[-1][1].id}

    return run_txn(run)


def list_deposit_entries(resident: dict) -> list[dict]:
    q = db().collection("deposit_ledger").where("resident_id", "==", resident["id"])
    out = sorted((_with_id(d) for d in q.stream()), key=lambda e: e["created_at"])
    held = float(resident.get("security_deposit") or 0)
    if not out and held and not resident.get("deposit_ledger_started"):
        out = [{"type": "DEPOSIT_OPENING", "amount": held, "note": "Current balance",
                "created_at": resident.get("updated_at") or resident.get("created_at")}]
    return out


def list_deposit_entries_for_property(property_id: str) -> list[dict]:
    return [_with_id(d) for d in stream_all(db().collection("deposit_ledger").where("property_id", "==", property_id))]


def set_resident_access(resident_id: str, enabled: bool, *, actor: Optional[dict] = None) -> dict:
    """Owner's on/off switch. Off also ends the resident's sessions: they can sign in again only to see
    why, finish KYC or find who to call. On gives a fresh KYC deadline if the old one has passed."""
    r = get_resident(resident_id)
    if not r or r.get("status") not in LIVE_STATUSES:
        raise BadRequestError("App access can only be changed for a current resident.")
    patch: dict = {"portal_enabled": enabled, "portal_reason": None if enabled else PAUSED_BY_OWNER, "updated_at": now_iso()}
    if enabled and r["kyc_days_left"] == 0:
        patch["kyc_due_at"] = _kyc_due_at(r["company_id"])
    ref = db().collection("residents").document(resident_id)

    def body(txn):
        now = _resident_in_txn(txn, resident_id)[1]
        if now.get("status") not in LIVE_STATUSES:
            raise BadRequestError("App access can only be changed for a current resident.")
        txn.update(ref, patch)
        summaries.write(txn, summaries.resident_ops(now, {**now, **patch}))

    run_transaction(body)
    if not enabled and r.get("user_id"):
        revoke_sessions(r["user_id"])
    write_audit("RESIDENT_ACCESS_ON" if enabled else "RESIDENT_ACCESS_OFF", company_id=r["company_id"], resource_id=resident_id, actor=actor)
    return get_resident(resident_id) or {}


def _mask_kyc_number(num: str) -> str:
    clean = str(num).strip()
    if len(clean) >= 4:
        return "X" * (len(clean) - 4) + clean[-4:]
    return "****"


EDIT_CLEARABLE_FIELDS = (
    "date_of_birth", "gender", "occupation", "emergency_contact_name", "emergency_contact_phone",
    "house_flat_no", "street", "landmark", "city", "state", "pincode",
    "expected_check_out_date", "rent_due_day", "biometric_id", "id_proof_type",
)


def edit_resident(resident_id: str, patch: dict, *, actor: Optional[dict] = None) -> dict:
    """The owner's edit form: details, sign-in phone/email, bed move and deposit correction, all or nothing."""
    from datetime import date as _date
    from google.cloud.firestore import DELETE_FIELD

    patch = {k: v for k, v in patch.items() if v is not None or k in EDIT_CLEARABLE_FIELDS}

    def run(txn):
        ref, r = _resident_in_txn(txn, resident_id)
        fields, ops = dict(patch), []
        bed_id, room_id = fields.pop("bed_id", None), fields.pop("room_id", None)
        if "full_name" in fields:
            fields["full_name"] = " ".join(fields["full_name"].split())
            if not 2 <= len(fields["full_name"]) <= 150:
                raise BadRequestError("Enter the resident's full name.")
            user_ref = db().collection("users").document(r["user_id"]) if r.get("user_id") else None
            if user_ref and fields["full_name"] != r.get("full_name") and user_ref.get(transaction=txn).exists:
                ops.append(("update", user_ref, {"full_name": fields["full_name"]}))
        if "email" in fields:
            fields["email"] = fields["email"].strip().lower() or None
            if fields["email"] and fields["email"] != r.get("email") and not re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+", fields["email"]):
                raise BadRequestError("Check the email address.")
        if "phone" in fields:
            fields["phone"] = normalize_phone(fields["phone"])
            if not fields["phone"]:
                raise BadRequestError("Enter a valid 10-digit mobile number.")
        if r.get("user_id") and ("email" in fields or "phone" in fields):
            email, phone = fields.get("email", r.get("email")), fields.get("phone", r.get("phone"))
            if r.get("status") in LIVE_STATUSES:
                ops += _plan_identifier_change(txn, r["user_id"], email=email, phone=phone)
        if "date_of_birth" in fields:
            raw_dob = str(fields["date_of_birth"]).strip() if fields["date_of_birth"] is not None else ""
            if raw_dob:
                try:
                    dob = _date.fromisoformat(raw_dob[:10])
                except ValueError:
                    raise BadRequestError("Check the date of birth. Use YYYY-MM-DD.")
                if not (_date(1900, 1, 1) <= dob <= _date.fromisoformat(today_iso())):
                    raise BadRequestError("Please check the date of birth.")
                fields["date_of_birth"] = dob.isoformat()
            else:
                fields["date_of_birth"] = DELETE_FIELD
        if "check_in_date" in fields:
            raw_ci = str(fields["check_in_date"]).strip() if fields["check_in_date"] is not None else ""
            if raw_ci:
                try:
                    fields["check_in_date"] = _date.fromisoformat(raw_ci[:10]).isoformat()
                except ValueError:
                    raise BadRequestError("Check the joining date. Use YYYY-MM-DD.")
            else:
                fields.pop("check_in_date", None)
        if "expected_check_out_date" in fields:
            raw_co = str(fields["expected_check_out_date"]).strip() if fields["expected_check_out_date"] is not None else ""
            if raw_co:
                try:
                    fields["expected_check_out_date"] = _date.fromisoformat(raw_co[:10]).isoformat()
                except ValueError:
                    raise BadRequestError("Check the expected check-out date. Use YYYY-MM-DD.")
            else:
                fields["expected_check_out_date"] = DELETE_FIELD
        if "pincode" in fields:
            raw_pin = str(fields["pincode"]).strip() if fields["pincode"] is not None else ""
            if raw_pin:
                if not re.fullmatch(r"\d{6}", raw_pin):
                    raise BadRequestError("PIN code must be 6 digits.")
                fields["pincode"] = raw_pin
            else:
                fields["pincode"] = DELETE_FIELD
        if "emergency_contact_phone" in fields:
            raw_ecp = str(fields["emergency_contact_phone"]).strip() if fields["emergency_contact_phone"] is not None else ""
            if raw_ecp:
                norm_ecp = normalize_phone(raw_ecp)
                if not norm_ecp:
                    raise BadRequestError("Enter a valid 10-digit emergency contact phone.")
                fields["emergency_contact_phone"] = norm_ecp
            else:
                fields["emergency_contact_phone"] = DELETE_FIELD
        if "rent_due_day" in fields:
            if fields["rent_due_day"] is None or str(fields["rent_due_day"]).strip() == "":
                fields["rent_due_day"] = DELETE_FIELD
            else:
                due_day = int(fields["rent_due_day"])
                if not 1 <= due_day <= 28:
                    raise BadRequestError("Rent due day must be between 1 and 28.")
                fields["rent_due_day"] = due_day
        if "id_proof_type" in fields:
            raw_type = str(fields["id_proof_type"]).strip().upper() if fields["id_proof_type"] is not None else ""
            if raw_type:
                if raw_type not in {"AADHAAR", "PAN", "PASSPORT", "DRIVING_LICENSE", "VOTER_ID"}:
                    raise BadRequestError("Invalid ID proof type.")
                fields["id_proof_type"] = raw_type
            else:
                fields["id_proof_type"] = DELETE_FIELD
        if "id_proof_number" in fields:
            raw_num = str(fields.pop("id_proof_number") or "").strip()
            if raw_num:
                fields["id_proof_number_masked"] = _mask_kyc_number(raw_num)
        for txt in ("gender", "occupation", "emergency_contact_name", "house_flat_no", "street", "landmark", "city", "state", "biometric_id"):
            if txt in fields:
                val = str(fields[txt]).strip() if fields[txt] is not None else ""
                fields[txt] = val if val else DELETE_FIELD
        if bed_id and bed_id != r.get("bed_id"):
            if r.get("status") not in LIVE_STATUSES:
                raise BadRequestError("Only a current resident can be given a bed.")
            placed, bed_ops = _plan_bed(txn, r, bed_id, room_id)
            fields.update(placed)
            ops += bed_ops
        if "security_deposit" in fields:
            change = _paise(fields.pop("security_deposit")) - _paise(r.get("security_deposit"))
            if change:
                if r.get("status") not in LIVE_STATUSES:
                    raise BadRequestError("The deposit can only be changed for a current resident.")
                kind = "DEPOSIT_INCREASED" if change > 0 else "DEPOSIT_REDUCED"
                held, deposit_ops = _plan_deposit(r, [(kind, abs(change), "Corrected in the resident's details")], actor)
                fields.update(held)
                ops += deposit_ops
                write_audit("DEPOSIT_CORRECTED", company_id=r["company_id"], resource_id=resident_id, actor=actor,
                            details={"from": r.get("security_deposit"), "to": held["security_deposit"]}, txn=txn)
        if "monthly_rent" in fields and round(float(fields["monthly_rent"] or 0), 2) != round(float(r.get("monthly_rent") or 0), 2):
            if pin := _rent_pin(txn, r):
                fields["rent_pinned"] = pin
        change = {**fields, "updated_at": now_iso()}
        _apply(txn, ops + [("update", ref, change), *summaries.resident_ops(r, summaries.merged(r, change))])

    run_txn(run)
    return get_resident(resident_id) or {}


def _rent_pin(txn, r: dict) -> Optional[dict]:
    """A rent change applies from next month (as the edit form says): this month's bill keeps the rent it
    had. Not for someone who joined this month and has paid nothing yet: then the owner is correcting the
    rent they typed. Reads only."""
    month = this_month()
    old = float(r.get("monthly_rent") or 0)
    if old <= 0 or (r.get("rent_pinned") or {}).get("month") == month:
        return None
    joined = to_local(r.get("check_in_date") or r.get("created_at"))[:7]
    if not joined or joined > month:
        return None
    ledger = db().collection("rent_ledger").document(f"{r['id']}:{month}").get(transaction=txn).to_dict() or {}
    if joined == month and float(ledger.get("paid_amount") or 0) <= 0:
        return None
    return {"month": month, "amount": old}


def checkout_resident(resident_id: str, *, damage: float = 0, force: bool = False, actor: Optional[dict] = None,
                      damage_reason: Optional[str] = None) -> dict:
    """Moves a resident out: settles the deposit in the ledger, frees the bed, closes the login and
    releases its phone/email so the person can be registered again. DEPOSIT_REFUND_PERCENT of the deposit is
    refundable; unpaid bills and `damage` come out of that share first, and whatever it does not cover stays as
    one bill. The final figures are kept as the resident's settlement record (settlements/{resident_id})."""
    from app.firestore_db.ops import plan_checkout_bills

    def run(txn):
        ref, r = _resident_in_txn(txn, resident_id)
        if r.get("status") == "CHECKED_OUT":
            raise BadRequestError("Resident has already been checked out.")
        if r.get("status") not in LIVE_STATUSES:
            raise BadRequestError("Only a current resident can be checked out.")
        dues, close_bills, advance = plan_checkout_bills(txn, r)
        # Rent paid ahead for months they won't stay first pays what they owe; the rest goes back with the refund.
        advance_used = min(_paise(advance), _paise(dues) + _paise(damage))
        advance_back = _paise(advance) - advance_used
        dues_left = max(_paise(dues) - advance_used, 0)
        damage_left = _paise(damage) - (advance_used - (_paise(dues) - dues_left))
        st = settlement_figures(held=_paise(r.get("security_deposit")), dues=dues_left, damage=damage_left)
        held, owed, refundable, covered = st["held"], st["owed"], st["refundable"], st["covered"]
        if owed > covered and not force:
            raise ConflictError(
                f"Resident has an outstanding balance of Rs {(owed - covered) / 100:,.2f} exceeding the refundable "
                f"deposit. Collect the outstanding dues, or check out anyway to record the balance as owed."
            )
        ops = _plan_bed_release(txn, r)
        if r.get("user_id"):
            user_ref = db().collection("users").document(r["user_id"])
            snap = user_ref.get(transaction=txn)
            user = snap.to_dict() if snap.exists else None
            if user and user.get("role_name") == "RESIDENT":
                ops += _plan_claims(txn, {"user_id": r["user_id"]}, [], release=[user.get("email"), user.get("phone"), user.get("username")])
                ops.append(("update", user_ref, {"is_active": False, **_revoke_patch()}))
        entries = [(k, p, n) for k, p, n in (
            ("DEPOSIT_FORFEITED", held - refundable, "Kept under the move-out policy"),
            ("DEPOSIT_DEDUCTED", covered, f"Unpaid dues and damage ({damage_reason})" if damage_reason else "Unpaid dues and damage"),
            # Written now so the deposit balances, but no money has moved yet: the app shows it as "Refund due".
            ("DEPOSIT_REFUNDED", refundable - covered, "Refund due on move-out, to be paid by the PG")) if p > 0]
        fields, deposit_ops = _plan_deposit(r, entries, actor)
        bill_writes = close_bills((owed - covered) / 100)
        today = today_iso()
        out = {"dues": dues, "deposit_held": held / 100, "refund": (refundable - covered + advance_back) / 100,
               "still_owed": (owed - covered) / 100, "advance_credit": _paise(advance) / 100,
               "check_out_date": today, "bed_id": r.get("bed_id"), "bed_number": r.get("bed_number"),
               "bed_released": bool(r.get("bed_id"))}
        settlement = {
            "resident_id": resident_id, "company_id": r["company_id"], "property_id": r.get("property_id"),
            "resident_name": r.get("full_name"), "room_number": r.get("room_number"), "bed_number": r.get("bed_number"),
            "check_out_date": today, "deposit_held": held / 100, "refund_percent": settings.DEPOSIT_REFUND_PERCENT,
            "kept_by_policy": (held - refundable) / 100, "unpaid_dues": _paise(dues) / 100, "damage_charges": _paise(damage) / 100, "damage_reason": damage_reason,
            "deducted_from_deposit": covered / 100, "refund": out["refund"], "balance_owed": out["still_owed"],
            "advance_credit": _paise(advance) / 100, "advance_used_for_dues": advance_used / 100, "advance_refund": advance_back / 100,
            "forced": owed > covered, "created_by": (actor or {}).get("id"), "created_by_name": (actor or {}).get("name"),
            "created_at": now_iso(),
            # Exactly what this move-out changed, so the owner can undo a mistaken one (undo_checkout).
            "undo": {
                "before": {k: r.get(k) for k in UNDO_RESIDENT_FIELDS},
                "ledger_ids": [o[1].id for o in deposit_ops if o[0] == "set" and "balance_after" in o[2]],
                "closed_bill_ids": [o[1].id for o in bill_writes if o[0] == "update" and set(o[2]) == {"closed_at_checkout"}],
                "moveout_bill_id": f"chg_moveout_{resident_id}" if owed > covered else None,
                "login_closed": bool(r.get("user_id") and any(o[0] == "update" and o[2].get("is_active") is False for o in ops)),
            },
        }
        change = {**fields, "status": "CHECKED_OUT", "actual_check_out_date": today, "expected_check_out_date": today,
                  "bed_id": None, "room_id": None, "bed_number": None, "room_number": None, "portal_enabled": False,
                  "balance_owed_at_checkout": out["still_owed"], "updated_at": now_iso()}
        _apply(txn, ops + deposit_ops + bill_writes + [
            ("set", db().collection("settlements").document(_doc_key(resident_id)), settlement),
            ("update", ref, change), *summaries.resident_ops(r, {**r, **change})])
        write_audit("RESIDENT_CHECKOUT", company_id=r["company_id"], resource_id=resident_id, actor=actor, details=out, txn=txn)
        return out

    return run_txn(run)


UNDO_RESIDENT_FIELDS = ("status", "bed_id", "room_id", "bed_number", "room_number", "expected_check_out_date",
                        "actual_check_out_date", "portal_enabled", "portal_reason", "security_deposit",
                        "deposit_ledger_started", "balance_owed_at_checkout")
UNDO_CHECKOUT_DAYS = 14


def undo_checkout(resident_id: str, *, reason: str, actor: Optional[dict] = None) -> dict:
    """Owner takes back a move-out done by mistake: the resident, their bed, login, deposit and bills are put
    back as they were. Refused when that can't be done cleanly: the bed or their phone/email went to someone
    else, money was collected on the move-out balance, or it was more than UNDO_CHECKOUT_DAYS ago."""
    from google.cloud.firestore import DELETE_FIELD

    st_ref = db().collection("settlements").document(_doc_key(resident_id))

    def run(txn):
        ref, r = _resident_in_txn(txn, resident_id)
        st = st_ref.get(transaction=txn).to_dict() or {}
        undo = st.get("undo")
        if r.get("status") != "CHECKED_OUT" or not undo:
            raise BadRequestError("Only a move-out recorded in this app version can be undone.")
        oldest = (datetime.fromisoformat(today_iso()) - timedelta(days=UNDO_CHECKOUT_DAYS)).date().isoformat()
        if (st.get("check_out_date") or "") < oldest:
            raise BadRequestError(f"This move-out was more than {UNDO_CHECKOUT_DAYS} days ago. Add the resident again instead.")
        before = undo["before"]
        ops: list[tuple] = []
        place: dict = {}
        if before.get("bed_id"):
            try:
                place, ops = _plan_bed(txn, {**r, "status": "CHECKED_OUT"}, before["bed_id"])
            except BadRequestError:
                raise BadRequestError("Their bed has been given to someone else. Free it first, then undo the move-out.") from None
        user_ref = db().collection("users").document(r["user_id"]) if r.get("user_id") else None
        user = (user_ref.get(transaction=txn).to_dict() or {}) if user_ref else {}
        if undo.get("login_closed") and user:
            try:
                ops += _plan_claims(txn, {"user_id": r["user_id"]}, [user.get("email"), user.get("phone"), user.get("username")])
            except ConflictError:
                raise ConflictError("Their phone number or email is now used by another account, so the move-out can't be undone.") from None
            ops.append(("update", user_ref, {"is_active": True}))
        if undo.get("moveout_bill_id"):
            bill_ref = db().collection("charges").document(undo["moveout_bill_id"])
            bill = bill_ref.get(transaction=txn).to_dict()
            if bill and float(bill.get("paid_amount") or 0) > 0:
                raise BadRequestError("Money was already collected on the move-out balance, so the move-out can't be undone.")
            if bill:
                ops += [("delete", bill_ref), *summaries.bill_ops({**bill, "id": bill_ref.id, "closed_at_checkout": True})]
        for cid in undo.get("closed_bill_ids") or []:
            c_ref = db().collection("charges").document(cid)
            c = c_ref.get(transaction=txn).to_dict()
            if c:
                ops += [("update", c_ref, {"closed_at_checkout": DELETE_FIELD}),
                        *summaries.bill_ops({**c, "id": cid, "closed_at_checkout": None})]
        for lid in undo.get("ledger_ids") or []:
            l_ref = db().collection("deposit_ledger").document(lid)
            e = l_ref.get(transaction=txn).to_dict()
            if e:
                ops += [("delete", l_ref), *summaries.deposit_ops(e, sign=-1)]
        change = {k: (before.get(k) if before.get(k) is not None else DELETE_FIELD) for k in UNDO_RESIDENT_FIELDS}
        change.update(place)
        change["updated_at"] = now_iso()
        after = {**r, **{k: v for k, v in change.items() if v is not DELETE_FIELD}}
        for k, v in change.items():
            if v is DELETE_FIELD:
                after.pop(k, None)
        _apply(txn, ops + [("delete", st_ref), ("update", ref, change), *summaries.resident_ops(r, after)])
        write_audit("RESIDENT_CHECKOUT_UNDONE", company_id=r["company_id"], resource_id=resident_id, actor=actor,
                    details={"reason": reason}, txn=txn)
        return after

    return run_txn(run)


def settlement_figures(*, held: int, dues: int, damage: int) -> dict:
    """Move-out arithmetic in whole paise: DEPOSIT_REFUND_PERCENT of the deposit is refundable, and dues and
    damage come out of that share first. Pure, so summaries and checks can reuse it."""
    refundable = held * settings.DEPOSIT_REFUND_PERCENT // 100
    owed = dues + damage
    covered = min(refundable, owed)
    return {"held": held, "owed": owed, "refundable": refundable, "covered": covered,
            "refund": refundable - covered, "still_owed": owed - covered}


def refund_if_leaving(held: float) -> float:
    """What a resident with this deposit gets back if they leave owing nothing."""
    return settlement_figures(held=_paise(held), dues=0, damage=0)["refund"] / 100


def get_settlement(resident_id: str) -> Optional[dict]:
    snap = db().collection("settlements").document(_doc_key(resident_id)).get()
    return snap.to_dict() if snap.exists else None


# A resident's place in the home. None here means "no longer there", so update_resident writes it as empty.
CLEARABLE_RESIDENT_FIELDS = ("bed_id", "room_id", "bed_number", "room_number")


def update_resident(resident_id: str, patch: dict) -> dict:
    """Writes the given fields. A None value is skipped (callers pass optional form fields), except for the
    bed and room fields, where None clears them."""
    patch = {k: v for k, v in patch.items() if v is not None or k in CLEARABLE_RESIDENT_FIELDS}
    patch["updated_at"] = now_iso()
    ref = db().collection("residents").document(resident_id)

    def body(txn):  # waits its turn when someone is editing the same person
        snap = ref.get(transaction=txn)
        txn.update(ref, patch)
        if snap.exists:
            before = _with_id(snap)
            summaries.write(txn, summaries.resident_ops(before, summaries.merged(before, patch)))

    run_transaction(body)
    return get_resident(resident_id) or {}


# ---------------------------------------------------------------------------
# payments
# ---------------------------------------------------------------------------

def payment_doc(*, company_id: str, property_id: str, resident_id: str, resident_name: str,
                room_number: Optional[str], amount: float, method: str = "UPI",
                status: str = "PENDING_VERIFICATION", billing_month: Optional[str] = None, **extra) -> dict:
    """The stored shape of a payment, for callers that write it inside their own transaction."""
    return {
        "company_id": company_id, "property_id": property_id, "resident_id": resident_id,
        "resident_name": resident_name, "room_number": room_number, "amount": float(amount),
        "method": method, "status": status, "billing_month": billing_month or this_month(),
        "bank_reference": None, "notes": None, "created_at": now_iso(), "paid_at": None, **extra,
    }


def create_payment(**fields) -> dict:
    pid = new_id()
    doc = payment_doc(**fields)
    db().collection("payments").document(pid).set(doc)
    doc["id"] = pid
    return doc


def _payments(**equals) -> list[dict]:
    """Every payment matching the given fields (equality only, so no composite index is needed)."""
    q = db().collection("payments")
    for field, value in equals.items():
        q = q.where(field, "==", value)
    return [_with_id(d) for d in stream_all(q)]


def list_payments(property_id: str, status: Optional[str] = None, limit: Optional[int] = None) -> list[dict]:
    """Newest first. `limit` trims after sorting, so it always keeps the newest payments."""
    items = _payments(property_id=property_id, **({"status": status} if status else {}))
    return sorted(items, key=lambda p: p.get("created_at") or "", reverse=True)[:limit]


def list_payments_for_month(property_id: str, billing_month: str) -> list[dict]:
    return _payments(property_id=property_id, billing_month=billing_month)


def list_rent_payments(resident_id: str, billing_month: str) -> list[dict]:
    return _payments(resident_id=resident_id, billing_month=billing_month)


def list_payments_paid_since(company_id: str, since: str) -> list[dict]:
    """The company's payments settled on or after an ISO date. Filters on paid_at alone because adding
    company_id to the query would need a composite index; other companies' rows are dropped here."""
    q = db().collection("payments").where("paid_at", ">=", since)
    return [p for p in map(_with_id, q.stream()) if p.get("company_id") == company_id and p.get("status") == "SUCCESS"]


def get_payment(payment_id: str) -> Optional[dict]:
    snap = db().collection("payments").document(payment_id).get()
    return _with_id(snap) if snap.exists else None


def list_payments_for_resident(resident_id: str) -> list[dict]:
    return sorted(_payments(resident_id=resident_id), key=lambda p: p.get("created_at") or "", reverse=True)


def list_payments_for_months(resident_id: str, months: list[str]) -> list[dict]:
    """One resident's payments for these billing months (30 months a query: Firestore's limit for "in")."""
    q = db().collection("payments").where("resident_id", "==", resident_id)
    return [_with_id(d) for i in range(0, len(months), 30)
            for d in stream_all(q.where("billing_month", "in", months[i:i + 30]))]


def list_waiting_payments(resident_id: str) -> list[dict]:
    """A resident's UPI payments waiting for the owner to confirm (at most a few at a time)."""
    return _payments(resident_id=resident_id, status="PENDING_VERIFICATION")


def list_payments_by_company(company_id: str, status: Optional[str] = None) -> list[dict]:
    return _payments(company_id=company_id, **({"status": status} if status else {}))


def update_payment(payment_id: str, patch: dict) -> dict:
    """For details only. Status changes go through the transactions in ops.py."""
    ref = db().collection("payments").document(payment_id)
    ref.update(patch)
    return {"id": payment_id, **ref.get().to_dict()}


# ---------------------------------------------------------------------------
# reports
# ---------------------------------------------------------------------------

def residents_for_report(property_id: str, statuses: Optional[tuple] = None) -> list[dict]:
    """Every resident of a home, optionally only those in the given statuses. Never truncated."""
    q = db().collection("residents").where("property_id", "==", property_id)
    queries = [q.where("status", "==", s) for s in statuses] if statuses else [q]
    return [_with_id(d) for one in queries for d in stream_all(one)]


OPEN_COMPLAINTS = ("OPEN", "PENDING", "ASSIGNED", "IN_PROGRESS")


def homes_overview(company_id: str, only: Optional[set] = None) -> dict:
    """The owner's home screen, from the summary documents (homes_overview_slow when they cannot be built
    right now). `only`: just these homes."""
    from app.firestore_db import screens

    props = [p for p in list_properties(company_id) if only is None or p["id"] in only]
    homes = screens.home_cards(props)
    return _overview(homes) if homes is not None else homes_overview_slow(company_id, only)


def homes_overview_slow(company_id: str, only: Optional[set] = None) -> dict:
    """homes_overview worked out from the records: every current resident and this month's payments of each
    home. The reference the summaries are checked against."""
    from app.firestore_db.ops import amount_due, property_invoices_slow as property_invoices

    props = [p for p in list_properties(company_id) if only is None or p["id"] in only]
    open_by_property: dict[str, int] = {}
    for st in OPEN_COMPLAINTS:
        for c in stream_all(db().collection("complaints").where("company_id", "==", company_id).where("status", "==", st)):
            pid = (c.to_dict() or {}).get("property_id")
            open_by_property[pid] = open_by_property.get(pid, 0) + 1
    collected_by_property: dict[str, float] = {}
    for pay in list_payments_paid_since(company_id, month_start_utc(this_month())):
        collected_by_property[pay.get("property_id")] = collected_by_property.get(pay.get("property_id"), 0) + pay["amount"]
    homes = []
    for p in props:
        residents = residents_for_report(p["id"], ("ACTIVE", "NOTICE_PERIOD", "PENDING_APPROVAL"))
        active = [r for r in residents if r.get("status") in ("ACTIVE", "NOTICE_PERIOD")]
        pending = [r for r in residents if r.get("status") == "PENDING_APPROVAL"]
        beds, rooms = list_beds_by_property(p["id"]), list_rooms(p["id"])
        occupied_beds = [b for b in beds if b.get("status") == "OCCUPIED"]
        waiting = list_payments(p["id"], status="PENDING_VERIFICATION")
        cash_waiting = sum(1 for pay in waiting if (pay.get("method") or "").upper() == "CASH")
        upi_waiting = sum(1 for pay in waiting if (pay.get("method") or "").upper() != "CASH" and pay.get("alerted"))
        collected = round(collected_by_property.get(p["id"], 0), 2)
        due = amount_due(property_invoices(p["id"], active))
        room_ids = {r["id"] for r in rooms}
        rooms_in_use = {b["room_id"] for b in occupied_beds}
        homes.append({
            "id": p["id"], "name": p["name"], "code": p["code"], "city": p.get("city"), "property_type": p.get("property_type"),
            "rooms": len(room_ids), "empty_rooms": len(room_ids - rooms_in_use), "beds": len(beds), "occupied_beds": len(occupied_beds),
            "free_beds": max(0, len(beds) - len(occupied_beds)),
            "occupancy_percent": round(len(occupied_beds) / len(beds) * 100, 1) if beds else None,
            "residents": len(active), "on_notice": len([r for r in active if r.get("status") == "NOTICE_PERIOD"]),
            "collected_this_month": collected, "rent_due": due,
            "open_complaints": open_by_property.get(p["id"], 0), "signups_waiting": len(pending),
            "kyc_to_verify": sum(1 for r in active if r.get("kyc_status") == "SUBMITTED"),
            "access_paused": sum(1 for r in active if not _with_portal(r).get("portal_enabled", True)),
            "upi_to_confirm": upi_waiting,
            "cash_to_confirm": cash_waiting,
        })
    return _overview(homes)


def _overview(homes: list[dict]) -> dict:
    total = lambda k: sum((h[k] or 0) for h in homes)  # noqa: E731
    t_beds, t_occ = total("beds"), total("occupied_beds")
    return {
        "homes": homes,
        "totals": {
            "homes": len(homes), "rooms": total("rooms"), "empty_rooms": total("empty_rooms"), "beds": t_beds,
            "occupied_beds": t_occ, "free_beds": max(0, t_beds - t_occ),
            "occupancy_percent": round(t_occ / t_beds * 100, 1) if t_beds else None, "residents": total("residents"),
            "on_notice": total("on_notice"), "collected_this_month": round(total("collected_this_month"), 2), "rent_due": round(total("rent_due"), 2),
            "open_complaints": total("open_complaints"), "signups_waiting": total("signups_waiting"), "kyc_to_verify": total("kyc_to_verify"),
            "access_paused": total("access_paused"), "upi_to_confirm": total("upi_to_confirm"), "cash_to_confirm": total("cash_to_confirm"),
        },
        "capacity": None,
    }


# ---------------------------------------------------------------------------
# kitchen
# ---------------------------------------------------------------------------

def get_kitchen_settings(property_id: str) -> dict:
    """A home that was never switched on or off by itself (e.g. added later) follows its company."""
    snap = db().collection("kitchen_settings").document(property_id).get()
    if snap.exists:
        return snap.to_dict()
    prop = get_property(property_id)
    return {"enabled": bool(prop) and company_kitchen_on(prop["company_id"])}


def set_kitchen_settings(property_id: str, enabled: bool) -> None:
    db().collection("kitchen_settings").document(property_id).set({"enabled": enabled})


def _kitchen_on_in(property_ids: list[str]) -> bool:
    refs = [db().collection("kitchen_settings").document(pid) for pid in property_ids]
    return any((s.to_dict() or {}).get("enabled") for s in db().get_all(refs)) if refs else False


def company_kitchen_on(company_id: str) -> bool:
    """On if the kitchen is on in any home. Companies last switched before `kitchen_enabled` was kept
    on the company are worked out from their homes."""
    flag = (get_company(company_id) or {}).get("kitchen_enabled")
    return bool(flag) if flag is not None else _kitchen_on_in([p["id"] for p in list_properties(company_id)])


def switch_kitchen(company_id: str, enabled: bool, property_id: Optional[str] = None) -> bool:
    """Switches one home, or the whole company, and returns whether the kitchen is now on anywhere."""
    homes = [p["id"] for p in list_properties(company_id)]
    for pid in [property_id] if property_id else homes:
        set_kitchen_settings(pid, enabled)
    anywhere = enabled or bool(property_id and _kitchen_on_in(homes))
    update_company(company_id, {"kitchen_enabled": anywhere})
    return anywhere


# A kitchen login is an ordinary `users` document with role KITCHEN, so sign-in, sessions and lockouts
# work as for everyone else. Logins made before that sit in `kitchen_staff` and are moved over, under
# the same id, the first time they are listed, changed or used.

def _adopt_kitchen_staff(staff_id: str) -> None:
    old = db().collection("kitchen_staff").document(staff_id)

    def run(txn):
        snap = old.get(transaction=txn)
        if not snap.exists:
            return
        d = snap.to_dict()
        mine, owner = {"kitchen_staff_id": staff_id}, {"user_id": staff_id}
        user = _user_doc(company_id=d.get("company_id"), role_name="KITCHEN", full_name=d.get("name") or "Kitchen",
                         password=secrets.token_urlsafe(16), phone=normalize_phone(d.get("phone")) or d.get("phone"),
                         username=d.get("username"), is_active=d.get("is_active", True))
        user["password_hash"] = d.get("password_hash") or user["password_hash"]
        ops: list[tuple] = []
        for ident in filter(None, (user["username"], user["phone"])):
            refs = _index_refs(ident)
            held = [(ref, ref.get(transaction=txn)) for ref in refs]
            # A number or name that has gone to someone else meanwhile stays theirs.
            if all(not s.exists or s.to_dict() == mine or _claim_is_stale(txn, s.to_dict() or {}) for _, s in held):
                ops += [("set", refs[0], owner)] + [("delete", ref) for ref, s in held[1:] if s.exists]
        _apply(txn, ops + [("set", db().collection("users").document(staff_id), user), ("delete", old)])

    run_txn(run)


def list_kitchen_staff(company_id: str) -> list[dict]:
    for old in db().collection("kitchen_staff").where("company_id", "==", company_id).stream():
        _adopt_kitchen_staff(old.id)
    q = db().collection("users").where("company_id", "==", company_id).where("role_name", "==", "KITCHEN")
    return sorted((_with_id(d) for d in q.stream()), key=lambda u: (u.get("created_at") or "", u["id"]))


def create_kitchen_staff(*, company_id: str, full_name: str, username: str, phone: str, password: str) -> dict:
    """They sign in with the username or the mobile number, so both must be free."""
    number = normalize_phone(phone)
    if not number:
        raise BadRequestError("Enter a valid 10-digit mobile number.")
    if (normalize_phone(username) if re.fullmatch(r"[\d.-]+", username) else number) != number:
        raise BadRequestError("A username cannot be someone else's mobile number. Use a name, or their own number.")
    ensure_password_allowed({"role_name": "KITCHEN", "username": username, "phone": number, "full_name": full_name}, password)
    return create_user(company_id=company_id, role_name="KITCHEN", full_name=full_name, password=password,
                       phone=number, username=username)


def get_kitchen_staff(staff_id: str) -> Optional[dict]:
    _adopt_kitchen_staff(staff_id)
    user = get_user(staff_id)
    return user if user and user.get("role_name") == "KITCHEN" else None


def update_kitchen_staff(staff_id: str, *, is_active: Optional[bool] = None, password: Optional[str] = None) -> dict:
    """A new password or a switch-off signs them out everywhere. While switched off, their username and
    number may go to someone else, so switching on again takes them back or is refused."""
    user = get_kitchen_staff(staff_id) or {}
    patch: dict = {}
    if password:
        ensure_password_allowed(user, password)
        patch |= {"password_hash": get_password_hash(password), "password_changed_at": now_iso()}
    if is_active is not None:
        patch["is_active"] = is_active
    if password or is_active is False:
        patch |= _revoke_patch()
    if patch:
        claims = [user.get("username"), user.get("phone")] if is_active else []
        claim_login_identifiers({"user_id": staff_id}, claims, also=[("update", db().collection("users").document(staff_id), patch)])
    if password:
        clear_attempts(f"login:{staff_id}")
    return get_user(staff_id) or {}


def meal_day_ref(property_id: str, day: str):
    return db().collection("meal_days").document(f"{property_id}_{day}")


def empty_meal_day() -> dict:
    return {"served": {"BREAKFAST": 0, "LUNCH": 0, "DINNER": 0}, "recent": []}


def add_to_meal_day(totals: dict, *, name: Optional[str], room: Optional[str], meal: str, served_at: str) -> dict:
    """The kitchen's day after one more serving: its count, and the newest 25 for "Recently scanned"."""
    totals["served"][meal] = totals["served"].get(meal, 0) + 1
    totals["recent"] = [{"name": name, "room": room, "meal": meal, "served_at": served_at}] + (totals.get("recent") or [])[:24]
    return totals


def record_scan(property_id: str, resident_id: str, name: Optional[str], room: Optional[str], meal: str,
                at: Optional[datetime] = None) -> None:
    """Adds one serving to a home's kitchen feed for today (India time). Scans themselves go through
    meals.scan, which also makes sure a resident is served once per meal."""
    at = at or datetime.now(timezone.utc)
    ref = meal_day_ref(property_id, at.astimezone(ZoneInfo(settings.PG_TIMEZONE)).date().isoformat())

    def run(txn):
        totals = ref.get(transaction=txn).to_dict() or empty_meal_day()
        txn.set(ref, add_to_meal_day(totals, name=name, room=room, meal=meal, served_at=at.isoformat()))

    run_txn(run)


def seed_recent_scans(property_id: str, entries: list[dict]) -> None:
    """Demo convenience: pre-populate today's feed so the kitchen screen has something to show."""
    day = datetime.now(ZoneInfo(settings.PG_TIMEZONE)).date().isoformat()
    served = empty_meal_day()["served"]
    for e in entries:
        served[e["meal"]] = served.get(e["meal"], 0) + 1
    meal_day_ref(property_id, day).set({"served": served, "recent": entries})


# ---------------------------------------------------------------------------
# complaints
# ---------------------------------------------------------------------------

MAX_OPEN_COMPLAINTS = 10  # per resident; the owner resolving one makes room for the next


def create_complaint(*, company_id: str, property_id: str, resident_id: str, resident_name: str,
                      room_number: str, category: str, title: str, description: str,
                      priority: str = "MEDIUM", photo_path: Optional[str] = None) -> dict:
    cid = newest_first_id()
    doc = {
        "company_id": company_id, "property_id": property_id, "resident_id": resident_id,
        "resident_name": resident_name, "room_number": room_number, "category": category,
        "title": title, "description": description, "priority": priority, "status": "OPEN",
        "assigned_staff_id": None, "assigned_staff_name": None, "resolution_notes": None,
        "photo_path": photo_path, "created_at": now_iso(),
    }
    doc["updated_at"] = doc["created_at"]
    from app.firestore_db.complaint_photos import plan_attach

    lock = db().collection("resident_limits").document(resident_id)  # written each time, so overlapping sends are counted

    def body(txn):
        lock.get(transaction=txn)
        mine = db().collection("complaints").where("resident_id", "==", resident_id)
        waiting = sum(1 for st in OPEN_COMPLAINTS for _ in mine.where("status", "==", st).limit(MAX_OPEN_COMPLAINTS).stream(transaction=txn))
        if waiting >= MAX_OPEN_COMPLAINTS:
            raise TooManyRequestsError(f"You already have {waiting} open complaints. Your PG needs to resolve some before you can add more.")
        claim = plan_attach(txn, photo_path, resident_id, cid) if photo_path else None
        if claim:
            txn.update(*claim)
        txn.set(lock, {"updated_at": now_iso()}, merge=True)
        txn.set(db().collection("complaints").document(cid), doc)

    run_transaction(body)
    return {**doc, "id": cid}


def _complaint(d: dict) -> dict:
    """Complaints from before `updated_at` was kept last changed when resolved, else when raised."""
    return {**d, "updated_at": d.get("updated_at") or d.get("resolved_at") or d.get("created_at")}


def list_complaints(company_id: str, limit: int = 100, after: Optional[str] = None) -> list[dict]:
    return [_complaint(c) for c in newest(db().collection("complaints").where("company_id", "==", company_id), limit, after)]


def list_open_complaints(company_id: str) -> list[dict]:
    """All of them, newest first, however many there are."""
    mine = db().collection("complaints").where("company_id", "==", company_id)
    out = [_complaint(_with_id(d)) for st in OPEN_COMPLAINTS for d in stream_all(mine.where("status", "==", st))]
    return sorted(out, key=lambda c: c.get("created_at") or "", reverse=True)


def list_done_complaints(company_id: str, limit: int, after: Optional[str] = None) -> list[dict]:
    mine = db().collection("complaints").where("company_id", "==", company_id)
    out = [_complaint(c) for st in ("RESOLVED", "CLOSED") for c in newest(mine.where("status", "==", st), limit, after)]
    return sorted(out, key=lambda c: c.get("created_at") or "", reverse=True)[:limit]


def list_complaints_for_resident(resident_id: str) -> list[dict]:
    q = db().collection("complaints").where("resident_id", "==", resident_id)
    out = [_complaint(_with_id(d)) for d in q.stream()]
    out.sort(key=lambda c: c.get("created_at") or "", reverse=True)
    return out


def get_complaint(complaint_id: str) -> Optional[dict]:
    snap = db().collection("complaints").document(complaint_id).get()
    return _complaint(_with_id(snap)) if snap.exists else None


def assign_complaint(complaint_id: str, *, staff_id: str, staff_name: str) -> dict:
    ref = db().collection("complaints").document(complaint_id)

    def body(txn):
        if (ref.get(transaction=txn).to_dict() or {}).get("status") not in OPEN_COMPLAINTS:
            raise ConflictError("This complaint is already resolved.")
        txn.update(ref, {"assigned_staff_id": staff_id, "assigned_staff_name": staff_name, "status": "ASSIGNED", "updated_at": now_iso()})

    run_transaction(body)
    return _with_id(ref.get())


def resolve_complaint(complaint_id: str, *, resolution_notes: str, status: str = "RESOLVED") -> dict:
    ref = db().collection("complaints").document(complaint_id)
    now = now_iso()
    ref.update({"status": status, "resolution_notes": resolution_notes, "resolved_at": now, "updated_at": now})
    return _with_id(ref.get())


# ---------------------------------------------------------------------------
# staff
# ---------------------------------------------------------------------------

def create_staff(*, company_id: str, property_id: Optional[str], name: str, role: str, phone: str,
                  salary: float = 0, joining_date: Optional[str] = None) -> dict:
    sid = new_id()
    doc = {"company_id": company_id, "property_id": property_id, "name": name.strip(), "role": role,
           "phone": phone, "salary": salary, "joining_date": joining_date, "is_active": True,
           "created_at": now_iso()}
    db().collection("staff").document(sid).set(doc)
    doc["id"] = sid
    return doc


def list_staff(company_id: str) -> list[dict]:
    q = db().collection("staff").where("company_id", "==", company_id)
    return [_with_id(d) for d in q.stream()]


def get_staff(staff_id: str) -> Optional[dict]:
    if not _is_doc_id(staff_id):
        return None
    snap = db().collection("staff").document(staff_id).get()
    return _with_id(snap) if snap.exists else None


def update_staff(staff_id: str, patch: dict) -> dict:
    db().collection("staff").document(staff_id).update(patch)
    return get_staff(staff_id)


def deactivate_staff(staff_id: str) -> None:
    db().collection("staff").document(staff_id).update({"is_active": False})


# ---------------------------------------------------------------------------
# announcements
# ---------------------------------------------------------------------------

def create_announcement(*, company_id: str, title: str, content: str, property_id: Optional[str] = None,
                        is_active: bool = True) -> dict:
    aid = new_id()
    doc = {"company_id": company_id, "property_id": property_id, "title": title, "content": content,
           "is_active": is_active, "created_at": now_iso(), "updated_at": now_iso()}
    db().collection("announcements").document(aid).set(doc)
    doc["id"] = aid
    return doc


def list_announcements(company_id: str) -> list[dict]:
    q = db().collection("announcements").where("company_id", "==", company_id)
    out = [_with_id(d) for d in q.stream()]
    out.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return out


def list_announcements_for_property(property_id: str) -> list[dict]:
    """Residents see announcements aimed at their own property plus company-wide ones (property_id None)."""
    prop = get_property(property_id)
    if not prop:
        return []
    q = db().collection("announcements").where("company_id", "==", prop["company_id"]).where("is_active", "==", True)
    out = [_with_id(d) for d in q.stream() if d.to_dict().get("property_id") in (None, property_id)]
    out.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return out


def get_announcement(announcement_id: str) -> Optional[dict]:
    snap = db().collection("announcements").document(announcement_id).get()
    return _with_id(snap) if snap.exists else None


def update_announcement(announcement_id: str, patch: dict) -> dict:
    patch = {**patch, "updated_at": now_iso()}
    db().collection("announcements").document(announcement_id).update(patch)
    return get_announcement(announcement_id)


def delete_announcement(announcement_id: str) -> None:
    db().collection("announcements").document(announcement_id).delete()


# ---------------------------------------------------------------------------
# food menus
# ---------------------------------------------------------------------------

def _menu_slot(m: dict) -> tuple[str, str]:
    return str(m.get("day_of_week")).strip().upper(), str(m.get("meal_type")).strip().upper()


def _save_menu_slot(property_id: str, slot: tuple[str, str], ref, write: Callable) -> None:
    """Runs write(txn) unless another entry already holds that day and meal."""
    lock = db().collection("food_menu_locks").document(property_id)  # written each time, so overlapping saves are seen

    def body(txn):
        lock.get(transaction=txn)
        q = db().collection("food_menus").where("property_id", "==", property_id)
        if any(d.id != ref.id and _menu_slot(d.to_dict() or {}) == slot for d in q.stream(transaction=txn)):
            raise ConflictError(f"There is already a {slot[1].lower()} for {slot[0].capitalize()}. Refresh and edit that one.")
        txn.set(lock, {"updated_at": now_iso()})
        write(txn)

    run_transaction(body)


def create_food_menu(*, property_id: str, day_of_week: str, meal_type: str, dishes: list[str],
                      start_time: Optional[str] = None, end_time: Optional[str] = None, is_active: bool = True) -> dict:
    """Raises ConflictError if that day already has that meal."""
    mid = new_id()
    doc = {"property_id": property_id, "day_of_week": day_of_week, "meal_type": meal_type,
           "dishes": dishes, "start_time": start_time, "end_time": end_time, "is_active": is_active,
           "has_image": False, "created_at": now_iso(), "updated_at": now_iso()}
    ref = db().collection("food_menus").document(mid)
    _save_menu_slot(property_id, _menu_slot(doc), ref, lambda txn: txn.set(ref, doc))
    doc["id"] = mid
    return doc


def list_food_menu(property_id: str) -> list[dict]:
    """One entry per day and meal. Where duplicates were saved in the past, the one changed last counts."""
    q = db().collection("food_menus").where("property_id", "==", property_id)
    items = sorted((_with_id(d) for d in q.stream()), key=lambda m: (m.get("updated_at") or "", m["id"]))
    return list({_menu_slot(m): m for m in items}.values())


def get_food_menu_item(menu_id: str) -> Optional[dict]:
    snap = db().collection("food_menus").document(menu_id).get()
    return _with_id(snap) if snap.exists else None


def update_food_menu_item(menu_id: str, patch: dict) -> dict:
    patch = {**patch, "updated_at": now_iso()}
    ref = db().collection("food_menus").document(menu_id)
    if "day_of_week" in patch or "meal_type" in patch:
        merged = {**(get_food_menu_item(menu_id) or {}), **patch}
        _save_menu_slot(merged["property_id"], _menu_slot(merged), ref, lambda txn: txn.update(ref, patch))
    else:
        ref.update(patch)
    return get_food_menu_item(menu_id)


def delete_food_menu_item(menu_id: str) -> None:
    db().collection("meal_photos").document(menu_id).delete()
    db().collection("food_menus").document(menu_id).delete()


# ---------------------------------------------------------------------------
# company settings
# ---------------------------------------------------------------------------

def get_company(company_id: str) -> Optional[dict]:
    snap = db().collection("companies").document(company_id).get()
    return _with_id(snap) if snap.exists else None


def update_company(company_id: str, patch: dict) -> dict:
    db().collection("companies").document(company_id).update(patch)
    return get_company(company_id)


def mark_first_login_notified(resident_id: str) -> None:
    db().collection("residents").document(resident_id).update({"first_login_notified": True})
