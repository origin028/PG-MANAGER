"""DATA_BACKEND=firestore: owner billing (rent dues + extra bills), in-app alerts, device tokens,
leads and the monthly finance report.

Rent is not stored as invoice documents. Like /resident/invoices, this month's rent for a resident
is worked out from their monthly_rent and the payments already made for that month, and is
identified as "{resident_id}:{YYYY-MM}". That keeps the owner's "Who owes" list and the resident's
"Pay rent" screen in exact agreement, with no monthly job to run. One-off bills the owner raises
("New bill": electricity, damage, ...) are real documents in the `charges` collection.
"""
import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, TooManyRequestsError
from app.core.logging import logger
from app.firestore_db.client import db
from app.firestore_db.fsutil import newest, newest_first_id, run_transaction, stream_all
from app.firestore_db.repo import (
    _with_id, get_resident, list_payments, list_payments_for_month, list_properties, list_rent_payments, new_id,
    now_iso, payment_doc, residents_for_report,
)

LIVE_STATUSES = ("ACTIVE", "NOTICE_PERIOD")


def this_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def payable_months() -> tuple[str, str]:
    """Rent a resident can pay in the app: the bill on screen is this month's, or last month's if it was
    opened just before midnight."""
    return this_month(), _shift(this_month(), -1)


def _status(amount: float, paid: float, due_date: str) -> str:
    if paid >= amount - 0.005:
        return "PAID"
    if due_date < date.today().isoformat():
        return "OVERDUE"
    return "PARTIALLY_PAID" if paid > 0 else "PENDING"


# ---------------------------------------------------------------------------
# rent (worked out) + charges (stored)
# ---------------------------------------------------------------------------

def _rent_paid(payments: list[dict], resident_id: str, month: str) -> float:
    return round(sum(float(p["amount"]) for p in payments
                     if p.get("resident_id") == resident_id and p.get("billing_month") == month
                     and p.get("status") == "SUCCESS" and not p.get("charge_id")), 2)


def rent_invoice(resident: dict, payments: list[dict], billing_month: Optional[str] = None) -> Optional[dict]:
    """This month's rent for one resident, or None if they don't pay rent yet (no bed / no rent)."""
    rent = float(resident.get("monthly_rent") or 0)
    if rent <= 0 or resident.get("status") not in LIVE_STATUSES:
        return None
    month = billing_month or this_month()
    paid = _rent_paid(payments, resident["id"], month)
    due_day = min(max(int(resident.get("rent_due_day") or 5), 1), 28)
    due_date = f"{month}-{due_day:02d}"
    return {
        "id": f"{resident['id']}:{month}",
        "invoice_number": f"INV-{month.replace('-', '')}-{resident['id'][:6].upper()}",
        "billing_month": month, "invoice_type": "RENT", "amount": rent, "paid_amount": round(paid, 2),
        "due_date": due_date, "status": _status(rent, paid, due_date),
        "property_id": resident.get("property_id"), "property_name": resident.get("property_name"),
        "resident_id": resident["id"], "resident_name": resident.get("full_name"),
        "resident_phone": resident.get("phone"), "room_number": resident.get("room_number"), "notes": None,
    }


def _charge_out(c: dict) -> dict:
    out = dict(c)
    out["status"] = _status(float(c["amount"]), float(c.get("paid_amount") or 0), c["due_date"])
    return out


def create_charge(*, company_id: str, resident: dict, invoice_type: str, amount: float, due_date: str,
                  billing_month: str, notes: Optional[str]) -> dict:
    cid = f"chg_{new_id()}"
    doc = {
        "company_id": company_id, "property_id": resident["property_id"], "property_name": resident.get("property_name"),
        "resident_id": resident["id"], "resident_name": resident.get("full_name"), "resident_phone": resident.get("phone"),
        "room_number": resident.get("room_number"), "invoice_number": f"BILL-{billing_month.replace('-', '')}-{cid[4:10].upper()}",
        "invoice_type": invoice_type, "amount": float(amount), "paid_amount": 0.0, "due_date": due_date,
        "billing_month": billing_month, "notes": notes, "created_at": now_iso(),
    }
    db().collection("charges").document(cid).set(doc)
    doc["id"] = cid
    return _charge_out(doc)


