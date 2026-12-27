"""DATA_BACKEND=firestore: owner billing (rent dues + extra bills), in-app alerts, device tokens,
leads and the monthly finance report.

Rent is not stored as invoice documents. Like /resident/invoices, this month's rent for a resident
is worked out from their monthly_rent and the payments already made for that month, and is
identified as "{resident_id}:{YYYY-MM}". That keeps the owner's "Who owes" list and the resident's
"Pay rent" screen in exact agreement, with no monthly job to run. Every month that has ended with rent
still unpaid, from max(check-in month, RENT_BILLING_START_MONTH), becomes one stored bill with a fixed id
(charges/chg_rent_{resident}_{month}, see carry_resident_rent), so it stays owed until paid. One-off bills the owner raises
("New bill": electricity, damage, ...) are real documents in the `charges` collection.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, TooManyRequestsError
from app.core.logging import logger
from app.firestore_db import summaries
from app.firestore_db.client import db
from app.firestore_db.fsutil import (
    count, is_repeat, newest, newest_first_id, run_transaction, stream_all, this_month, to_local, today_iso,
)
from app.firestore_db.repo import (
    _doc_key, _kyc_doc, _with_id, get_resident, id_proof_type, list_beds_by_property, list_payments, list_payments_for_month,
    list_payments_for_months, list_payments_for_resident, list_properties, list_rent_payments, new_id,  # noqa: F401
    now_iso, payment_doc, residents_for_report,
)

LIVE_STATUSES = ("ACTIVE", "NOTICE_PERIOD")
MOVE_OUT_BALANCE = "MOVE_OUT_BALANCE"
# What the owner can bill and record by hand: the choices the app offers (owner/money.tsx). The type and
# the method become summary field names (mode_<METHOD>), so nothing else may come in. MOVE_OUT_BALANCE is
# only ever made by the move-out itself.
BILL_TYPES = ("RENT", "MAINTENANCE", "ELECTRICITY", "PENALTY")
COLLECT_MODES = ("CASH", "UPI", "BANK_TRANSFER")


def one_of(allowed: tuple):
    """A pydantic field validator: trimmed, upper case, and one of `allowed` (422 otherwise)."""
    def check(v):
        if v is None:
            return v
        v = str(v).strip().upper()
        if v not in allowed:
            raise ValueError(f"must be one of {', '.join(allowed)}")
        return v
    return check


def billing_start_month() -> str:
    """RENT_BILLING_START_MONTH: months before it were settled outside the app and are never demanded.
    "" (development only; production will not start without it): every month since check-in."""
    return (settings.RENT_BILLING_START_MONTH or "").strip()


def first_rent_month(resident: dict, start: Optional[str] = None) -> Optional[str]:
    """The first month this resident's unpaid rent is kept as owed: their check-in month (when they were
    added, if no check-in date is on file), or the billing start month if that is later."""
    joined = to_local(resident.get("check_in_date") or resident.get("created_at"))[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", joined or ""):
        return None
    return max(joined, billing_start_month() if start is None else start)


def payable_months() -> tuple[str, str]:
    """Rent a resident can pay in the app: the bill on screen is this month's, or last month's if it was
    opened just before midnight."""
    return this_month(), _shift(this_month(), -1)


def _status(amount: float, paid: float, due_date: str) -> str:
    if paid >= amount - 0.005:
        return "PAID"
    if due_date < today_iso():
        return "OVERDUE"
    return "PARTIALLY_PAID" if paid > 0 else "PENDING"


# ---------------------------------------------------------------------------
# rent (worked out) + charges (stored)
# ---------------------------------------------------------------------------

def _rent_paid(payments: list[dict], resident_id: str, month: str) -> float:
    return round(sum(float(p["amount"]) for p in payments
                     if p.get("resident_id") == resident_id and p.get("billing_month") == month
                     and p.get("status") == "SUCCESS" and not p.get("charge_id")), 2)


def rent_for(resident: dict, month: str) -> float:
    """The rent a resident owes for `month`. A rent change applies from the next month, so the month it was
    changed in keeps the rent it had (stored as rent_pinned); every other month uses their monthly rent."""
    pin = resident.get("rent_pinned") or {}
    if pin.get("month") == month:
        return float(pin.get("amount") or 0)
    return float(resident.get("monthly_rent") or 0)


def rent_invoice(resident: dict, payments: list[dict], billing_month: Optional[str] = None,
                 paid: Optional[float] = None) -> Optional[dict]:
    """A month's rent for one resident (this month's by default), or None if they don't pay rent yet
    (no rent set, or they move in later). Nobody is late before the day they moved in. `paid`: the rent
    already paid that month, when the caller knows it (then `payments` is not looked at)."""
    month = billing_month or this_month()
    rent = rent_for(resident, month)
    if rent <= 0 or resident.get("status") not in LIVE_STATUSES:
        return None
    joined = to_local(resident.get("check_in_date"))[:10]
    if joined[:7] > month:
        return None
    paid = _rent_paid(payments, resident["id"], month) if paid is None else round(paid, 2)
    due_day = min(max(int(resident.get("rent_due_day") or 5), 1), 28)
    due_date = max(f"{month}-{due_day:02d}", joined)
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
    out["status"] = "PAID" if c.get("closed_at_checkout") else _status(float(c["amount"]), float(c.get("paid_amount") or 0), c["due_date"])
    return out


def amount_due(bills: list[dict]) -> float:
    """What is still unpaid on these bills. Every "due" figure in the app is this sum over the same bills."""
    return round(sum(float(b["amount"]) - float(b.get("paid_amount") or 0) for b in bills if b["status"] != "PAID"), 2)


def _charge_doc(resident: dict, *, invoice_number: str, invoice_type: str, amount: float, due_date: str,
                billing_month: str, notes: Optional[str] = None, **extra) -> dict:
    return {
        "company_id": resident["company_id"], "property_id": resident["property_id"], "property_name": resident.get("property_name"),
        "resident_id": resident["id"], "resident_name": resident.get("full_name"), "resident_phone": resident.get("phone"),
        "room_number": resident.get("room_number"), "invoice_number": invoice_number,
        "invoice_type": invoice_type, "amount": round(float(amount), 2), "paid_amount": 0.0, "due_date": due_date,
        "billing_month": billing_month, "notes": notes, "created_at": now_iso(), **extra,
    }


def create_charge(*, company_id: str, resident: dict, invoice_type: str, amount: float, due_date: str,
                  billing_month: str, notes: Optional[str], repeat_key: Optional[str] = None, once: bool = False) -> dict:
    """`once`: the same request sent twice makes one bill, and a month gets only one rent bill."""
    ref = db().collection("charges").document(f"chg_{new_id()}")
    doc = _charge_doc({**resident, "company_id": company_id}, invoice_number=f"BILL-{billing_month.replace('-', '')}-{ref.id[4:10].upper()}",
                      invoice_type=invoice_type, amount=amount, due_date=due_date, billing_month=billing_month, notes=notes,
                      repeat_key=repeat_key)

    def body(txn):
        lock = db().collection("resident_limits").document(resident["id"])
        lock.get(transaction=txn)
        theirs = [_with_id(s) for s in db().collection("charges").where("resident_id", "==", resident["id"]).stream(transaction=txn)]
        same = {k: doc[k] for k in ("invoice_type", "amount", "due_date", "billing_month", "notes")}
        if repeated := next((c for c in theirs if is_repeat(c, repeat_key, **same)), None):
            return repeated
        if invoice_type == "RENT" and any(c["invoice_type"] == "RENT" and c["billing_month"] == billing_month for c in theirs):
            raise BadRequestError("There is already a rent bill for that month.")
        txn.set(ref, doc)
        txn.set(lock, {"updated_at": now_iso()}, merge=True)
        summaries.write(txn, summaries.new_bill_ops({**doc, "id": ref.id}))
        return {**doc, "id": ref.id}

    if once:
        return _charge_out(run_transaction(body))
    batch = db().batch()
    batch.set(ref, doc)
    summaries.write(batch, summaries.new_bill_ops({**doc, "id": ref.id}))
    batch.commit()
    return _charge_out({**doc, "id": ref.id})


def unpaid_rent_months(resident: dict, payments: list[dict], charges: list[dict], *, through: Optional[str] = None,
                       start: Optional[str] = None) -> list[dict]:
    """The rent bills that would be stored for one resident: each month from first_rent_month() to `through`
    (default: last month) that has no rent bill yet and was not paid in full, at the resident's rent.
    Pure (no reads or writes), so the data migration can print what it would create."""
    first = first_rent_month(resident, start)
    through = through or _shift(this_month(), -1)
    if not first or first > through:
        return []
    billed = {c["billing_month"] for c in charges if c.get("invoice_type") == "RENT" and c.get("resident_id") == resident["id"]}
    out, month = [], first
    while month <= through:
        if month not in billed and (bill := rent_invoice(resident, payments, month)) and bill["status"] != "PAID":
            out.append(bill)
        month = _shift(month, 1)
    return out


def _carried_enough(resident: dict, last: str) -> bool:
    done = resident.get("rent_carried") or {}
    first = first_rent_month(resident)
    return first is None or first > last or (done.get("through", "") >= last and done.get("from", "9999") <= first)


def carry_resident_rent(resident: dict) -> None:
    """Stores the rent left unpaid in each month that has ended (unpaid_rent_months), once per resident and
    month change. The resident remembers how far this has run, so afterwards it costs no reads at all."""
    last = _shift(this_month(), -1)
    if resident.get("status") not in LIVE_STATUSES or _carried_enough(resident, last):
        return False
    first, done = first_rent_month(resident), resident.get("rent_carried") or {}
    # Months already carried need no second look: only the payments of the months still to check are read.
    since = _shift(done["through"], 1) if first and done.get("through") and done.get("from", "9999") <= first else first
    payments = list_payments_for_months(resident["id"], _months(since, last)) if since else []
    charges = list_charges(resident_id=resident["id"])
    for bill in unpaid_rent_months(resident, payments, charges, through=last, start=max(since or "", billing_start_month())):
        _store_rent_bill(resident, bill)
    ref = db().collection("residents").document(resident["id"])
    marker = {"rent_carried": {"from": first, "through": last}}

    def body(txn):  # never brings back a resident record that was removed meanwhile
        snap = ref.get(transaction=txn)
        if snap.exists:
            txn.update(ref, marker)
            summaries.write(txn, summaries.resident_ops(_with_id(snap), {**_with_id(snap), **marker}))

    run_transaction(body)
    return True


def _months(first: str, last: str) -> list[str]:
    out = []
    while first <= last:
        out.append(first)
        first = _shift(first, 1)
    return out


def carry_unpaid_rent(property_id: str, residents: Optional[list[dict]] = None) -> bool:
    """carry_resident_rent for everyone living in a home. `residents`: the home's current residents, if the
    caller has already read them. Runs on the first look at a home's money after the month changes.
    True if any resident needed it (so summaries read before are out of date)."""
    changed = False
    for r in residents_for_report(property_id, LIVE_STATUSES) if residents is None else residents:
        changed = carry_resident_rent(r) or changed
    return changed


def _store_rent_bill(resident: dict, bill: dict) -> None:
    """From here on the stored bill is the record for that month: _read_bill sends late payments to it."""
    month = bill["billing_month"]
    ref = db().collection("charges").document(f"chg_rent_{resident['id']}_{month}")
    who = db().collection("residents").document(resident["id"])
    ledger = db().collection("rent_ledger").document(f"{resident['id']}:{month}")
    doc = _charge_doc(resident, invoice_number=bill["invoice_number"], invoice_type="RENT", amount=bill["amount"],
                      due_date=bill["due_date"], billing_month=month, carried=True)

    def body(txn):
        ledger.get(transaction=txn)
        if ref.get(transaction=txn).exists or (who.get(transaction=txn).to_dict() or {}).get("status") not in LIVE_STATUSES:
            return
        q = db().collection("payments").where("resident_id", "==", resident["id"]).where("billing_month", "==", month)
        payments = [_with_id(s) for s in q.stream(transaction=txn)]
        paid = _rent_paid(payments, resident["id"], month)
        if paid >= doc["amount"] - 0.005:
            return
        txn.set(ref, {**doc, "paid_amount": paid})
        txn.set(ledger, {"charge_id": ref.id, "updated_at": now_iso()}, merge=True)
        summaries.write(txn, summaries.new_bill_ops({**doc, "paid_amount": paid, "id": ref.id}))
        for p in payments:  # a UPI payment still waiting now belongs to the stored bill
            if p["status"] != "SUCCESS" and not p.get("charge_id"):
                txn.update(db().collection("payments").document(p["id"]), {"charge_id": ref.id})

    run_transaction(body)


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
    """(amount already credited, bill or None for rent, record(new_paid)). Every writer also writes the
    document read here, so two overlapping money movements on one bill can never both commit."""
    if not charge_id:
        # Rent has no document of its own: its payments are the record, and this one is only the lock.
        ledger = db().collection("rent_ledger").document(f"{resident_id}:{month}")
        charge_id = (ledger.get(transaction=txn).to_dict() or {}).get("charge_id")  # set once the month has ended unpaid
    if charge_id:
        ref = db().collection("charges").document(charge_id)
        snap = ref.get(transaction=txn)
        if not snap.exists:
            raise NotFoundError("Bill not found.")
        c = _with_id(snap)
        return float(c.get("paid_amount") or 0), c, lambda paid: txn.update(ref, {"paid_amount": paid})
    q = db().collection("payments").where("resident_id", "==", resident_id).where("billing_month", "==", month)
    paid = _rent_paid([s.to_dict() for s in q.stream(transaction=txn)], resident_id, month)
    return paid, None, lambda new_paid: txn.set(ledger, {"paid_amount": new_paid, "updated_at": now_iso()})


def normalize_bank_reference(raw: Optional[str]) -> Optional[str]:
    """A UTR as typed -> one spelling: no spaces around or inside, upper case. None when empty."""
    out = "".join((raw or "").split()).upper()
    return out or None


def check_bank_reference(raw: Optional[str]) -> str:
    """A bank or UPI reference the owner typed, refused when it can't be a real one. A UPI reference (UTR)
    is the 12-digit number in the bank app; other bank references mix letters and digits."""
    ref = normalize_bank_reference(raw)
    if not ref:
        raise BadRequestError("Enter the bank reference (UTR) to confirm.")
    if ref.isdigit():
        if len(ref) != 12:
            raise BadRequestError(f"A UPI reference (UTR) is the 12-digit number in your bank app. This one has {len(ref)} digits.")
    elif len(ref) < 6 or sum(c.isdigit() for c in ref) < 4:
        raise BadRequestError("That doesn't look like a bank reference. Copy the UTR from your bank app.")
    return ref


def _claim_bank_reference(txn, company_id: str, utr: str, payment_id: str, typed: Optional[str] = None) -> tuple:
    """Reads (no writes) the one document that says which payment a UTR settled, so two payments can never
    both use it, even at the same moment. Payments confirmed before these documents existed are found by
    their stored reference. Returns the write that claims it for `payment_id`."""
    claim = db().collection("bank_references").document(_doc_key(f"{company_id}:{utr}"))
    held = claim.get(transaction=txn).to_dict()
    used = held and held.get("payment_id") != payment_id
    if not used:
        spellings = list({utr, (typed or "").strip()} - {""})
        q = db().collection("payments").where("company_id", "==", company_id).where("bank_reference", "in", spellings)
        used = any(s.id != payment_id and s.to_dict().get("status") == "SUCCESS" for s in q.stream(transaction=txn))
    if used:
        raise ConflictError(f"Bank reference '{utr}' is already used on another payment.")
    return ("set", claim, {"company_id": company_id, "payment_id": payment_id, "bank_reference": utr, "created_at": now_iso()})


def settle_payment(payment_id: str, *, bank_reference: str, notes: Optional[str] = None) -> tuple[dict, bool]:
    """Owner confirms a waiting payment. Returns (payment, newly_settled); repeating it changes nothing."""
    ref = db().collection("payments").document(payment_id)
    typed, bank_reference = bank_reference, normalize_bank_reference(bank_reference)
    if not bank_reference:
        raise BadRequestError("Enter the bank reference (UTR) to confirm.")

    def body(txn):
        p = _with_id(ref.get(transaction=txn))
        if (p.get("method") or "UPI").upper() == "CASH":
            raise BadRequestError("Cash payments must be confirmed through the cash confirmation workflow.")
        if p.get("status") == "SUCCESS":
            return p, False
        if p.get("status") != "PENDING_VERIFICATION":
            raise BadRequestError("This payment was cancelled or rejected. Record the money from the resident's bill instead.")
        _, claim, claim_doc = _claim_bank_reference(txn, p["company_id"], bank_reference, payment_id, typed)
        amount = float(p["amount"])
        paid, charge, record = _read_bill(txn, resident_id=p["resident_id"], month=p["billing_month"], charge_id=p.get("charge_id"))
        if charge:
            total = float(charge["amount"])
        else:  # the rent may have changed since the resident paid: the first payment always fits
            rent = rent_for(get_resident(p["resident_id"]) or {}, p["billing_month"])
            total = max(rent, amount)
        if paid + amount > total + 0.005:
            raise ConflictError(f"₹{paid:,.0f} is already recorded on this bill, so confirming ₹{amount:,.0f} more would overpay it. "
                                "Reject this payment if it is a duplicate.")
        patch = {"status": "SUCCESS", "bank_reference": bank_reference, "notes": notes, "paid_at": now_iso(),
                 **({"charge_id": charge["id"]} if charge else {})}
        record(round(paid + amount, 2))
        txn.set(claim, claim_doc)
        txn.update(ref, patch)
        _count_payment(txn, {**p, **patch}, charge, round(paid + amount, 2))
        return {**p, **patch}, True

    return run_transaction(body)


def undo_payment(payment_id: str, *, reason: str, actor: dict) -> dict:
    """Owner takes back a confirmed payment recorded by mistake: the bill is owed again, the UTR is free to
    use again and the totals drop. The payment stays, marked REVERSED with who did it and why."""
    ref = db().collection("payments").document(payment_id)

    def body(txn):
        p = _with_id(ref.get(transaction=txn))
        if p.get("status") != "SUCCESS":
            raise BadRequestError("Only a confirmed payment can be undone.")
        who = db().collection("residents").document(p["resident_id"]).get(transaction=txn).to_dict() or {}
        if who.get("status") not in LIVE_STATUSES:
            raise BadRequestError("This resident has moved out, so this payment is part of their move-out settlement. "
                                  "Undo the move-out first.")
        paid, charge, record = _read_bill(txn, resident_id=p["resident_id"], month=p["billing_month"], charge_id=p.get("charge_id"))
        if charge and charge.get("closed_at_checkout"):
            raise BadRequestError("This bill was settled at move-out and can't be changed.")
        utr = normalize_bank_reference(p.get("bank_reference")) if (p.get("method") or "").upper() != "CASH" else None
        claim = db().collection("bank_references").document(_doc_key(f"{p['company_id']}:{utr}")) if utr else None
        held = claim.get(transaction=txn).to_dict() if claim else None
        left = round(max(0.0, paid - float(p["amount"])), 2)
        patch = {"status": "REVERSED", "reversed_at": now_iso(), "reversed_reason": reason,
                 "reversed_by": actor.get("id"), "reversed_by_name": actor.get("name")}
        record(left)
        if held and held.get("payment_id") == payment_id:
            txn.delete(claim)
        txn.update(ref, patch)
        ops = summaries.payment_ops(p, charge_type=(charge or {}).get("invoice_type"), sign=-1)
        if charge:
            ops += summaries.bill_ops({**charge, "paid_amount": left})
        summaries.write(txn, ops)
        txn.delete(db().collection(summaries.LOG).document(summaries.log_id(p)))
        return {**p, **patch}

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


def collect_on_bill(bill: dict, resident: dict, *, amount: float, method: str, bank_reference: Optional[str],
                    notes: Optional[str] = None, key: Optional[str] = None) -> tuple[dict, float]:
    """Owner records money received directly. Returns (payment, what is still due). The same request sent
    twice (double tap, or a retry after a lost reply) records one payment and returns it both times."""
    ref = db().collection("payments").document(new_id())
    who = db().collection("residents").document(resident["id"])
    amount = round(amount, 2)
    if amount <= 0:
        raise BadRequestError("Enter the amount received.")
    typed, bank_reference = bank_reference, normalize_bank_reference(bank_reference)

    def body(txn):
        paid, charge, record = _read_bill(txn, resident_id=resident["id"], month=bill["billing_month"],
                                          charge_id=bill["id"] if bill["id"].startswith("chg_") else None)
        charge_id = charge["id"] if charge else None
        if not charge and (who.get(transaction=txn).to_dict() or {}).get("status") not in LIVE_STATUSES:
            raise BadRequestError("This resident has moved out.")
        remaining = round(float((charge or bill)["amount"]) - paid, 2)
        q = db().collection("payments").where("resident_id", "==", resident["id"]).where("billing_month", "==", bill["billing_month"])
        recorded = [p for p in map(_with_id, q.stream(transaction=txn))
                    if p["status"] == "SUCCESS" and _same_bill(p, charge_id, bill["billing_month"])]
        for p in recorded:
            if is_repeat(p, key, amount=amount, method=method, bank_reference=bank_reference):
                return p, max(0.0, remaining)
        if charge and charge.get("closed_at_checkout"):
            raise BadRequestError("This bill was settled when the resident moved out.")
        if remaining <= 0:
            raise BadRequestError("This bill is already fully paid.")
        if amount > remaining + 0.005:
            raise BadRequestError(f"That's more than what's due ({_inr(remaining)}).")
        if bank_reference and any(normalize_bank_reference(p.get("bank_reference")) == bank_reference for p in recorded):
            raise ConflictError(f"Reference '{bank_reference}' is already recorded on this bill.")
        # A bank or UPI reference (UTR) settles one payment in the whole business. Cash notes are free text.
        claim = (_claim_bank_reference(txn, resident["company_id"], bank_reference, ref.id, typed)
                 if bank_reference and method != "CASH" else None)
        doc = payment_doc(
            company_id=resident["company_id"], property_id=bill["property_id"], resident_id=resident["id"],
            resident_name=resident.get("full_name"), room_number=resident.get("room_number") or bill.get("room_number"), amount=amount,
            method=method, status="SUCCESS", billing_month=bill["billing_month"], paid_at=now_iso(),
            bank_reference=bank_reference, notes=notes, repeat_key=key, invoice_number=bill["invoice_number"],
            **({"charge_id": charge_id} if charge_id else {}),
        )
        record(round(paid + amount, 2))
        if claim:
            txn.set(claim[1], claim[2])
        txn.set(ref, doc)
        _count_payment(txn, {**doc, "id": ref.id}, charge, round(paid + amount, 2))
        return {**doc, "id": ref.id}, round(remaining - amount, 2)

    return run_transaction(body)


def _count_payment(txn, p: dict, charge: Optional[dict], bill_paid: float) -> None:
    """The summaries and payment history side of a confirmed payment, in its own transaction."""
    ops = summaries.payment_ops(p, charge_type=(charge or {}).get("invoice_type"))
    if charge:
        ops += summaries.bill_ops({**charge, "paid_amount": bill_paid})
    summaries.write(txn, ops)
    txn.set(*summaries.log_write(p)[1:])


def _inr(amount: float) -> str:
    return f"₹{amount:,.2f}".removesuffix(".00")


def plan_checkout_bills(txn, resident: dict) -> tuple[float, Callable[[float], list[tuple]], float]:
    """For a move-out: (unpaid bills in total, close(still_owed) -> writes, rent paid in advance). The deposit
    settles those bills, so they are closed, and whatever it did not cover becomes one bill the owner can still
    collect. Rent paid for months after this one is the resident's money: it is credited at move-out."""
    month, rid = this_month(), resident["id"]
    charges = [_charge_out(_with_id(s)) for s in
               db().collection("charges").where("resident_id", "==", rid).stream(transaction=txn)]
    payments = [_with_id(s) for s in
                db().collection("payments").where("resident_id", "==", rid).stream(transaction=txn)]
    claimed = [p for p in payments if p["status"] == "PENDING_VERIFICATION" and p.get("alerted")]
    if claimed:
        raise ConflictError(f"{_inr(sum(float(p['amount']) for p in claimed))} paid by UPI is waiting for you to check. "
                            "Confirm or reject it in Payments first, then check them out.")
    open_charges = [c for c in charges if c["status"] != "PAID"]
    rent = rent_invoice(resident, payments, month)

    def close(still_owed: float) -> list[tuple]:
        writes = [("update", db().collection("charges").document(c["id"]), {"closed_at_checkout": today_iso()}) for c in open_charges]
        writes += [op for c in open_charges for op in summaries.bill_ops({**c, "closed_at_checkout": today_iso()})]
        if still_owed > 0:
            ref = db().collection("charges").document(f"chg_moveout_{rid}")
            doc = _charge_doc(
                resident, invoice_number=f"BILL-{month.replace('-', '')}-{rid[:6].upper()}", invoice_type=MOVE_OUT_BALANCE,
                amount=still_owed, due_date=today_iso(), billing_month=month, notes="Left after the deposit was settled at move-out")
            writes += [("set", ref, doc), *summaries.new_bill_ops({**doc, "id": ref.id})]
        return writes

    advance = round(sum(float(p["amount"]) for p in payments if p["status"] == "SUCCESS" and not p.get("charge_id")
                        and (p.get("billing_month") or "") > month), 2)
    return amount_due(open_charges + ([rent] if rent else [])), close, advance


