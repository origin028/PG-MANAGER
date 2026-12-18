"""Firestore reads/writes for the no-cost demo path. Every function here does the minimum number
of document reads for its screen (no joins): residents, payments and beds carry denormalized copies
of the fields their list screens show (room number, resident name, ...).
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.exceptions import BedCapacityExceededError, ConflictError, TooManyRequestsError
from app.core.security import get_password_hash, verify_password
from app.firestore_db.client import db
from app.firestore_db.fsutil import newest, newest_first_id, run_transaction, stream_all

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


# ---------------------------------------------------------------------------
# users / auth
# ---------------------------------------------------------------------------

def _index_user(user_id: str, doc: dict) -> None:
    for ident in filter(None, [doc.get("email"), doc.get("phone"), doc.get("username")]):
        db().collection("login_index").document(ident).set({"user_id": user_id})


def create_user(
    *, company_id: str, role_name: str, full_name: str, password: str,
    email: Optional[str] = None, phone: Optional[str] = None, username: Optional[str] = None,
    property_ids: Optional[list] = None, is_active: bool = True, is_verified: bool = True,
) -> dict:
    uid = new_id()
    doc = {
        "company_id": company_id, "role_name": role_name, "full_name": full_name.strip(),
        "email": email.strip().lower() if email else None,
        "phone": phone.strip() if phone else None,
        "username": username.strip().lower() if username else None,
        "password_hash": get_password_hash(password),
        "is_active": is_active, "is_verified": is_verified,
        "property_ids": property_ids or [], "created_at": now_iso(),
    }
    db().collection("users").document(uid).set(doc)
    _index_user(uid, doc)
    doc["id"] = uid
    return doc


def get_user(user_id: str) -> Optional[dict]:
    snap = db().collection("users").document(user_id).get()
    return _with_id(snap) if snap.exists else None


def authenticate(identifier: str, password: str) -> Optional[dict]:
    idx = db().collection("login_index").document(identifier.strip().lower()).get()
    if not idx.exists:
        return None
    user = get_user(idx.to_dict()["user_id"])
    if not user or not user.get("is_active") or not verify_password(password, user["password_hash"]):
        return None
    return user


def sync_login_identifiers(user_id: str, *, email: Optional[str], phone: Optional[str]) -> None:
    """Keep a login's email/phone (and the sign-in index) in step with its resident record."""
    user = get_user(user_id)
    if not user:
        return
    email = (email or "").strip().lower() or None
    phone = (phone or "").strip() or None
    for old, new in ((user.get("email"), email), (user.get("phone"), phone)):
        if old and old != new:
            idx = db().collection("login_index").document(old).get()
            if idx.exists and (idx.to_dict() or {}).get("user_id") == user_id:
                idx.reference.delete()
    db().collection("users").document(user_id).update({"email": email, "phone": phone})
    _index_user(user_id, {"email": email, "phone": phone, "username": user.get("username")})


def set_user_password(user_id: str, password: str) -> None:
    db().collection("users").document(user_id).update({"password_hash": get_password_hash(password)})


def get_user_by_email(email: str) -> Optional[dict]:
    idx = db().collection("login_index").document(email.strip().lower()).get()
    if not idx.exists:
        return None
    return get_user(idx.to_dict()["user_id"])


def save_password_otp(email: str, otp: str, expires_minutes: int) -> None:
    """One PASSWORD_CHANGE-purpose code per email -- backs both the welcome-email invite link
    (long expiry) and the ad-hoc forgot-password screen (short expiry); a new one overwrites
    any unused prior code for that email, same as the Postgres path's OTPVerification table."""
    norm = email.strip().lower()
    now = datetime.now(timezone.utc)
    db().collection("password_otps").document(norm).set({
        "otp": otp, "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=expires_minutes)).isoformat(),
    })


def get_password_otp(email: str) -> Optional[dict]:
    snap = db().collection("password_otps").document(email.strip().lower()).get()
    return snap.to_dict() if snap.exists else None