def get_charge(charge_id: str) -> Optional[dict]:
    snap = db().collection("charges").document(charge_id).get()
    return _charge_out(_with_id(snap)) if snap.exists else None


def list_charges(*, property_id: Optional[str] = None, resident_id: Optional[str] = None) -> list[dict]:
    q = db().collection("charges")
    q = q.where("property_id", "==", property_id) if property_id else q.where("resident_id", "==", resident_id)
    return [_charge_out(_with_id(s)) for s in stream_all(q)]


# ---------------------------------------------------------------------------
# money movements: each one is a single transaction that re-reads the payment and the bill
# ---------------------------------------------------------------------------

MAX_OPEN_PENDING = 10  # UPI payments one resident can have waiting for the owner at a time
MAX_ATTEMPTS_PER_DAY = 20  # UPI attempts per bill per day (open, cancel, try again...)


def _read_bill(txn, *, resident_id: str, month: str, charge_id: Optional[str]):
    """(amount already credited, bill total or None for rent, record(new_paid)). Every writer also writes
    the document read here, so two overlapping money movements on one bill can never both commit."""
    if charge_id:
        ref = db().collection("charges").document(charge_id)
        snap = ref.get(transaction=txn)
        if not snap.exists:
            raise NotFoundError("Bill not found.")
        c = snap.to_dict()
        return float(c.get("paid_amount") or 0), float(c["amount"]), lambda paid: txn.update(ref, {"paid_amount": paid})
    # Rent has no document of its own: its payments are the record, and this one is only the lock.
    ref = db().collection("rent_ledger").document(f"{resident_id}:{month}")
    ref.get(transaction=txn)
    q = db().collection("payments").where("resident_id", "==", resident_id).where("billing_month", "==", month)
    paid = _rent_paid([s.to_dict() for s in q.stream(transaction=txn)], resident_id, month)
    return paid, None, lambda new_paid: txn.set(ref, {"paid_amount": new_paid, "updated_at": now_iso()})


def settle_payment(payment_id: str, *, bank_reference: str, notes: Optional[str] = None) -> tuple[dict, bool]:
    """Owner confirms a waiting payment. Returns (payment, newly_settled); repeating it changes nothing."""
    ref = db().collection("payments").document(payment_id)
    bank_reference = bank_reference.strip()

    def body(txn):
        p = _with_id(ref.get(transaction=txn))
        if p.get("status") == "SUCCESS":
            return p, False
        if p.get("status") != "PENDING_VERIFICATION":
            raise BadRequestError("This payment was cancelled or rejected. Record the money from the resident's bill instead.")
        same_ref = (db().collection("payments").where("company_id", "==", p["company_id"])
                    .where("bank_reference", "==", bank_reference))
        if any(s.id != payment_id and s.to_dict().get("status") == "SUCCESS" for s in same_ref.stream(transaction=txn)):
            raise ConflictError(f"Bank reference '{bank_reference}' is already used on another payment.")
        amount = float(p["amount"])
        paid, total, record = _read_bill(txn, resident_id=p["resident_id"], month=p["billing_month"], charge_id=p.get("charge_id"))
        if total is None:  # the rent may have changed since the resident paid: the first payment always fits
            rent = float((get_resident(p["resident_id"]) or {}).get("monthly_rent") or 0)
            total = max(rent, amount)
        if paid + amount > total + 0.005:
            raise ConflictError(f"₹{paid:,.0f} is already recorded on this bill, so confirming ₹{amount:,.0f} more would overpay it. "
                                "Reject this payment if it is a duplicate.")
        patch = {"status": "SUCCESS", "bank_reference": bank_reference, "notes": notes, "paid_at": now_iso()}
        record(round(paid + amount, 2))
        txn.update(ref, patch)
        return {**p, **patch}, True

    return run_transaction(body)


