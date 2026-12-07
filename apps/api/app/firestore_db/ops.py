"""DATA_BACKEND=firestore: owner billing (rent dues + extra bills), in-app alerts, device tokens,
leads and the monthly finance report.

Rent is not stored as invoice documents. Like /resident/invoices, this month's rent for a resident
is worked out from their monthly_rent and the payments already made for that month, and is
identified as "{resident_id}:{YYYY-MM}". That keeps the owner's "Who owes" list and the resident's
"Pay rent" screen in exact agreement, with no monthly job to run. One-off bills the owner raises
("New bill": electricity, damage, ...) are real documents in the `charges` collection.
"""
from datetime import date, datetime, timezone
from typing import Optional

from app.firestore_db.client import db
from app.firestore_db.repo import (
    _with_id, get_resident, list_payments, list_properties, list_residents, new_id, now_iso,
)

LIVE_STATUSES = ("ACTIVE", "NOTICE_PERIOD")


def this_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _status(amount: float, paid: float, due_date: str) -> str:
    if paid >= amount - 0.005:
        return "PAID"
    if due_date < date.today().isoformat():
        return "OVERDUE"
    return "PARTIALLY_PAID" if paid > 0 else "PENDING"


# ---------------------------------------------------------------------------
# rent (worked out) + charges (stored)
# ---------------------------------------------------------------------------

def rent_invoice(resident: dict, payments: list[dict], billing_month: Optional[str] = None) -> Optional[dict]:
    """This month's rent for one resident, or None if they don't pay rent yet (no bed / no rent)."""
    rent = float(resident.get("monthly_rent") or 0)
    if rent <= 0 or resident.get("status") not in LIVE_STATUSES:
        return None
    month = billing_month or this_month()
    paid = sum(float(p["amount"]) for p in payments
               if p.get("resident_id") == resident["id"] and p.get("billing_month") == month
               and p.get("status") == "SUCCESS" and not p.get("charge_id"))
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
    return [_charge_out(_with_id(s)) for s in q.stream()]


def add_to_charge(charge_id: str, amount: float) -> dict:
    c = get_charge(charge_id) or {}
    paid = round(float(c.get("paid_amount") or 0) + float(amount), 2)
    db().collection("charges").document(charge_id).update({"paid_amount": paid})
    return get_charge(charge_id) or {}


def property_invoices(property_id: str) -> list[dict]:
    """Owner's billing list for one PG: everyone's rent this month plus any bills raised."""
    payments = list_payments(property_id, limit=1000)
    out = [inv for r in list_residents(property_id, limit=500) if (inv := rent_invoice(r, payments))]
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
    resident = get_resident(resident_id) if resident_id and len(month) == 7 else None
    if not resident:
        return None
    return rent_invoice(resident, list_payments(resident["property_id"], limit=1000), month)


# ---------------------------------------------------------------------------
# in-app alerts (owner inbox) + device tokens
# ---------------------------------------------------------------------------

def notify_owners(company_id: str, *, title: str, body: str, kind: str, link: Optional[str] = None) -> None:
    """Never raises: an alert failing must not fail the action that triggered it."""
    try:
        db().collection("notifications").document(new_id()).set({
            "company_id": company_id, "audience": "OWNER", "user_id": None, "title": title[:200], "body": body,
            "kind": kind, "link": link, "is_read": False, "created_at": now_iso(),
        })
    except Exception:  # noqa: BLE001
        pass


def _inbox_query(company_id: str, user_id: str, is_owner: bool):
    q = db().collection("notifications")
    return q.where("company_id", "==", company_id).where("audience", "==", "OWNER") if is_owner else q.where("user_id", "==", user_id)


def list_notifications(company_id: str, user_id: str, is_owner: bool, limit: int = 50, unread_only: bool = False) -> list[dict]:
    items = [_with_id(s) for s in _inbox_query(company_id, user_id, is_owner).stream()]
    if unread_only:
        items = [n for n in items if not n.get("is_read")]
    items.sort(key=lambda n: n.get("created_at") or "", reverse=True)
    return items[:limit]


def unread_count(company_id: str, user_id: str, is_owner: bool) -> int:
    """A count aggregation: billed as one read per 1,000 matches, not one per alert, so the
    badge the app polls costs almost nothing against Spark's free daily read quota."""
    q = _inbox_query(company_id, user_id, is_owner).where("is_read", "==", False)
    try:
        return int(q.count().get()[0][0].value)
    except Exception:  # noqa: BLE001 -- older emulators without aggregation support
        return sum(1 for _ in q.stream())


def mark_read(notification_id: str, company_id: str) -> bool:
    ref = db().collection("notifications").document(notification_id)
    snap = ref.get()
    if not snap.exists or (snap.to_dict() or {}).get("company_id") != company_id:
        return False
    ref.update({"is_read": True})
    return True


def mark_all_read(company_id: str, user_id: str, is_owner: bool) -> int:
    n = 0
    for s in _inbox_query(company_id, user_id, is_owner).stream():
        if not (s.to_dict() or {}).get("is_read"):
            s.reference.update({"is_read": True})
            n += 1
    return n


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
    lid = new_id()
    doc = {
        "company_id": company_id, "property_id": property_id, "property_name": property_name, "name": name,
        "phone": phone, "email": email, "source": source, "requirement": requirement, "notes": notes,
        "status": "NEW", "visit_date": None, "follow_up_date": None, "created_at": now_iso(), "updated_at": now_iso(),
    }
    db().collection("leads").document(lid).set(doc)
    doc["id"] = lid
    return doc


def list_leads(company_id: str) -> list[dict]:
    items = [_with_id(s) for s in db().collection("leads").where("company_id", "==", company_id).stream()]
    return sorted(items, key=lambda x: x.get("created_at") or "", reverse=True)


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
        payments += list_payments(p["id"], limit=5000)
        residents += list_residents(p["id"], limit=2000)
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