def _lock_resident_pending(txn, resident_id: str) -> tuple:
    """(lock document, payments this resident has waiting). Writing the lock serialises their UPI attempts."""
    lock = db().collection("resident_limits").document(resident_id)
    lock.get(transaction=txn)
    q = db().collection("payments").where("resident_id", "==", resident_id).where("status", "==", "PENDING_VERIFICATION")
    return lock, [_with_id(s) for s in q.stream(transaction=txn)]


def _same_bill(p: dict, charge_id: Optional[str], month: str) -> bool:
    return p.get("charge_id") == charge_id if charge_id else not p.get("charge_id") and p.get("billing_month") == month


def settle_cash_payment(payment_id: str, *, notes: Optional[str] = None) -> tuple[dict, bool]:
    """Owner confirms a pending resident CASH payment (no UTR required). Idempotent if already settled."""
    ref = db().collection("payments").document(payment_id)

    def body(txn):
        p = _with_id(ref.get(transaction=txn))
        if (p.get("method") or "").upper() != "CASH":
            raise BadRequestError("Only cash payments can be confirmed manually here.")
        if p.get("status") == "SUCCESS":
            return p, False
        if p.get("status") != "PENDING_VERIFICATION":
            raise BadRequestError("This cash payment was cancelled or rejected.")
        amount = float(p["amount"])
        paid, charge, record = _read_bill(txn, resident_id=p["resident_id"], month=p["billing_month"], charge_id=p.get("charge_id"))
        if charge:
            total = float(charge["amount"])
        else:
            rent = rent_for(get_resident(p["resident_id"]) or {}, p["billing_month"])
            total = max(rent, amount)
        if paid + amount > total + 0.005:
            raise ConflictError(f"₹{paid:,.0f} is already recorded on this bill, so confirming ₹{amount:,.0f} more would overpay it. "
                                "Reject this payment if it is a duplicate.")
        patch = {"status": "SUCCESS", "notes": notes, "paid_at": now_iso(),
                 **({"charge_id": charge["id"]} if charge else {})}
        record(round(paid + amount, 2))
        txn.update(ref, patch)
        _count_payment(txn, {**p, **patch}, charge, round(paid + amount, 2))
        return {**p, **patch}, True

    return run_transaction(body)