def reject_payment(payment_id: str, notes: Optional[str]) -> dict:
    ref = db().collection("payments").document(payment_id)

    def body(txn):
        p = _with_id(ref.get(transaction=txn))
        if p.get("status") == "SUCCESS":
            raise BadRequestError("This payment is already confirmed.")
        patch = {"status": "FAILED", "reconcile_notes": notes or "Rejected by owner"}
        txn.update(ref, patch)
        return {**p, **patch}

    return run_transaction(body)


def collect_on_bill(bill: dict, resident: dict, *, amount: float, method: str, bank_reference: Optional[str]) -> tuple[dict, float]:
    """Owner records money received directly. Returns (payment, what is still due)."""
    charge_id = bill["id"] if bill["id"].startswith("chg_") else None
    ref = db().collection("payments").document(new_id())
    amount = round(amount, 2)

    def body(txn):
        paid, total, record = _read_bill(txn, resident_id=resident["id"], month=bill["billing_month"], charge_id=charge_id)
        remaining = round((float(bill["amount"]) if total is None else total) - paid, 2)
        if remaining <= 0:
            raise BadRequestError("This bill is already fully paid.")
        if amount > remaining + 0.005:
            raise BadRequestError(f"That's more than what's due (₹{remaining:,.0f}).")
        doc = payment_doc(
            company_id=resident["company_id"], property_id=bill["property_id"], resident_id=resident["id"],
            resident_name=resident.get("full_name"), room_number=resident.get("room_number"), amount=amount,
            method=method, status="SUCCESS", billing_month=bill["billing_month"], paid_at=now_iso(),
            bank_reference=bank_reference, **({"charge_id": charge_id} if charge_id else {}),
        )
        record(round(paid + amount, 2))
        txn.set(ref, doc)
        return {**doc, "id": ref.id}, round(remaining - amount, 2)

    return run_transaction(body)


def _lock_resident_pending(txn, resident_id: str) -> tuple:
    """(lock document, payments this resident has waiting). Writing the lock serialises their UPI attempts."""
    lock = db().collection("resident_limits").document(resident_id)
    lock.get(transaction=txn)
    q = db().collection("payments").where("resident_id", "==", resident_id).where("status", "==", "PENDING_VERIFICATION")
    return lock, [_with_id(s) for s in q.stream(transaction=txn)]


def _same_bill(p: dict, charge_id: Optional[str], month: str) -> bool:
    return p.get("charge_id") == charge_id if charge_id else not p.get("charge_id") and p.get("billing_month") == month


def open_upi_payment(resident: dict, bill: dict) -> dict:
    """The resident taps Pay: one waiting payment per bill, for what is still due. A repeat tap gets the same one."""
    charge_id = bill["id"] if bill["id"].startswith("chg_") else None
    month = bill["billing_month"]
    remaining = round(float(bill["amount"]) - float(bill.get("paid_amount") or 0), 2)
    if remaining <= 0:
        raise BadRequestError("This bill is already paid.")
    ref = db().collection("payments").document(new_id())
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()

    def body(txn):
        lock, waiting = _lock_resident_pending(txn, resident["id"])
        existing = next((p for p in waiting if _same_bill(p, charge_id, month)), None)
        if existing:
            if existing["amount"] != remaining and not existing.get("alerted"):
                patch = {"amount": remaining}  # part of the bill was paid in cash meanwhile
                txn.update(db().collection("payments").document(existing["id"]), patch)
                return {**existing, **patch}
            return existing
        if len(waiting) >= MAX_OPEN_PENDING:
            raise TooManyRequestsError("You have too many payments waiting for confirmation. Ask your PG to check them first.")
        tried = db().collection("payments").where("resident_id", "==", resident["id"]).where("billing_month", "==", month)
        if sum(1 for s in tried.stream(transaction=txn) if (s.to_dict().get("created_at") or "") > since) >= MAX_ATTEMPTS_PER_DAY:
            raise TooManyRequestsError("Too many payment attempts today. Try again tomorrow or pay your PG directly.")
        doc = payment_doc(
            company_id=resident["company_id"], property_id=resident["property_id"], resident_id=resident["id"],
            resident_name=resident.get("full_name"), room_number=resident.get("room_number"), amount=remaining,
            billing_month=month, txn_ref=f"TXN{ref.id.replace('-', '')[:12].upper()}",
            **({"charge_id": charge_id} if charge_id else {}),
        )
        txn.set(ref, doc)
        txn.set(lock, {"updated_at": now_iso()}, merge=True)
        return {**doc, "id": ref.id}

    return run_transaction(body)


