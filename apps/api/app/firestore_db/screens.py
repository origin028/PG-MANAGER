"""The owner's busy screens (Home, Who owes, Finance, resident lists, payment history) read from the summary
documents (summaries.py), so each costs a few dozen reads at 1,000 residents instead of thousands.

Every function returns None when a home's summaries cannot be built right now; the caller then uses the
slow version, which works the same figures out from the records (repo.homes_overview_slow,
ops.property_invoices_slow, ops.finance_report_slow). The launch checks hold the two to the same answers.
"""
from typing import Optional

from app.firestore_db import summaries as S
from app.firestore_db.client import db
from app.firestore_db.fsutil import count, newest, this_month, to_local, today_iso

LIVE = S.LIVE
OPEN_COMPLAINTS = ("OPEN", "PENDING", "ASSIGNED", "IN_PROGRESS")


def live(h: S.Home) -> list[dict]:
    return [r for r in h.residents if r.get("status") in LIVE]


def home_now(prop: dict, months: tuple = ()) -> Optional[S.Home]:
    """A home's summaries for this month (and `months`), after storing last month's unpaid rent as bills."""
    from app.firestore_db.ops import carry_unpaid_rent

    h = S.ensure(prop)
    if h is not None and carry_unpaid_rent(prop["id"], live(h)):
        h = S.load(prop)
    if h is not None:
        S.load_months(h, (this_month(), *months))
    return h


def rent_bills(h: S.Home, month: Optional[str] = None) -> list[dict]:
    from app.firestore_db.ops import rent_invoice

    month = month or this_month()
    paid = h.month(month).rent_paid
    return [inv for r in live(h) if (inv := rent_invoice(r, [], month, paid=paid.get(r["id"], 0) / 100))]


def open_bills(h: S.Home) -> list[dict]:
    from app.firestore_db.ops import _charge_out

    return [_charge_out(b) for b in h.bills]


def invoices(prop: dict) -> Optional[list[dict]]:
    """Who owes: everyone's rent this month and every unpaid bill (paid bills are left out)."""
    h = home_now(prop)
    if h is None:
        return None
    return sorted(rent_bills(h) + open_bills(h), key=lambda i: (i["due_date"], i["invoice_number"]), reverse=True)


def rent_due(h: S.Home) -> float:
    from app.firestore_db.ops import amount_due

    return amount_due(rent_bills(h) + open_bills(h))


def _waiting_counts(pid: str) -> dict:
    waiting = [
        s.to_dict() or {}
        for s in db().collection("payments").where("property_id", "==", pid).where("status", "==", "PENDING_VERIFICATION").stream()
    ]
    cash = sum(1 for p in waiting if (p.get("method") or "").upper() == "CASH")
    # Only UPI payments the resident said they made: an attempt nobody reported is not money to look for.
    upi = sum(1 for p in waiting if (p.get("method") or "").upper() != "CASH" and p.get("alerted"))
    return {"upi_to_confirm": upi, "cash_to_confirm": cash}


def home_card(prop: dict, h: S.Home) -> dict:
    from app.firestore_db.repo import _with_portal

    pid = prop["id"]
    beds = count(db().collection("beds").where("property_id", "==", pid).where("is_active", "==", True))
    rooms = count(db().collection("rooms").where("property_id", "==", pid).where("is_active", "==", True))
    occupied, rooms_in_use = sum(h.occ.values()), sum(1 for n in h.occ.values() if n > 0)
    active = live(h)
    return {
        "id": pid, "name": prop["name"], "code": prop["code"], "city": prop.get("city"), "property_type": prop.get("property_type"),
        "rooms": rooms, "empty_rooms": max(0, rooms - rooms_in_use), "beds": beds, "occupied_beds": occupied,
        "free_beds": max(0, beds - occupied), "occupancy_percent": round(occupied / beds * 100, 1) if beds else None,
        "residents": len(active), "on_notice": sum(1 for r in active if r.get("status") == "NOTICE_PERIOD"),
        "collected_this_month": round((h.month(this_month()).collected - h.month(this_month()).unstamped) / 100, 2), "rent_due": rent_due(h),
        "open_complaints": count(db().collection("complaints").where("property_id", "==", pid).where("status", "in", list(OPEN_COMPLAINTS))),
        "signups_waiting": sum(1 for r in h.residents if r.get("status") == "PENDING_APPROVAL"),
        "kyc_to_verify": sum(1 for r in active if r.get("kyc_status") == "SUBMITTED"),
        "access_paused": sum(1 for r in active if not _with_portal(dict(r)).get("portal_enabled", True)),
        **_waiting_counts(pid),
    }