def clear_password_otp(email: str) -> None:
    db().collection("password_otps").document(email.strip().lower()).delete()


# ---------------------------------------------------------------------------
# KYC document photos
# ---------------------------------------------------------------------------
# No object storage is configured for this deployment (no billing account on the
# GCP project the Firestore database lives in, and the owner has no card to add one) --
# so a resident's ID photos are stored as base64 directly on a Firestore document instead
# of in a bucket. MAX_KYC_DOC_BYTES keeps each one safely under Firestore's 1 MiB/doc limit
# once base64's ~33% size overhead is added.
MAX_KYC_DOC_BYTES = 740_000


def save_kyc_document(resident_id: str, doc_type: str, content_type: str, data: bytes) -> None:
    import base64
    db().collection("kyc_documents").document(f"{resident_id}_{doc_type}").set({
        "resident_id": resident_id, "doc_type": doc_type, "content_type": content_type,
        "data_b64": base64.b64encode(data).decode("ascii"), "uploaded_at": now_iso(),
    })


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
    snap = db().collection("properties").document(property_id).get()
    return _with_id(snap) if snap.exists else None


def update_property(property_id: str, patch: dict) -> dict:
    db().collection("properties").document(property_id).update(patch)
    return get_property(property_id)


def deactivate_property(property_id: str) -> dict:
    db().collection("properties").document(property_id).update({"is_active": False})
    return get_property(property_id)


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
    return [_with_id(d) for d in q.stream()]


def get_room(room_id: str) -> Optional[dict]:
    snap = db().collection("rooms").document(room_id).get()
    return _with_id(snap) if snap.exists else None


def create_bed(*, property_id: str, room_id: str, room_number: str, bed_number: str, monthly_rent: float) -> dict:
    bid = new_id()
    doc = {"property_id": property_id, "room_id": room_id, "room_number": room_number,
           "bed_number": bed_number, "monthly_rent": monthly_rent, "status": "AVAILABLE", "is_active": True}
    db().collection("beds").document(bid).set(doc)
    doc["id"] = bid
    return doc


def list_available_beds(property_id: str) -> list[dict]:
    q = (db().collection("beds").where("property_id", "==", property_id)
         .where("status", "==", "AVAILABLE").where("is_active", "==", True))
    return [_with_id(d) for d in q.stream()]


def list_beds_by_room(room_id: str) -> list[dict]:
    q = db().collection("beds").where("room_id", "==", room_id).where("is_active", "==", True)
    return [_with_id(d) for d in q.stream()]


def list_beds_by_property(property_id: str) -> list[dict]:
    q = db().collection("beds").where("property_id", "==", property_id).where("is_active", "==", True)
    return [_with_id(d) for d in q.stream()]


def get_bed(bed_id: str) -> Optional[dict]:
    snap = db().collection("beds").document(bed_id).get()
    return _with_id(snap) if snap.exists else None


def set_bed_status(bed_id: str, status: str) -> None:
    db().collection("beds").document(bed_id).update({"status": status})


def update_room(room_id: str, patch: dict) -> dict:
    db().collection("rooms").document(room_id).update(patch)
    return get_room(room_id)


def archive_room(room_id: str) -> None:
    """Soft-delete: used when the room has resident history, so past rent/resident records keep
    a valid room_id to point at instead of a dangling reference."""
    db().collection("rooms").document(room_id).update({"is_active": False})


def delete_room_hard(room_id: str) -> None:
    """Only safe when nobody has ever lived in the room (checked by the caller)."""
    db().collection("rooms").document(room_id).delete()


def room_has_resident_history(room_id: str) -> bool:
    q = db().collection("residents").where("room_id", "==", room_id).limit(1)
    return bool(list(q.stream()))


def deactivate_bed(bed_id: str) -> None:
    db().collection("beds").document(bed_id).update({"is_active": False})


def delete_bed(bed_id: str) -> None:
    db().collection("beds").document(bed_id).delete()


def _bed_limit(company: dict) -> int:
    return int(company.get("bed_limit") or 250)