def settle_upi_webhook_payment(
    *, txn_ref: str, bank_reference: str, event_id: str, confirmed_amount: float
) -> tuple[dict, bool]:
    """Atomically settles a UPI payment verified by a signed bank webhook, with replay protection."""
    clean_utr = normalize_bank_reference(bank_reference)
    if not clean_utr:
        raise BadRequestError("Missing bank reference (UTR / RRN).")
    event_ref = db().collection("processed_webhook_events").document(_doc_key(f"upi_bank_{event_id}"))
    matches = [_with_id(s) for s in db().collection("payments").where("txn_ref", "==", txn_ref).limit(2).stream()]
    if not matches:
        raise NotFoundError("Payment with transaction ref not found.")
    if len(matches) > 1:
        raise ConflictError("Transaction reference matches more than one payment.")
    payment_ref = db().collection("payments").document(matches[0]["id"])

    def body(txn):
        if event_ref.get(transaction=txn).exists:
            p = _with_id(payment_ref.get(transaction=txn))
            return p, False
        p = _with_id(payment_ref.get(transaction=txn))
        if (p.get("method") or "UPI").upper() == "CASH":
            raise BadRequestError("Cash payments cannot be settled via bank UPI webhook.")
        if p.get("status") == "SUCCESS":
            txn.set(event_ref, {"provider": "UPI_BANK", "event_id": event_id, "payment_id": p["id"], "created_at": now_iso()})
            return p, False
        expected = round(float(p["amount"]), 2)
        if abs(round(float(confirmed_amount), 2) - expected) > 0.005:
            raise ConflictError(f"Amount mismatch: received {confirmed_amount}, expected {expected}.")
        if p.get("status") not in ("PENDING", "PENDING_VERIFICATION", "FAILED", "CANCELLED"):
            raise ConflictError(f"Payment cannot be settled from status '{p.get('status')}'.")
        _, claim, claim_doc = _claim_bank_reference(txn, p["company_id"], clean_utr, p["id"], bank_reference)
        paid, charge, record = _read_bill(txn, resident_id=p["resident_id"], month=p["billing_month"], charge_id=p.get("charge_id"))
        total = float(charge["amount"]) if charge else max(rent_for(get_resident(p["resident_id"]) or {}, p["billing_month"]), expected)
        if paid + expected > total + 0.005:
            raise ConflictError(f"₹{paid:,.0f} is already recorded on this bill, so settling ₹{expected:,.0f} more would overpay it.")
        patch = {"status": "SUCCESS", "bank_reference": clean_utr, "paid_at": now_iso(), "notes": "Settled via bank UPI webhook",
                 **({"charge_id": charge["id"]} if charge else {})}
        record(round(paid + expected, 2))
        txn.set(claim, claim_doc)
        txn.set(event_ref, {"provider": "UPI_BANK", "event_id": event_id, "payment_id": p["id"], "created_at": now_iso()})
        txn.update(payment_ref, patch)
        _count_payment(txn, {**p, **patch}, charge, round(paid + expected, 2))
        return {**p, **patch}, True

    return run_transaction(body)