def resident_payment_update(payment_id: str, resident_id: str, status: str, details: Optional[dict] = None) -> dict:
    """What the resident (or their UPI app) says happened. It can never touch a payment the owner has
    confirmed or rejected, nor bring back more waiting payments than open_upi_payment allows."""
    ref = db().collection("payments").document(payment_id)

    def body(txn):
        p = _with_id(ref.get(transaction=txn))
        if p.get("status") == "SUCCESS" or p.get("reconcile_notes"):
            return p
        patch = {**(details or {}), "status": status}
        if status == "PENDING_VERIFICATION" and p.get("status") != status:
            lock, waiting = _lock_resident_pending(txn, resident_id)
            if any(_same_bill(w, p.get("charge_id"), p["billing_month"]) for w in waiting):
                raise ConflictError("Another payment for this bill is already waiting for confirmation.")
            if len(waiting) >= MAX_OPEN_PENDING:
                raise TooManyRequestsError("You have too many payments waiting for confirmation. Ask your PG to check them first.")
            txn.set(lock, {"updated_at": now_iso()}, merge=True)
        txn.update(ref, patch)
        return {**p, **patch}

    return run_transaction(body)


def claim_payment_alert(payment_id: str) -> bool:
    """True for exactly one caller per payment: the one that should tell the owner about it."""
    ref = db().collection("payments").document(payment_id)

    def body(txn):
        if (ref.get(transaction=txn).to_dict() or {}).get("alerted"):
            return False
        txn.update(ref, {"alerted": True})
        return True

    return run_transaction(body)


def property_invoices(property_id: str) -> list[dict]:
    """Owner's billing list for one PG: everyone's rent this month plus any bills raised."""
    payments = list_payments_for_month(property_id, this_month())
    out = [inv for r in residents_for_report(property_id, LIVE_STATUSES) if (inv := rent_invoice(r, payments))]
    out += list_charges(property_id=property_id)
    return sorted(out, key=lambda i: (i["due_date"], i["invoice_number"]), reverse=True)


def resident_open_bills(resident: dict, payments: list[dict]) -> list[dict]:
    """What a resident can pay right now: this month's rent and any unpaid bills."""
    out = [inv] if (inv := rent_invoice(resident, payments)) else []
    out += [c for c in list_charges(resident_id=resident["id"]) if c["status"] != "PAID"]
    return out


def resolve_bill(bill_id: str) -> Optional[dict]:
    """Either kind of bill id -> the bill as it stands now, or None."""
    if bill_id.startswith("chg_"):
        return get_charge(bill_id)
    resident_id, _, month = bill_id.partition(":")
    resident = get_resident(resident_id) if resident_id and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month) else None
    if not resident:
        return None
    return rent_invoice(resident, list_rent_payments(resident_id, month), month)


# ---------------------------------------------------------------------------
# in-app alerts (owner inbox) + device tokens
# ---------------------------------------------------------------------------