def _provisioned_beds(company_id: str, txn=None) -> int:
    """Every bed set up in any of the company's homes, occupied or not. A count query, so it costs about one read per home."""
    homes = db().collection("properties").where("company_id", "==", company_id).stream(transaction=txn)
    return sum(int(db().collection("beds").where("property_id", "==", h.id).where("is_active", "==", True)
                   .count().get(transaction=txn)[0][0].value) for h in homes)


def provision_beds(company_id: str, room: dict, count: int, monthly_rent: float, *, new_room: bool = False) -> list[dict]:
    """Adds `count` beds to a room (creating the room too, if new) unless that takes the company over its
    bed limit. The company document is the lock: two requests cannot both take the last free places."""
    company_ref = db().collection("companies").document(company_id)
    room_ref = db().collection("rooms").document(room["id"])

    def body(txn):
        limit = _bed_limit(company_ref.get(transaction=txn).to_dict() or {})
        here = db().collection("beds").where("room_id", "==", room["id"]).where("is_active", "==", True)
        start = 0 if new_room else len(list(here.stream(transaction=txn)))
        if count and _provisioned_beds(company_id, txn) + count > limit:
            raise BedCapacityExceededError(f"Your organization has reached its maximum bed capacity of {limit}. Please contact Origin for assistance.")
        if new_room:
            txn.set(room_ref, {k: v for k, v in room.items() if k != "id"})
        beds = []
        for i in range(start, start + count):
            bed = {"property_id": room["property_id"], "room_id": room["id"], "room_number": room["room_number"],
                   "bed_number": chr(65 + i) if i < 8 else str(i + 1), "monthly_rent": monthly_rent, "status": "AVAILABLE", "is_active": True}
            ref = db().collection("beds").document(new_id())
            txn.set(ref, bed)
            beds.append({**bed, "id": ref.id})
        if count:
            txn.update(company_ref, {"beds_changed_at": now_iso()})
        return beds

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

def onboard_resident(*, company_id: str, property_id: str, property_name: str, full_name: str,
                      phone: str, email: Optional[str], extra: dict) -> dict:
    """Owner-created resident: active immediately (mirrors POST /residents onboard_resident)."""
    rid = new_id()
    doc = {
        "company_id": company_id, "property_id": property_id, "property_name": property_name,
        "user_id": None, "full_name": full_name.strip(), "phone": phone.strip(),
        "email": (email or "").strip().lower() or None,
        "room_id": None, "room_number": None, "bed_id": None, "bed_number": None,
        "monthly_rent": float(extra.get("monthly_rent") or 0), "security_deposit": float(extra.get("security_deposit") or 0),
        "check_in_date": extra.get("check_in_date"), "status": "ACTIVE", "approval_status": "APPROVED",
        "kyc_status": "PENDING", "portal_enabled": True, "rent_due_day": 5,
        "date_of_birth": extra.get("date_of_birth"), "gender": extra.get("gender"), "occupation": extra.get("occupation"),
        "emergency_contact_name": extra.get("emergency_contact_name"), "emergency_contact_phone": extra.get("emergency_contact_phone"),
        "created_at": now_iso(), "updated_at": now_iso(),
    }
    if extra.get("room_id") and extra.get("bed_id"):
        bed = get_bed(extra["bed_id"])
        if bed:
            doc.update(room_id=extra["room_id"], room_number=bed.get("room_number"), bed_id=extra["bed_id"], bed_number=bed.get("bed_number"))
            set_bed_status(extra["bed_id"], "OCCUPIED")
    db().collection("residents").document(rid).set(doc)
    doc["id"] = rid
    link_resident_login(rid, doc["phone"])
    return doc