def open_cash_payment(resident: dict, bill: dict, *, notes: Optional[str] = None) -> tuple[dict, bool]:
    """Resident reports a CASH payment: stays PENDING_VERIFICATION until owner confirms it.
    Returns (payment, created_new)."""
    charge_id = bill["id"] if bill["id"].startswith("chg_") else None
    month = bill["billing_month"]
    remaining = round(float(bill["amount"]) - float(bill.get("paid_amount") or 0), 2)
    if remaining <= 0:
        raise BadRequestError("This bill is already paid.")
    ref = db().collection("payments").document(new_id())

    def body(txn):
        lock, waiting = _lock_resident_pending(txn, resident["id"])
        existing = next((p for p in waiting if _same_bill(p, charge_id, month)), None)
        if existing:
            if (existing.get("method") or "").upper() == "CASH":
                return existing, False
            raise ConflictError("A UPI payment is already pending verification for this bill.")
        if len(waiting) >= MAX_OPEN_PENDING:
            raise TooManyRequestsError("You have too many payments waiting for confirmation. Ask your PG to check them first.")
        doc = payment_doc(
            company_id=resident["company_id"], property_id=resident["property_id"], resident_id=resident["id"],
            resident_name=resident.get("full_name"), room_number=resident.get("room_number"), amount=remaining,
            method="CASH", status="PENDING_VERIFICATION", billing_month=month, invoice_number=bill["invoice_number"],
            notes=(notes or "").strip() or None, alerted=True,
            **({"charge_id": charge_id} if charge_id else {}),
        )
        txn.set(ref, doc)
        txn.set(lock, {"updated_at": now_iso()}, merge=True)
        return {**doc, "id": ref.id}, True

    return run_transaction(body)