def notify_owners(company_id: str, *, title: str, body: str, kind: str, link: Optional[str] = None,
                  dedupe_key: Optional[str] = None) -> None:
    """Never raises: an alert failing must not fail the action that triggered it.

    Alerts sharing a dedupe_key are kept as one unread alert, moved back to the top with a count, so
    one person repeating an action cannot bury the owner's other alerts."""
    try:
        col = db().collection("notifications")
        batch, earlier = db().batch(), 0
        if dedupe_key:
            same = col.where("company_id", "==", company_id).where("dedupe_key", "==", dedupe_key).where("is_read", "==", False)
            for old in same.limit(20).stream():
                earlier += int((old.to_dict() or {}).get("count") or 1)
                batch.delete(old.reference)
        if earlier:
            body = f"{body} (+{earlier} more since you last looked)"
        batch.set(col.document(newest_first_id()), {
            "company_id": company_id, "audience": "OWNER", "user_id": None, "title": title[:200], "body": body[:1000],
            "kind": kind, "link": link, "is_read": False, "created_at": now_iso(), "dedupe_key": dedupe_key,
            "count": earlier + 1,
        })
        batch.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[notifications] owner alert '{kind}' was not saved: {type(exc).__name__}")


def _inbox_query(company_id: str, user_id: str, is_owner: bool):
    q = db().collection("notifications")
    return q.where("company_id", "==", company_id).where("audience", "==", "OWNER") if is_owner else q.where("user_id", "==", user_id)


def list_notifications(company_id: str, user_id: str, is_owner: bool, limit: int = 50, unread_only: bool = False,
                       after: Optional[str] = None) -> list[dict]:
    q = _inbox_query(company_id, user_id, is_owner)
    return newest(q.where("is_read", "==", False) if unread_only else q, limit, after)


def unread_count(company_id: str, user_id: str, is_owner: bool) -> int:
    """A count aggregation: billed as one read per 1,000 matches, not one per alert, so the
    badge the app polls costs almost nothing against Spark's free daily read quota."""
    q = _inbox_query(company_id, user_id, is_owner).where("is_read", "==", False)
    try:
        return int(q.count().get()[0][0].value)
    except Exception:  # noqa: BLE001 -- older emulators without aggregation support
        return sum(1 for _ in q.stream())


def mark_read(notification_id: str, company_id: str, user_id: str, is_owner: bool) -> bool:
    ref = db().collection("notifications").document(notification_id)
    n = ref.get().to_dict() or {}
    mine = n.get("company_id") == company_id and n.get("audience") == "OWNER" if is_owner else n.get("user_id") == user_id
    if not mine:
        return False
    ref.update({"is_read": True})
    return True


def mark_all_read(company_id: str, user_id: str, is_owner: bool) -> int:
    n = 0
    unread = list(stream_all(_inbox_query(company_id, user_id, is_owner).where("is_read", "==", False)))
    for i in range(0, len(unread), 400):
        batch = db().batch()
        for s in unread[i:i + 400]:
            batch.update(s.reference, {"is_read": True})
            n += 1
        batch.commit()
    return n


def submit_kyc(resident_id: str, details: dict, photos: dict[str, tuple[str, bytes]]) -> None:
    """Stores a resident's details and ID photos together, unless the owner has verified them meanwhile."""
    import base64

    ref = db().collection("residents").document(resident_id)
    docs = {
        db().collection("kyc_documents").document(f"{resident_id}_{doc_type}"): {
            "resident_id": resident_id, "doc_type": doc_type, "content_type": content_type,
            "data_b64": base64.b64encode(data).decode("ascii"), "uploaded_at": now_iso(),
        } for doc_type, (content_type, data) in photos.items()
    }

    def body(txn):
        if (ref.get(transaction=txn).to_dict() or {}).get("kyc_status") == "VERIFIED":
            raise ConflictError("Your KYC is already verified.")
        txn.update(ref, {**details, "kyc_submitted": True, "kyc_status": "SUBMITTED", "updated_at": now_iso()})
        for doc_ref, doc in docs.items():
            txn.set(doc_ref, doc)

    run_transaction(body)