def request_resident_signup(*, company_id: str, property_id: str, property_name: str, full_name: str,
                             phone: str, email: Optional[str], extra: Optional[dict] = None) -> dict:
    """Self/registration-style signup: lands PENDING_APPROVAL, same shape as onboard_resident."""
    rid = new_id()
    extra = extra or {}
    doc = {
        "company_id": company_id, "property_id": property_id, "property_name": property_name,
        "user_id": None, "full_name": full_name.strip(), "phone": phone.strip(),
        "email": (email or "").strip().lower() or None,
        "room_id": None, "room_number": None, "bed_id": None, "bed_number": None,
        "monthly_rent": 0.0, "security_deposit": 0.0, "check_in_date": None,
        "status": "PENDING_APPROVAL", "approval_status": "PENDING_APPROVAL", "kyc_status": "PENDING",
        "portal_enabled": True, "rent_due_day": 5,
        "date_of_birth": extra.get("date_of_birth"), "gender": extra.get("gender"), "occupation": extra.get("occupation"),
        "emergency_contact_name": extra.get("emergency_contact"),
        "created_at": now_iso(), "updated_at": now_iso(),
    }
    db().collection("residents").document(rid).set(doc)
    doc["id"] = rid
    return doc


# ---------------------------------------------------------------------------
# resident self-registration OTP (pending, pre-account) + resident login accounts
# ---------------------------------------------------------------------------

def save_pending_registration(phone: str, otp: str, data: dict) -> None:
    db().collection("pending_registrations").document(phone).set({"otp": otp, "data": data, "created_at": now_iso()})


def get_pending_registration(phone: str) -> Optional[dict]:
    snap = db().collection("pending_registrations").document(phone).get()
    return snap.to_dict() if snap.exists else None


def clear_pending_registration(phone: str) -> None:
    db().collection("pending_registrations").document(phone).delete()


def link_resident_login(resident_id: str, password: str) -> dict:
    """Creates (or resets) a password login for an existing resident, e.g. so the owner can hand
    out credentials, or a freshly-approved self-registered resident can sign in."""
    resident = get_resident(resident_id)
    if not resident:
        raise ValueError("resident not found")
    if resident.get("user_id"):
        set_user_password(resident["user_id"], password)
        return get_user(resident["user_id"])
    user = create_user(company_id=resident["company_id"], role_name="RESIDENT", full_name=resident["full_name"],
                        email=resident.get("email"), phone=resident.get("phone"), password=password,
                        property_ids=[resident["property_id"]])
    db().collection("residents").document(resident_id).update({"user_id": user["id"]})
    return user


def list_residents(property_id: str, status: Optional[str] = None, limit: int = 100) -> list[dict]:
    q = db().collection("residents").where("property_id", "==", property_id)
    if status:
        q = q.where("status", "==", status)
    return [_with_id(d) for d in q.limit(limit).stream()]


def list_pending_approvals(property_id: str) -> list[dict]:
    return list_residents(property_id, status="PENDING_APPROVAL")


def get_resident(resident_id: str) -> Optional[dict]:
    snap = db().collection("residents").document(resident_id).get()
    return _with_id(snap) if snap.exists else None


def get_resident_by_user_id(user_id: str) -> Optional[dict]:
    q = db().collection("residents").where("user_id", "==", user_id).limit(1)
    docs = list(q.stream())
    return _with_id(docs[0]) if docs else None


def approve_resident(resident_id: str, *, room_id: str, bed_id: str, monthly_rent: float, rent_due_day: int) -> dict:
    bed = get_bed(bed_id)
    patch = {
        "status": "ACTIVE", "approval_status": "APPROVED",
        "room_id": room_id, "room_number": bed.get("room_number") if bed else None,
        "bed_id": bed_id, "bed_number": bed.get("bed_number") if bed else None,
        "monthly_rent": monthly_rent, "rent_due_day": rent_due_day,
        "check_in_date": datetime.now(timezone.utc).date().isoformat(), "updated_at": now_iso(),
    }
    db().collection("residents").document(resident_id).update(patch)
    set_bed_status(bed_id, "OCCUPIED")
    doc = get_resident(resident_id) or {}
    if doc:
        link_resident_login(resident_id, doc["phone"])
        doc = get_resident(resident_id) or doc
    doc["kyc_days_left"] = 7
    return doc