def open_admin_cash_payment(
    resident: dict,
    *,
    billing_month: str,
    amount: float,
    notes: Optional[str] = None,
    key: Optional[str] = None,
) -> tuple[dict, bool]:
    """Admin Collect Cash flow (Rent only): creates a PENDING_VERIFICATION CASH payment
    linked to the resident's rent record for `billing_month`. Idempotent on `key` and
    prevents duplicate pending Cash/UPI entries on the same rent bill."""
    amount = round(float(amount), 2)
    if amount <= 0:
        raise BadRequestError("Amount must be greater than zero.")
    ref = db().collection("payments").document(new_id())
    invoice_number = f"INV-{billing_month.replace('-', '')}-{resident['id'][:6].upper()}"

    def body(txn):
        lock, waiting = _lock_resident_pending(txn, resident["id"])
        if key:
            for s in db().collection("payments").where("resident_id", "==", resident["id"]).where("repeat_key", "==", key).limit(1).stream(transaction=txn):
                return _with_id(s), False
        existing = next((p for p in waiting if _same_bill(p, None, billing_month)), None)
        if existing:
            if (existing.get("method") or "").upper() == "CASH":
                return existing, False
            raise ConflictError("A UPI payment is already pending verification for this rent bill.")
        paid, _, _ = _read_bill(txn, resident_id=resident["id"], month=billing_month, charge_id=None)
        rent_total = rent_for(resident, billing_month)
        if billing_month == this_month() and rent_total > 0:
            remaining = round(rent_total - paid, 2)
            if remaining <= 0:
                raise ConflictError(f"Rent for {billing_month} is already fully paid.")
            if amount > remaining + 0.005:
                raise ConflictError(f"Cash amount {_inr(amount)} exceeds remaining rent balance {_inr(remaining)}.")
        doc = payment_doc(
            company_id=resident["company_id"],
            property_id=resident["property_id"],
            resident_id=resident["id"],
            resident_name=resident.get("full_name"),
            room_number=resident.get("room_number"),
            amount=amount,
            method="CASH",
            status="PENDING_VERIFICATION",
            billing_month=billing_month,
            invoice_number=invoice_number,
            notes=(notes or "").strip() or None,
            repeat_key=key,
            alerted=True,
        )
        txn.set(ref, doc)
        txn.set(lock, {"updated_at": now_iso()}, merge=True)
        return {**doc, "id": ref.id}, True

    return run_transaction(body)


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
            if (existing.get("method") or "").upper() == "CASH":
                raise ConflictError("A cash payment is already pending confirmation for this bill.")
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
            billing_month=month, invoice_number=bill["invoice_number"], txn_ref=f"TXN{ref.id.replace('-', '')[:12].upper()}",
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
        if status in ("CANCELLED", "FAILED") and p.get("alerted") and p.get("status") == "PENDING_VERIFICATION":
            # They told the owner the money was sent: only the owner, who can see the bank, may close it now.
            raise ConflictError("You told your PG this payment was made, so it can't be cancelled here. "
                                "Ask your PG to check their bank.")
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