def request_exit(resident_id: str) -> tuple[dict, bool]:
    """Puts a current resident on notice. Returns (resident, whether this changed anything)."""
    ref = db().collection("residents").document(resident_id)

    def body(txn):
        r = ref.get(transaction=txn).to_dict() or {}
        if r.get("status") == "NOTICE_PERIOD":
            return r, False
        if r.get("status") != "ACTIVE":  # e.g. checked out a moment ago
            raise ConflictError("You can only request an exit while your stay is active.")
        txn.update(ref, {"status": "NOTICE_PERIOD", "updated_at": now_iso()})
        return r, True

    return run_transaction(body)


def save_device_token(user_id: str, token: str, platform: str, device_name: Optional[str]) -> dict:
    # Document id is derived from the token so re-registering the same device is an overwrite.
    import hashlib

    doc_id = hashlib.sha256(f"{user_id}:{token}".encode()).hexdigest()[:40]
    doc = {"user_id": user_id, "device_token": token, "platform": platform, "device_name": device_name,
           "is_active": True, "last_seen_at": now_iso()}
    db().collection("device_tokens").document(doc_id).set(doc)
    return {"id": doc_id, **doc}


# ---------------------------------------------------------------------------
# leads
# ---------------------------------------------------------------------------

def create_lead(*, company_id: str, property_id: str, property_name: Optional[str], name: str, phone: str,
                source: str, email: Optional[str] = None, requirement: Optional[str] = None,
                notes: Optional[str] = None) -> dict:
    lid = newest_first_id()
    doc = {
        "company_id": company_id, "property_id": property_id, "property_name": property_name, "name": name,
        "phone": phone, "email": email, "source": source, "requirement": requirement, "notes": notes,
        "status": "NEW", "visit_date": None, "follow_up_date": None, "created_at": now_iso(), "updated_at": now_iso(),
    }
    db().collection("leads").document(lid).set(doc)
    doc["id"] = lid
    return doc


def list_leads(company_id: str, property_id: Optional[str] = None, limit: int = 200, after: Optional[str] = None) -> list[dict]:
    q = db().collection("leads").where("company_id", "==", company_id)
    return newest(q.where("property_id", "==", property_id) if property_id else q, limit, after)


MAX_ENQUIRIES_PER_DAY = 100  # per home, from the public website


def claim_enquiry(property_id: str, phone: str) -> bool:
    """False if this phone already asked about this home today. Anyone can call the enquiry form, so a home
    also takes a limited number per day: the per-address rate limit alone is no bound on stored documents."""
    import hashlib

    ref = db().collection("enquiry_days").document(f"{property_id}_{datetime.now(timezone.utc).date().isoformat()}")
    who = hashlib.sha256(f"{property_id}:{phone}".encode()).hexdigest()[:24]

    def body(txn):
        seen = (ref.get(transaction=txn).to_dict() or {}).get("phones") or []
        if who in seen:
            return False
        if len(seen) >= MAX_ENQUIRIES_PER_DAY:
            raise TooManyRequestsError("We are getting a lot of requests today. Please call the home directly.")
        txn.set(ref, {"property_id": property_id, "phones": [*seen, who]})
        return True

    return run_transaction(body)


def get_lead(lead_id: str) -> Optional[dict]:
    snap = db().collection("leads").document(lead_id).get()
    return _with_id(snap) if snap.exists else None


def update_lead(lead_id: str, patch: dict) -> dict:
    db().collection("leads").document(lead_id).update({**patch, "updated_at": now_iso()})
    return get_lead(lead_id) or {}


def delete_lead(lead_id: str) -> None:
    db().collection("leads").document(lead_id).delete()


# ---------------------------------------------------------------------------
# finance (month vs previous month, plus a trend) -- same shape as finance_service.finance_report
# ---------------------------------------------------------------------------

COMPARED = ("collected", "spent", "profit", "margin_percent", "billed", "collection_rate_percent", "unpaid_now",
            "residents", "joined", "left", "net_growth", "occupancy_percent", "revenue_per_resident", "deposits_received")