def reject_resident(resident_id: str, reason: str) -> dict:
    db().collection("residents").document(resident_id).update(
        {"status": "REJECTED", "approval_status": "REJECTED", "rejection_reason": reason, "updated_at": now_iso()}
    )
    return get_resident(resident_id) or {}


def record_deposit(resident_id: str, amount: float) -> None:
    db().collection("residents").document(resident_id).update({"security_deposit": amount, "updated_at": now_iso()})


def set_resident_access(resident_id: str, enabled: bool) -> dict:
    db().collection("residents").document(resident_id).update({"portal_enabled": enabled, "updated_at": now_iso()})
    return get_resident(resident_id) or {}


def update_resident(resident_id: str, patch: dict) -> dict:
    patch = {k: v for k, v in patch.items() if v is not None}
    patch["updated_at"] = now_iso()
    db().collection("residents").document(resident_id).update(patch)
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
        "method": method, "status": status, "billing_month": billing_month or datetime.now(timezone.utc).strftime("%Y-%m"),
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


def list_payments_by_company(company_id: str, status: Optional[str] = None) -> list[dict]:
    return _payments(company_id=company_id, **({"status": status} if status else {}))


def update_payment(payment_id: str, patch: dict) -> dict:
    """For details only. Status changes go through the transactions in ops.py."""
    ref = db().collection("payments").document(payment_id)
    ref.update(patch)
    return {"id": payment_id, **ref.get().to_dict()}


def record_manual_payment(*, company_id: str, property_id: str, resident_id: str, resident_name: str,
                           room_number: Optional[str], amount: float, notes: Optional[str] = None) -> dict:
    """Owner records a payment directly as settled (cash/bank transfer collected in person)."""
    return create_payment(company_id=company_id, property_id=property_id, resident_id=resident_id,
                          resident_name=resident_name, room_number=room_number, amount=amount,
                          method="MANUAL", status="SUCCESS", notes=notes, paid_at=now_iso())


# ---------------------------------------------------------------------------
# reports
# ---------------------------------------------------------------------------

def residents_for_report(property_id: str, statuses: Optional[tuple] = None) -> list[dict]:
    """Every resident of a home, optionally only those in the given statuses. Never truncated."""
    q = db().collection("residents").where("property_id", "==", property_id)
    queries = [q.where("status", "==", s) for s in statuses] if statuses else [q]
    return [_with_id(d) for one in queries for d in stream_all(one)]


OPEN_COMPLAINTS = ("OPEN", "PENDING", "ASSIGNED", "IN_PROGRESS")