def property_invoices(prop: dict, include_paid: bool = False) -> list[dict]:
    """Owner's billing list for one PG (Who owes): everyone's rent this month plus earlier unpaid rent and
    every unpaid bill, from the summaries. `include_paid`: bills already paid too (reads every bill)."""
    from app.firestore_db import screens

    if not include_paid and (out := screens.invoices(prop)) is not None:
        return out
    return property_invoices_slow(prop["id"])


def property_invoices_slow(property_id: str, residents: Optional[list[dict]] = None) -> list[dict]:
    """property_invoices worked out from the records, paid bills included.
    `residents`: the home's current residents, if the caller has already read them."""
    current = residents_for_report(property_id, LIVE_STATUSES) if residents is None else residents
    carry_unpaid_rent(property_id, current)
    payments = list_payments_for_month(property_id, this_month())
    out = [inv for r in current if (inv := rent_invoice(r, payments))]
    out += list_charges(property_id=property_id)
    return sorted(out, key=lambda i: (i["due_date"], i["invoice_number"]), reverse=True)


def resident_open_bills(resident: dict, payments: list[dict]) -> list[dict]:
    """What a resident can pay right now: this month's rent and any unpaid bills, earlier rent included."""
    carry_resident_rent(resident)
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
    stored = (db().collection("rent_ledger").document(bill_id).get().to_dict() or {}).get("charge_id")
    if stored:  # opened before the month ended; it is a stored bill now
        return get_charge(stored)
    return rent_invoice(resident, list_rent_payments(resident_id, month), month)


# ---------------------------------------------------------------------------
# in-app alerts (owner inbox) + device tokens
# ---------------------------------------------------------------------------

def notify_owners(company_id: str, *, title: str, body: str, kind: str, link: Optional[str] = None,
                  dedupe_key: Optional[str] = None, property_id: Optional[str] = None) -> None:
    """Never raises: an alert failing must not fail the action that triggered it.

    property_id: the home the alert is about. A manager limited to some homes sees (and is pushed) only
    the alerts of those homes; an alert without a home is company-wide, for the owner and for managers
    of every home only.

    Alerts sharing a dedupe_key are kept as one unread alert, moved back to the top with a count, so
    one person repeating an action cannot bury the owner's other alerts. Owners' phones get a push for
    a new alert, sent in the background; repeats of one still unread do not buzz the phone again."""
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
            "count": earlier + 1, "property_id": property_id,
        })
        batch.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[notifications] owner alert '{kind}' was not saved: {type(exc).__name__}")
        return
    if not earlier:
        from app.firestore_db.push import push_owners_later

        push_owners_later(company_id, title, body, link, property_id)


