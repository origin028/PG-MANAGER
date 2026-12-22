"""DATA_BACKEND=firestore: money the business spends (groceries, salaries, bills ...), one document per
expense in `expenses`. Amounts are stored as whole paise (`amount_paise`), never as floats; replies
also carry `amount` in rupees, the shape the Postgres /expenses routes return."""
from decimal import Decimal
from typing import Optional

from app.core.exceptions import NotFoundError
from app.firestore_db import client, fsutil, summaries
from app.firestore_db.repo import now_iso, write_audit

CATEGORIES = ("GROCERIES", "UTILITIES", "MAINTENANCE", "SALARY", "RENT_TO_OWNER", "INTERNET", "OTHER")
METHODS = ("CASH", "UPI", "BANK_TRANSFER", "CARD", "CHEQUE", "OTHER")
EDITABLE = ("category", "title", "amount_paise", "method", "date", "notes")


def to_paise(rupees: Decimal) -> int:
    return int((Decimal(rupees) * 100).to_integral_value())


def _out(snap_or_doc, doc_id: Optional[str] = None) -> dict:
    d = dict(snap_or_doc)
    d["id"] = doc_id or d.get("id")
    d["amount"] = d.get("amount_paise", 0) / 100
    d.pop("repeat_key", None)
    return d


def _col():
    return client.db().collection("expenses")


def create(*, company_id: str, prop: dict, actor: dict, category: str, title: str, amount_paise: int, method: str,
           date: str, notes: Optional[str], repeat_key: Optional[str]) -> dict:
    """One expense. Sending the same form twice (same idempotency key) records it once."""
    doc = {
        "company_id": company_id, "property_id": prop["id"], "property_name": prop.get("name"),
        "created_by_id": actor["id"], "category": category, "title": title, "amount_paise": amount_paise,
        "method": method, "date": date, "notes": notes, "repeat_key": repeat_key,
        "created_at": now_iso(), "updated_at": now_iso(),
    }
    if repeat_key:
        for s in _col().where("company_id", "==", company_id).where("repeat_key", "==", repeat_key).limit(1).stream():
            return _out(s.to_dict(), s.id)
    ref = _col().document(fsutil.newest_first_id())
    batch = client.db().batch()  # the expense and the summaries' totals, together or not at all
    batch.set(ref, doc)
    summaries.write(batch, summaries.expense_ops(doc, 1))
    batch.commit()
    write_audit("EXPENSE_CREATED", company_id=company_id, resource_id=ref.id, actor=actor,
                details={"title": title, "amount_paise": amount_paise, "category": category})
    return _out(doc, ref.id)


def get(expense_id: str, company_id: str) -> dict:
    snap = _col().document(expense_id).get()
    d = snap.to_dict() if snap.exists else None
    if not d or d.get("company_id") != company_id:
        raise NotFoundError("Expense record not found.")
    return _out(d, snap.id)


def list_for(property_ids: list[str], *, category: Optional[str] = None, date_from: Optional[str] = None,
             date_to: Optional[str] = None) -> list[dict]:
    """Every expense of these homes, newest date first. Filters are applied here, so no composite index is needed."""
    out = []
    for pid in property_ids:
        for s in fsutil.stream_all(_col().where("property_id", "==", pid)):
            d = s.to_dict() or {}
            if category and d.get("category") != category:
                continue
            if (date_from and d.get("date", "") < date_from) or (date_to and d.get("date", "") > date_to):
                continue
            out.append(_out(d, s.id))
    return sorted(out, key=lambda e: (e.get("date") or "", e.get("created_at") or ""), reverse=True)


def update(expense_id: str, company_id: str, patch: dict, actor: dict) -> dict:
    ref = _col().document(expense_id)
    patch = {k: v for k, v in patch.items() if k in EDITABLE}

    def body(txn):
        d = ref.get(transaction=txn).to_dict()
        if not d or d.get("company_id") != company_id:
            raise NotFoundError("Expense record not found.")
        if not patch:
            return d
        before = {k: d.get(k) for k in patch}
        new = {**d, **patch, "updated_at": now_iso()}
        txn.set(ref, new)
        summaries.write(txn, summaries.expense_ops(d, -1) + summaries.expense_ops(new, 1))
        write_audit("EXPENSE_UPDATED", company_id=company_id, resource_id=expense_id, actor=actor,
                    details={"before": before, "after": patch}, txn=txn)
        return new

    return _out(fsutil.run_transaction(body), expense_id)


def delete(expense_id: str, company_id: str, actor: dict) -> None:
    ref = _col().document(expense_id)

    def body(txn):
        d = ref.get(transaction=txn).to_dict()
        if not d or d.get("company_id") != company_id:
            raise NotFoundError("Expense record not found.")
        txn.delete(ref)
        summaries.write(txn, summaries.expense_ops(d, -1))
        write_audit("EXPENSE_DELETED", company_id=company_id, resource_id=expense_id, actor=actor,
                    details={"title": d.get("title"), "amount_paise": d.get("amount_paise")}, txn=txn)

    fsutil.run_transaction(body)


def company_total(company_id: str, property_ids: Optional[set[str]] = None) -> tuple[int, int]:
    """(paise, how many) of every expense the company has recorded, closed homes included; only these
    homes' when property_ids is given (a manager limited to some homes)."""
    rows = [s.to_dict() or {} for s in fsutil.stream_all(_col().where("company_id", "==", company_id))]
    if property_ids is not None:
        rows = [d for d in rows if d.get("property_id") in property_ids]
    return sum(int(d.get("amount_paise") or 0) for d in rows), len(rows)


def spent_by_month(property_ids: list[str]) -> dict[str, dict[str, int]]:
    """{"YYYY-MM": {category: paise}} for these homes. For the finance report."""
    out: dict[str, dict[str, int]] = {}
    for pid in property_ids:
        for s in fsutil.stream_all(_col().where("property_id", "==", pid)):
            d = s.to_dict() or {}
            month = (d.get("date") or "")[:7]
            if month:
                cats = out.setdefault(month, {})
                cats[d.get("category") or "OTHER"] = cats.get(d.get("category") or "OTHER", 0) + int(d.get("amount_paise") or 0)
    return out