def homes_overview(company_id: str) -> dict:
    """The owner's home screen: opened often, so it reads only this month's settled payments and what is
    open right now, not whole collections. Each of those reads is complete."""
    props = list_properties(company_id)
    month_start = datetime.now(timezone.utc).strftime("%Y-%m")
    open_by_property: dict[str, int] = {}
    for st in OPEN_COMPLAINTS:
        for c in stream_all(db().collection("complaints").where("company_id", "==", company_id).where("status", "==", st)):
            pid = (c.to_dict() or {}).get("property_id")
            open_by_property[pid] = open_by_property.get(pid, 0) + 1
    collected_by_property: dict[str, float] = {}
    for pay in list_payments_paid_since(company_id, month_start):
        collected_by_property[pay.get("property_id")] = collected_by_property.get(pay.get("property_id"), 0) + pay["amount"]
    homes = []
    for p in props:
        residents = residents_for_report(p["id"], ("ACTIVE", "NOTICE_PERIOD", "PENDING_APPROVAL"))
        active = [r for r in residents if r.get("status") in ("ACTIVE", "NOTICE_PERIOD")]
        pending = [r for r in residents if r.get("status") == "PENDING_APPROVAL"]
        beds = [_with_id(d) for d in db().collection("beds").where("property_id", "==", p["id"]).stream()]
        occupied_beds = [b for b in beds if b.get("status") == "OCCUPIED"]
        waiting = list_payments(p["id"], status="PENDING_VERIFICATION")
        collected = collected_by_property.get(p["id"], 0)
        pending_amt = sum(pay["amount"] for pay in waiting)
        room_ids = {b["room_id"] for b in beds}
        rooms_in_use = {b["room_id"] for b in occupied_beds}
        homes.append({
            "id": p["id"], "name": p["name"], "code": p["code"], "city": p.get("city"), "property_type": p.get("property_type"),
            "rooms": len(room_ids), "empty_rooms": len(room_ids - rooms_in_use), "beds": len(beds), "occupied_beds": len(occupied_beds),
            "free_beds": max(0, len(beds) - len(occupied_beds)),
            "occupancy_percent": round(len(occupied_beds) / len(beds) * 100, 1) if beds else None,
            "residents": len(active), "on_notice": len([r for r in active if r.get("status") == "NOTICE_PERIOD"]),
            "collected_this_month": collected, "rent_due": pending_amt,
            "open_complaints": open_by_property.get(p["id"], 0), "signups_waiting": len(pending), "kyc_to_verify": 0, "access_paused": 0,
            "upi_to_confirm": len(waiting),
        })
    total = lambda k: sum((h[k] or 0) for h in homes)  # noqa: E731
    t_beds, t_occ = total("beds"), total("occupied_beds")
    return {
        "homes": homes,
        "totals": {
            "homes": len(homes), "rooms": total("rooms"), "empty_rooms": total("empty_rooms"), "beds": t_beds,
            "occupied_beds": t_occ, "free_beds": max(0, t_beds - t_occ),
            "occupancy_percent": round(t_occ / t_beds * 100, 1) if t_beds else None, "residents": total("residents"),
            "on_notice": total("on_notice"), "collected_this_month": total("collected_this_month"), "rent_due": total("rent_due"),
            "open_complaints": total("open_complaints"), "signups_waiting": total("signups_waiting"), "kyc_to_verify": 0,
            "access_paused": 0, "upi_to_confirm": total("upi_to_confirm"),
        },
        "capacity": None,
    }


# ---------------------------------------------------------------------------
# kitchen
# ---------------------------------------------------------------------------

def get_kitchen_settings(property_id: str) -> dict:
    snap = db().collection("kitchen_settings").document(property_id).get()
    return snap.to_dict() if snap.exists else {"enabled": False}


def set_kitchen_settings(property_id: str, enabled: bool) -> None:
    db().collection("kitchen_settings").document(property_id).set({"enabled": enabled})


def list_kitchen_staff(company_id: str) -> list[dict]:
    q = db().collection("kitchen_staff").where("company_id", "==", company_id)
    return [_with_id(d) for d in q.stream()]


def create_kitchen_staff(*, company_id: str, full_name: str, username: str, phone: str, password: str) -> dict:
    sid = new_id()
    doc = {"company_id": company_id, "name": full_name.strip(), "username": username.strip().lower(),
           "phone": phone.strip(), "password_hash": get_password_hash(password), "is_active": True}
    login = db().collection("login_index").document(doc["username"])

    def body(txn):
        if login.get(transaction=txn).exists:  # never take over the sign-in name of another account
            raise ConflictError("That username is already in use.")
        txn.set(login, {"kitchen_staff_id": sid})
        txn.set(db().collection("kitchen_staff").document(sid), doc)

    run_transaction(body)
    return {**doc, "id": sid}


def get_kitchen_staff(staff_id: str) -> Optional[dict]:
    snap = db().collection("kitchen_staff").document(staff_id).get()
    return _with_id(snap) if snap.exists else None


def update_kitchen_staff(staff_id: str, *, is_active: Optional[bool] = None, password: Optional[str] = None) -> dict:
    from google.cloud.firestore import DELETE_FIELD

    patch: dict = {"password": DELETE_FIELD}  # resets used to leave the plain password here; remove any that remain
    if is_active is not None:
        patch["is_active"] = is_active
    if password:
        patch["password_hash"] = get_password_hash(password)
    db().collection("kitchen_staff").document(staff_id).update(patch)
    return get_kitchen_staff(staff_id)