TREND_FIELDS = ("month", "collected", "spent", "profit", "margin_percent", "residents", "joined", "left",
                "occupancy_percent", "collection_rate_percent", "unpaid_now", "spent_by_category")


def _shift(month: str, by: int) -> str:
    y, m = map(int, month.split("-"))
    m += by
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def finance_report(company_id: str, property_id: Optional[str], month: str, months: int) -> dict:
    props = [p for p in list_properties(company_id) if not property_id or p["id"] == property_id]
    payments, residents, beds = [], [], 0
    for p in props:
        payments += list_payments(p["id"])
        residents += residents_for_report(p["id"])
        beds += sum(1 for _ in db().collection("beds").where("property_id", "==", p["id"]).stream())
    charges = [c for p in props for c in list_charges(property_id=p["id"])]
    current = this_month()

    def summary(m: str) -> dict:
        paid = [x for x in payments if x.get("status") == "SUCCESS" and (x.get("paid_at") or x.get("created_at") or "")[:7] == m]
        collected = round(sum(float(x["amount"]) for x in paid), 2)
        by_mode: dict[str, float] = {}
        for x in paid:
            mode = x.get("method") or "OTHER"
            by_mode[mode] = round(by_mode.get(mode, 0) + float(x["amount"]), 2)
        end = f"{_shift(m, 1)}-01"
        lived = [r for r in residents if r.get("status") in LIVE_STATUSES + ("CHECKED_OUT", "MOVED_OUT")
                 and (r.get("check_in_date") or r.get("created_at") or "")[:10] < end
                 and not ((r.get("actual_check_out_date") or "") and r["actual_check_out_date"][:10] < f"{m}-01")]
        joined = sum(1 for r in residents if (r.get("check_in_date") or r.get("created_at") or "")[:7] == m
                     and r.get("status") not in ("PENDING_APPROVAL", "REJECTED"))
        left = sum(1 for r in residents if (r.get("actual_check_out_date") or "")[:7] == m)
        billed = sum(float(r.get("monthly_rent") or 0) for r in lived) + sum(float(c["amount"]) for c in charges if c["billing_month"] == m)
        billed_paid = sum(float(x["amount"]) for x in payments if x.get("status") == "SUCCESS" and x.get("billing_month") == m)
        unpaid = max(0.0, billed - billed_paid) if m <= current else 0.0
        n = len(lived)
        return {
            "month": m, "is_current": m == current, "collected": collected, "collected_by_mode": by_mode,
            "payment_count": len(paid), "spent": 0.0, "spent_by_category": {}, "profit": collected,
            "margin_percent": 100.0 if collected else None, "billed": round(billed, 2), "billed_paid": round(billed_paid, 2),
            "collection_rate_percent": round(min(billed_paid, billed) / billed * 100, 1) if billed else None,
            "unpaid_now": round(unpaid, 2), "residents": n, "joined": joined, "left": left, "net_growth": joined - left,
            "beds": beds, "occupancy_percent": round(min(n, beds) / beds * 100, 1) if beds else None,
            "revenue_per_resident": round(collected / n, 2) if n else None,
            "deposits_received": 0.0, "deposits_refunded": 0.0,
        }

    cur, prev = summary(month), summary(_shift(month, -1))
    change = {}
    for k in COMPARED:
        a, b = cur.get(k), prev.get(k)
        if a is None or b is None:
            change[k] = {"change": None, "percent": None}
        else:
            d = round(a - b, 2)
            change[k] = {"change": d, "percent": round(d / abs(b) * 100, 1) if b else None}
    trend = []
    for i in range(months - 1, -1, -1):
        m = _shift(month, -i)
        s = cur if m == month else prev if m == _shift(month, -1) else summary(m)
        trend.append({k: s[k] for k in TREND_FIELDS})
    return {"current": cur, "previous": prev, "change": change, "trend": trend}