def home_cards(props: list[dict]) -> Optional[list[dict]]:
    cards = []
    for p in props:
        h = home_now(p)
        if h is None:
            return None
        cards.append(home_card(p, h))
    return cards


def company_props(company_id: str) -> list[dict]:
    """Every home of the company, switched-off ones included (their money stays in the totals)."""
    return [{**(s.to_dict() or {}), "id": s.id} for s in db().collection("properties").where("company_id", "==", company_id).stream()]


def financial(company_id: str, homes: Optional[set]) -> Optional[dict]:
    """All-time totals for /reports/financial. `homes`: only these (a manager), None for all."""
    props = [p for p in company_props(company_id) if homes is None or p["id"] in homes]
    gross = spent = n_paid = n_spent = due_paise = 0
    by_mode: dict[str, int] = {}
    for p in props:
        h = home_now(p) if p.get("is_active", True) else S.ensure(p)
        if h is None:
            return None
        gross, n_paid = gross + h.life("life_collected"), n_paid + h.life("life_count")
        spent, n_spent = spent + h.life("life_spent"), n_spent + h.life("life_expenses")
        for k, v in h.doc.items():
            if k.startswith("life_mode_") and v:
                by_mode[k[10:]] = by_mode.get(k[10:], 0) + int(v)
        if p.get("is_active", True):
            due_paise += S.paise(rent_due(h))
    return {"gross_collections": gross / 100, "total_expenses": spent / 100, "net_operating_profit": round((gross - spent) / 100, 2),
            "pending_rent": round(due_paise / 100, 2), "collections_by_mode": {k: v / 100 for k, v in by_mode.items()},
            "payment_count": n_paid, "expense_count": n_spent}


# ---------------------------------------------------------------------------
# finance: the same definitions as ops.finance_report_slow, over the summaries
# ---------------------------------------------------------------------------

class _Months:
    """One month of several homes added together."""

    def __init__(self, homes: list[S.Home], m: str):
        parts = [h.month(m) for h in homes]
        self.collected = sum(x.collected for x in parts)
        self.payment_count = sum(x.payment_count for x in parts)
        self.billed_paid = sum(x.billed_paid for x in parts)
        self.charges_billed = sum(x.charges_billed for x in parts)
        self.dep_in, self.dep_out = sum(x.dep_in for x in parts), sum(x.dep_out for x in parts)
        self.by_mode, self.rent_paid, self.carried, self.spent = {}, {}, {}, {}
        for x in parts:
            for mine, theirs in ((self.by_mode, x.by_mode), (self.rent_paid, x.rent_paid), (self.carried, x.carried), (self.spent, x.spent)):
                for k, v in theirs.items():
                    mine[k] = mine.get(k, 0) + v