def notify_user(company_id: str, user_id: str, *, title: str, body: str, kind: str, link: Optional[str] = None) -> bool:
    """An alert in one login's own inbox (a resident's), and on their phone. Never raises; True if it was saved."""
    try:
        db().collection("notifications").document(newest_first_id()).set({
            "company_id": company_id, "audience": "USER", "user_id": user_id, "title": title[:200], "body": body[:1000],
            "kind": kind, "link": link, "is_read": False, "created_at": now_iso(), "dedupe_key": None, "count": 1,
            "property_id": None,
        })
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[notifications] alert '{kind}' was not saved: {type(exc).__name__}")
        return False
    from app.firestore_db.push import send_user_push

    send_user_push(user_id, title, body, link)
    return True


# Firestore's "in" takes at most 30 values; a manager of more homes than that sees the first 30 (sorted).
_MAX_IN = 30


def _inbox_query(company_id: str, user_id: str, is_owner: bool, homes: Optional[set] = None):
    """homes: for owner alerts, None for someone who manages every home, else the homes they manage.
    Alerts without a home (older ones, and company-wide ones) are left out for them."""
    q = db().collection("notifications")
    if not is_owner:
        return q.where("user_id", "==", user_id)
    q = q.where("company_id", "==", company_id).where("audience", "==", "OWNER")
    return q if homes is None else q.where("property_id", "in", sorted(homes)[:_MAX_IN] or [""])


def may_see_owner_alert(n: dict, company_id: str, homes: Optional[set]) -> bool:
    if n.get("company_id") != company_id or n.get("audience") != "OWNER":
        return False
    return homes is None or (n.get("property_id") is not None and n.get("property_id") in homes)


def list_notifications(company_id: str, user_id: str, is_owner: bool, limit: int = 50, unread_only: bool = False,
                       after: Optional[str] = None, homes: Optional[set] = None) -> list[dict]:
    q = _inbox_query(company_id, user_id, is_owner, homes)
    return newest(q.where("is_read", "==", False) if unread_only else q, limit, after)


def unread_count(company_id: str, user_id: str, is_owner: bool, homes: Optional[set] = None) -> int:
    """A count aggregation: billed as one read per 1,000 matches, not one per alert, so the
    badge the app polls costs almost nothing against Spark's free daily read quota."""
    return count(_inbox_query(company_id, user_id, is_owner, homes).where("is_read", "==", False))


def mark_read(notification_id: str, company_id: str, user_id: str, is_owner: bool, homes: Optional[set] = None) -> bool:
    ref = db().collection("notifications").document(notification_id)
    n = ref.get().to_dict() or {}
    mine = may_see_owner_alert(n, company_id, homes) if is_owner else n.get("user_id") == user_id
    if not mine:
        return False
    ref.update({"is_read": True})
    return True


def mark_all_read(company_id: str, user_id: str, is_owner: bool, homes: Optional[set] = None) -> int:
    n = 0
    unread = list(stream_all(_inbox_query(company_id, user_id, is_owner, homes).where("is_read", "==", False)))
    for i in range(0, len(unread), 400):
        batch = db().batch()
        for s in unread[i:i + 400]:
            batch.update(s.reference, {"is_read": True})
            n += 1
        batch.commit()
    return n


def submit_kyc(resident_id: str, details: dict, photos: dict[str, tuple[str, bytes]]) -> None:
    """Stores a resident's details and ID photos together, unless the owner has verified them meanwhile.
    New photos replace the whole previous set, so the owner never checks a mix of old and new."""
    ref = db().collection("residents").document(resident_id)
    docs = {
        db().collection("kyc_documents").document(f"{resident_id}_{doc_type}"): _kyc_doc(resident_id, doc_type, content_type, data)
        for doc_type, (content_type, data) in photos.items()
    }

    def body(txn):
        snap = ref.get(transaction=txn)
        if (snap.to_dict() or {}).get("kyc_status") == "VERIFIED":
            raise ConflictError("Your KYC is already verified.")
        on_file = list(db().collection("kyc_documents").where("resident_id", "==", resident_id).select([]).stream(transaction=txn))
        if not photos and not on_file:
            raise BadRequestError("Add the photos of your ID first.")
        proof = {"id_proof_type": id_proof_type(photos)} if photos else {}
        change = {**details, **proof, "kyc_submitted": True, "kyc_status": "SUBMITTED", "kyc_notes": None, "updated_at": now_iso()}
        txn.update(ref, change)
        if snap.exists:
            summaries.write(txn, summaries.resident_ops(_with_id(snap), {**_with_id(snap), **change}))
        for old in on_file if photos else ():
            if old.reference not in docs:
                txn.delete(old.reference)
        for doc_ref, doc in docs.items():
            txn.set(doc_ref, doc)

    run_transaction(body)


def request_exit(resident_id: str) -> tuple[dict, bool]:
    """Puts a current resident on notice. Returns (resident, whether this changed anything)."""
    ref = db().collection("residents").document(resident_id)

    def body(txn):
        r = _with_id(ref.get(transaction=txn))
        if r.get("status") == "NOTICE_PERIOD":
            return r, False
        if r.get("status") != "ACTIVE":  # e.g. checked out a moment ago
            raise ConflictError("You can only request an exit while your stay is active.")
        change = {"status": "NOTICE_PERIOD", "updated_at": now_iso()}
        txn.update(ref, change)
        summaries.write(txn, summaries.resident_ops(r, {**r, **change}))
        return r, True

    return run_transaction(body)


def save_device_token(user_id: str, token: str, platform: str, device_name: Optional[str]) -> dict:
    # Document id is derived from the token so re-registering the same device is an overwrite.
    import hashlib

    doc_id = hashlib.sha256(f"{user_id}:{token}".encode()).hexdigest()[:40]
    doc = {"user_id": user_id, "device_token": token, "platform": platform, "device_name": device_name,
           "is_active": True, "last_seen_at": now_iso()}
    col = db().collection("device_tokens")
    for other in col.where("device_token", "==", token).stream():  # a phone alerts only whoever signed in on it last
        if other.id != doc_id:
            other.reference.delete()
    col.document(doc_id).set(doc)
    return {"id": doc_id, **doc}