def meal_day_ref(property_id: str, day: str):
    return db().collection("meal_days").document(f"{property_id}_{day}")


def empty_meal_day() -> dict:
    return {"served": {"BREAKFAST": 0, "LUNCH": 0, "DINNER": 0}, "recent": []}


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
    lock = db().collection("resident_limits").document(resident_id)  # written each time, so overlapping sends are counted

    def body(txn):
        lock.get(transaction=txn)
        mine = db().collection("complaints").where("resident_id", "==", resident_id)
        waiting = sum(1 for st in OPEN_COMPLAINTS for _ in mine.where("status", "==", st).limit(MAX_OPEN_COMPLAINTS).stream(transaction=txn))
        if waiting >= MAX_OPEN_COMPLAINTS:
            raise TooManyRequestsError(f"You already have {waiting} open complaints. Your PG needs to resolve some before you can add more.")
        txn.set(lock, {"updated_at": now_iso()}, merge=True)
        txn.set(db().collection("complaints").document(cid), doc)

    run_transaction(body)
    return {**doc, "id": cid}


def list_complaints(company_id: str, limit: int = 100, after: Optional[str] = None) -> list[dict]:
    return newest(db().collection("complaints").where("company_id", "==", company_id), limit, after)


def list_complaints_for_resident(resident_id: str) -> list[dict]:
    q = db().collection("complaints").where("resident_id", "==", resident_id)
    out = [_with_id(d) for d in q.stream()]
    out.sort(key=lambda c: c.get("created_at") or "", reverse=True)
    return out


def get_complaint(complaint_id: str) -> Optional[dict]:
    snap = db().collection("complaints").document(complaint_id).get()
    return _with_id(snap) if snap.exists else None


def assign_complaint(complaint_id: str, *, staff_id: str, staff_name: str) -> dict:
    ref = db().collection("complaints").document(complaint_id)
    ref.update({"assigned_staff_id": staff_id, "assigned_staff_name": staff_name, "status": "ASSIGNED"})
    return _with_id(ref.get())


def resolve_complaint(complaint_id: str, *, resolution_notes: str, status: str = "RESOLVED") -> dict:
    ref = db().collection("complaints").document(complaint_id)
    ref.update({"status": status, "resolution_notes": resolution_notes, "resolved_at": now_iso()})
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

def create_announcement(*, company_id: str, title: str, content: str, property_id: Optional[str] = None) -> dict:
    aid = new_id()
    doc = {"company_id": company_id, "property_id": property_id, "title": title, "content": content,
           "is_active": True, "created_at": now_iso(), "updated_at": now_iso()}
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

def create_food_menu(*, property_id: str, day_of_week: str, meal_type: str, dishes: list[str],
                      start_time: Optional[str] = None, end_time: Optional[str] = None) -> dict:
    mid = new_id()
    doc = {"property_id": property_id, "day_of_week": day_of_week, "meal_type": meal_type,
           "dishes": dishes, "start_time": start_time, "end_time": end_time, "is_active": True,
           "has_image": False, "created_at": now_iso(), "updated_at": now_iso()}
    db().collection("food_menus").document(mid).set(doc)
    doc["id"] = mid
    return doc


def list_food_menu(property_id: str) -> list[dict]:
    q = db().collection("food_menus").where("property_id", "==", property_id)
    return [_with_id(d) for d in q.stream()]


def get_food_menu_item(menu_id: str) -> Optional[dict]:
    snap = db().collection("food_menus").document(menu_id).get()
    return _with_id(snap) if snap.exists else None


def update_food_menu_item(menu_id: str, patch: dict) -> dict:
    patch = {**patch, "updated_at": now_iso()}
    db().collection("food_menus").document(menu_id).update(patch)
    return get_food_menu_item(menu_id)


def delete_food_menu_item(menu_id: str) -> None:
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