def finance(company_id: str, property_id: Optional[str], month: str, months: int) -> Optional[dict]:
    from app.firestore_db import ops

    props = [p for p in company_props(company_id) if not property_id or p["id"] == property_id]
    need = tuple(sorted(set(S.this_and(months, month)) | {ops._shift(month, -1)}))
    homes = []
    for p in props:
        h = home_now(p, need)
        if h is None:
            return None
        homes.append(h)
    beds = sum(count(db().collection("beds").where("property_id", "==", p["id"]).where("is_active", "==", True))
               for p in props if p.get("is_active", True))
    current, start = this_month(), ops.billing_start_month()
    residents = [r for h in homes for r in h.residents if r.get("status") in LIVE + ("CHECKED_OUT", "MOVED_OUT")]
    joined_on = {r["id"]: to_local(r.get("check_in_date") or r.get("created_at"))[:10] for r in residents}
    left_on = {r["id"]: to_local(r.get("actual_check_out_date"))[:10] for r in residents if r["status"] not in LIVE}
    bills = [b for h in homes for b in open_bills(h)]
    cache: dict[str, _Months] = {}

    def mon(m: str) -> _Months:
        if m not in cache:
            for h in homes:
                S.load_months(h, [m])
            cache[m] = _Months(homes, m)
        return cache[m]

    def rent_billed(r: dict, m: str, x: _Months) -> float:
        left = left_on.get(r["id"])
        if joined_on[r["id"]][:7] > m or (left is not None and left[:7] < m):
            return 0.0
        if r["id"] in x.carried:
            return x.carried[r["id"]] / 100
        if start <= m < current and (left or "")[:7] != m:
            return x.rent_paid.get(r["id"], 0) / 100  # the month ended with nothing owed
        pin = r.get("rent_pinned") or {}  # same rule as ops.rent_for: a change applies from the next month
        return float(pin.get("amount") or 0) if pin.get("month") == m else float(r.get("monthly_rent") or 0)

    def summary(m: str) -> dict:
        x = mon(m)
        collected = x.collected / 100
        as_of = min(f"{m}-31", today_iso())
        n = sum(1 for r in residents if joined_on[r["id"]] <= as_of and (r["id"] not in left_on or left_on[r["id"]] > as_of))
        joined = sum(1 for d in joined_on.values() if d[:7] == m)
        left = sum(1 for d in left_on.values() if d[:7] == m)
        billed = round(sum(rent_billed(r, m, x) for r in residents) + x.charges_billed / 100, 2)
        billed_paid = x.billed_paid / 100
        unpaid = ops.amount_due([b for b in bills if b["billing_month"] <= m]) if m <= current else 0.0
        if m == current or m < start:
            unpaid += sum(max(0.0, rent_billed(r, m, x) - x.rent_paid.get(r["id"], 0) / 100) for r in residents if r["id"] not in left_on)
        spent = sum(x.spent.values()) / 100
        profit = round(collected - spent, 2)
        return {
            "month": m, "is_current": m == current, "collected": collected, "collected_by_mode": {k: v / 100 for k, v in x.by_mode.items()},
            "payment_count": x.payment_count, "spent": spent,
            "spent_by_category": {k: v / 100 for k, v in sorted(x.spent.items(), key=lambda kv: -kv[1])},
            "profit": profit, "margin_percent": round(profit / collected * 100, 1) if collected else None, "billed": billed, "billed_paid": billed_paid,
            "collection_rate_percent": round(min(billed_paid, billed) / billed * 100, 1) if billed else None,
            "unpaid_now": round(unpaid, 2), "residents": n, "joined": joined, "left": left, "net_growth": joined - left,
            "beds": beds, "occupancy_percent": round(min(n, beds) / beds * 100, 1) if beds else None,
            "revenue_per_resident": round(collected / n, 2) if n else None,
            "deposits_received": x.dep_in / 100, "deposits_refunded": x.dep_out / 100,
        }

    return ops.compare_months(summary, month, months)


# ---------------------------------------------------------------------------
# lists: newest first, one page at a time, with the true total
# ---------------------------------------------------------------------------

def resident_rows(prop: dict, status: Optional[str] = None, q: Optional[str] = None) -> Optional[list[dict]]:
    """Everyone in the home with this status matching the search, newest first. The search covers the whole home."""
    from app.firestore_db.repo import _with_portal

    h = S.ensure(prop)
    if h is None:
        return None
    rows = [_with_portal(dict(r)) for r in h.residents if (not status or r.get("status") == status) and S.matches(r, q)]
    return S.newest_first(rows)


def full_records(rows: list[dict]) -> list[dict]:
    """The stored resident records of these rows, in the same order (one read each)."""
    snaps = db().get_all([db().collection("residents").document(r["id"]) for r in rows]) if rows else []
    by_id = {s.id: {**(s.to_dict() or {}), "id": s.id} for s in snaps if s.exists}
    return [by_id[r["id"]] for r in rows if r["id"] in by_id]


def history_page(prop: dict, after: Optional[str], limit: int) -> Optional[tuple[list[dict], int, Optional[str]]]:
    """Confirmed payments, newest first (from payment_log)."""
    h = S.ensure(prop)
    if h is None:
        return None
    rows = newest(db().collection(S.LOG).where("property_id", "==", prop["id"]), limit + 1, after)
    page = [{**r, "id": r["payment_id"], "log_id": r["id"]} for r in rows[:limit]]
    return page, h.life("life_count"), (page[-1]["log_id"] if len(rows) > limit and page else None)


def resident_payments(resident: dict, limit: int) -> list[dict]:
    """A resident's newest payments: confirmed ones from the payment history copies, and every attempt for
    this month's and last month's bills (waiting, cancelled or rejected), newest first."""
    from app.firestore_db.ops import payable_months
    from app.firestore_db.repo import list_payments_for_months

    q = db().collection(S.LOG).where("resident_id", "==", resident["id"])
    done = [{**r, "id": r["payment_id"]} for r in newest(q, limit)]
    recent = list_payments_for_months(resident["id"], list(payable_months()))
    out = {p["id"]: p for p in done + recent}
    return sorted(out.values(), key=lambda p: (p.get("created_at") or "", p["id"]), reverse=True)[:limit]