def forget_device_token(token: str) -> int:
    """Sign-out: this phone gets no more alerts. Knowing the token is enough, so it works after the session expired."""
    n = 0
    for s in db().collection("device_tokens").where("device_token", "==", token).stream():
        s.reference.delete()
        n += 1
    return n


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


def count_leads(company_id: str, property_id: Optional[str], homes: Optional[set]) -> int:
    q = db().collection("leads").where("company_id", "==", company_id)
    if property_id:
        return count(q.where("property_id", "==", property_id))
    return count(q) if homes is None else sum(count(q.where("property_id", "==", h)) for h in homes)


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
    """The Finance screen, from the summaries (finance_report_slow if they cannot be built right now)."""
    from app.firestore_db import screens

    out = screens.finance(company_id, property_id, month, months)
    return out if out is not None else finance_report_slow(company_id, property_id, month, months)


def finance_report_slow(company_id: str, property_id: Optional[str], month: str, months: int) -> dict:
    """Definitions follow finance_service.month_summary. A home that was switched off keeps its history here.
    Works everything out from the records: the reference the summaries are checked against."""
    from app.firestore_db import expenses

    props = [_with_id(d) for d in db().collection("properties").where("company_id", "==", company_id).stream()]
    spent_in = expenses.spent_by_month([p["id"] for p in props if not property_id or p["id"] == property_id])
    payments, residents, charges, deposits, beds = [], [], [], [], 0
    for p in props:
        if property_id and p["id"] != property_id:
            continue
        home = residents_for_report(p["id"])
        carry_unpaid_rent(p["id"], [r for r in home if r.get("status") in LIVE_STATUSES])
        payments += list_payments(p["id"], status="SUCCESS")
        residents += home
        charges += list_charges(property_id=p["id"])
        deposits += [s.to_dict() for s in stream_all(db().collection("deposit_ledger").where("property_id", "==", p["id"]))]
        beds += len(list_beds_by_property(p["id"])) if p.get("is_active", True) else 0
    current, start = this_month(), billing_start_month()
    residents = [r for r in residents if r.get("status") in LIVE_STATUSES + ("CHECKED_OUT", "MOVED_OUT")]
    joined_on = {r["id"]: to_local(r.get("check_in_date") or r.get("created_at"))[:10] for r in residents}
    left_on = {r["id"]: to_local(r.get("actual_check_out_date"))[:10] for r in residents if r["status"] not in LIVE_STATUSES}
    carried = {(c["resident_id"], c["billing_month"]): float(c["amount"]) for c in charges if c.get("carried")}
    balances = {c["id"] for c in charges if c["invoice_type"] == MOVE_OUT_BALANCE}  # already billed once, as the bills they replace
    rent_paid: dict[tuple, float] = {}
    for x in payments:
        if not x.get("charge_id"):
            k = (x.get("resident_id"), x.get("billing_month"))
            rent_paid[k] = round(rent_paid.get(k, 0) + float(x["amount"]), 2)

    def rent_billed(r: dict, m: str) -> float:
        left = left_on.get(r["id"])
        if joined_on[r["id"]][:7] > m or (left is not None and left[:7] < m):
            return 0.0
        if (r["id"], m) in carried:
            return carried[r["id"], m]
        if start <= m < current and (left or "")[:7] != m:
            return rent_paid.get((r["id"], m), 0.0)  # the month ended with nothing owed
        return rent_for(r, m)

    def summary(m: str) -> dict:
        paid = [x for x in payments if to_local(x.get("paid_at") or x.get("created_at"))[:7] == m]
        collected = round(sum(float(x["amount"]) for x in paid), 2)
        by_mode: dict[str, float] = {}
        for x in paid:
            mode = x.get("method") or "OTHER"
            by_mode[mode] = round(by_mode.get(mode, 0) + float(x["amount"]), 2)
        as_of = min(f"{m}-31", today_iso())  # month end, or today for the current month
        n = sum(1 for r in residents if joined_on[r["id"]] <= as_of and (r["id"] not in left_on or left_on[r["id"]] > as_of))
        joined = sum(1 for d in joined_on.values() if d[:7] == m)
        left = sum(1 for d in left_on.values() if d[:7] == m)
        billed = round(sum(rent_billed(r, m) for r in residents) + sum(
            float(c["amount"]) for c in charges if c["billing_month"] == m and not c.get("carried") and c["id"] not in balances), 2)
        billed_paid = round(sum(float(x["amount"]) for x in payments
                                if x.get("billing_month") == m and x.get("charge_id") not in balances), 2)
        unpaid = amount_due([c for c in charges if c["billing_month"] <= m]) if m <= current else 0.0
        if m == current or m < start:  # this month's rent is not a stored bill yet; months before the start never are
            unpaid += sum(max(0.0, rent_billed(r, m) - rent_paid.get((r["id"], m), 0.0)) for r in residents if r["id"] not in left_on)
        moved = {t: round(sum(float(e["amount"]) for e in deposits if e["type"] == t and to_local(e["created_at"])[:7] == m), 2)
                 for t in ("DEPOSIT_RECEIVED", "DEPOSIT_REFUNDED")}
        by_category = spent_in.get(m, {})  # whole paise
        spent = sum(by_category.values()) / 100
        profit = round(collected - spent, 2)
        return {
            "month": m, "is_current": m == current, "collected": collected, "collected_by_mode": by_mode,
            "payment_count": len(paid), "spent": spent,
            "spent_by_category": {k: v / 100 for k, v in sorted(by_category.items(), key=lambda x: -x[1])},
            "profit": profit, "margin_percent": round(profit / collected * 100, 1) if collected else None, "billed": billed, "billed_paid": billed_paid,
            "collection_rate_percent": round(min(billed_paid, billed) / billed * 100, 1) if billed else None,
            "unpaid_now": round(unpaid, 2), "residents": n, "joined": joined, "left": left, "net_growth": joined - left,
            "beds": beds, "occupancy_percent": round(min(n, beds) / beds * 100, 1) if beds else None,
            "revenue_per_resident": round(collected / n, 2) if n else None,
            "deposits_received": moved["DEPOSIT_RECEIVED"], "deposits_refunded": moved["DEPOSIT_REFUNDED"],
        }

    return compare_months(summary, month, months)


def compare_months(summary: Callable[[str], dict], month: str, months: int) -> dict:
    """The Finance reply: this month, the one before, the change between them, and a trend."""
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
