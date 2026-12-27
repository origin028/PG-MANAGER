"""Summary documents: what the owner's screens need, kept up to date in the same transaction as each change,
so Home, Who owes and Finance read a handful of documents instead of every resident and payment.

Collection `summaries`, one set per home (property). Money is whole paise (int), never floats.
- home_{pid}: what is true now. `b_{charge_id}`: each unpaid bill (the fields its row shows); `occ_{room_id}`:
  occupied beds in that room; `life_*`: all-time money in and out; `gen`: bumped by every change below, so a
  rebuild can tell that something changed while it was reading.
- roster_{pid}_{k} (k < SHARDS): `r_{resident_id}`: the resident's list fields (R_FIELDS, as a list), every
  status included. Split in SHARDS documents so a big home stays far below Firestore's 1 MiB per document.
- month_{pid}_{YYYY-MM}: money of one month. By the month it was paid in: `collected`, `mode_{METHOD}`,
  `payment_count`. By the month it pays for: `billed_paid`, `p_{resident_id}` (rent paid, not a stored bill),
  `k_{resident_id}` (a month's rent kept as a stored bill), `charges_billed` (other bills). By when it happened:
  `dep_in`/`dep_out` (deposits received/refunded), `spent_{CATEGORY}` (expenses, by their date).
- payment_log/{newest first id}: a copy of every confirmed payment, for the payment history pages.

Homes without these documents (data from before them) are rebuilt from the source records the first time a
screen needs them (ensure_built), and `python -m app.tasks.firestore_summaries rebuild` rebuilds or checks
them all. The rules for what counts where are the same as the slow reports in repo.py and ops.py
(homes_overview_slow, finance_report_slow), which the launch checks compare these against.
"""
import base64
import hashlib
from datetime import datetime, timezone
from typing import Iterable, Optional

from google.cloud.firestore_v1.transforms import DELETE_FIELD, Increment

from app.core.logging import logger
from app.firestore_db.client import db
from app.firestore_db.fsutil import run_transaction, stream_all, this_month, to_local

COL = "summaries"
LOG = "payment_log"
SHARDS = 4
VERSION = 1
LIVE = ("ACTIVE", "NOTICE_PERIOD")
MOVE_OUT_BALANCE = "MOVE_OUT_BALANCE"
R_FIELDS = ("full_name", "phone", "room_id", "room_number", "bed_id", "bed_number", "check_in_date", "created_at",
            "status", "approval_status", "kyc_status", "kyc_submitted", "kyc_due_at", "portal_enabled", "portal_reason",
            "monthly_rent", "rent_pinned", "rent_due_day", "actual_check_out_date", "rent_carried")
B_FIELDS = ("resident_id", "resident_name", "resident_phone", "room_number", "invoice_number", "invoice_type",
            "amount", "paid_amount", "due_date", "billing_month", "notes", "carried", "closed_at_checkout", "created_at")
META = ("built_at", "version", "gen", "property_id", "company_id", "month", "shard")


def paise(amount) -> int:
    return int(round(float(amount or 0) * 100))


def home_ref(pid: str):
    return db().collection(COL).document(f"home_{pid}")


def roster_ref(pid: str, k: int):
    return db().collection(COL).document(f"roster_{pid}_{k}")


def month_ref(pid: str, month: str):
    return db().collection(COL).document(f"month_{pid}_{month}")


def shard(resident_id: str) -> int:
    return int(hashlib.sha1(resident_id.encode()).hexdigest(), 16) % SHARDS


# ---------------------------------------------------------------------------
# writes: blind, merged updates that callers add to their own transaction or batch
# ---------------------------------------------------------------------------

def _op(ref, data: dict) -> tuple:
    return ("sum", ref, data)


def _bump(pid: str, **fields) -> tuple:
    return _op(home_ref(pid), {"gen": Increment(1), "property_id": pid, **fields})


def write(w, ops: Iterable[tuple]) -> None:
    """Applies summary ops to a transaction or batch: one merged write per document (a commit may not hold two
    writes to one document), with the Increments to one field added together."""
    merged: dict[str, tuple] = {}
    for _, ref, data in ops:
        ref_, fields = merged.setdefault(ref.id, (ref, {}))
        for k, v in data.items():
            old = fields.get(k)
            fields[k] = Increment(old.value + v.value) if isinstance(v, Increment) and isinstance(old, Increment) else v
    for ref, fields in merged.values():
        w.set(ref, fields, merge=True)


def entry(r: dict) -> list:
    return [r.get(k) for k in R_FIELDS]


def resident_ops(before: Optional[dict], after: Optional[dict]) -> list[tuple]:
    """A resident record changed from `before` to `after` (None: did not exist / removed). Both carry "id"."""
    rid = (after or before)["id"]
    old_pid, new_pid = (before or {}).get("property_id"), (after or {}).get("property_id")
    if before and after and old_pid == new_pid and entry(before) == entry(after):
        return []
    ops = []
    if old_pid and old_pid != new_pid:
        ops += [_op(roster_ref(old_pid, shard(rid)), {f"r_{rid}": DELETE_FIELD}), _bump(old_pid)]
    if new_pid:
        ops += [_op(roster_ref(new_pid, shard(rid)), {f"r_{rid}": entry(after), "property_id": new_pid}), _bump(new_pid)]
    return ops


def merged(before: dict, patch: dict) -> dict:
    """A document after an update with `patch` (DELETE_FIELD removes a field)."""
    out = dict(before)
    for k, v in patch.items():
        if v is DELETE_FIELD:
            out.pop(k, None)
        else:
            out[k] = v
    return out


def bed_ops(property_id: str, room_id: Optional[str], change: int) -> list[tuple]:
    """A bed in this room became occupied (+1) or free (-1)."""
    return [_bump(property_id, **{f"occ_{room_id}": Increment(change)})] if room_id else []


def _bill_open(c: dict) -> bool:
    return not c.get("closed_at_checkout") and paise(c.get("paid_amount")) < paise(c["amount"])


def bill_ops(charge: dict) -> list[tuple]:
    """A stored bill as it now stands (needs "id" and "property_id"): kept on the home while unpaid."""
    value = [charge.get(k) for k in B_FIELDS] if _bill_open(charge) else DELETE_FIELD
    return [_bump(charge["property_id"], **{f"b_{charge['id']}": value})]


def new_bill_ops(charge: dict) -> list[tuple]:
    """A bill was created: shown while unpaid, and counted as billed for its month."""
    pid, month = charge["property_id"], charge["billing_month"]
    if charge.get("carried"):
        counted = {f"k_{charge['resident_id']}": paise(charge["amount"])}
    elif charge.get("invoice_type") == MOVE_OUT_BALANCE:
        counted = {}  # already billed once, as the bills it replaces
    else:
        counted = {"charges_billed": Increment(paise(charge["amount"]))}
    return bill_ops(charge) + ([_op(month_ref(pid, month), {**counted, "property_id": pid, "month": month})] if counted else [])


def payment_ops(p: dict, *, charge_type: Optional[str] = None, sign: int = 1) -> list[tuple]:
    """A payment was confirmed (status SUCCESS), or with sign=-1 a confirmed one was undone. `p` needs id,
    property_id, amount, method, paid_at, billing_month, resident_id and charge_id if it paid a stored bill
    of type `charge_type`."""
    pid, a = p["property_id"], sign * paise(p["amount"])
    mode = p.get("method") or "OTHER"
    paid_in = to_local(p.get("paid_at") or p.get("created_at"))[:7]
    ops = [_op(month_ref(pid, paid_in), {"collected": Increment(a), f"mode_{mode}": Increment(a), "payment_count": Increment(sign),
                                         "property_id": pid, "month": paid_in}),
           _bump(pid, life_collected=Increment(a), life_count=Increment(sign), **{f"life_mode_{mode}": Increment(a)})]
    month = p.get("billing_month")
    if month:
        pays_for = {} if charge_type == MOVE_OUT_BALANCE else {"billed_paid": Increment(a)}
        if not p.get("charge_id"):
            pays_for[f"p_{p['resident_id']}"] = Increment(a)
        if pays_for:
            ops.append(_op(month_ref(pid, month), {**pays_for, "property_id": pid, "month": month}))
    return ops


def log_id(p: dict) -> str:
    """Sorts newest first by when the payment was made; the same payment always gets the same id."""
    at = p.get("created_at") or p.get("paid_at") or ""
    try:
        when = datetime.fromisoformat(at.replace("Z", "+00:00"))
        us = int((when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp() * 1_000_000)
    except ValueError:
        us = 0
    return f"-{10**17 - us:017d}-{p['id']}"[:64]


def log_write(p: dict) -> tuple:
    """("set", ref, doc) for the payment history copy of a confirmed payment."""
    doc = {k: v for k, v in p.items() if k != "id"}
    return ("set", db().collection(LOG).document(log_id(p)), {**doc, "payment_id": p["id"]})


def deposit_ops(entry_doc: dict, sign: int = 1) -> list[tuple]:
    kind = {"DEPOSIT_RECEIVED": "dep_in", "DEPOSIT_REFUNDED": "dep_out"}.get(entry_doc.get("type"))
    pid = entry_doc.get("property_id")
    if not kind or not pid:
        return []
    month = to_local(entry_doc["created_at"])[:7]
    return [_op(month_ref(pid, month), {kind: Increment(sign * paise(entry_doc["amount"])), "property_id": pid, "month": month}),
            _bump(pid)]


def expense_ops(e: dict, sign: int) -> list[tuple]:
    """An expense was added (+1) or taken away (-1; an edit is both)."""
    pid, amount = e.get("property_id"), int(e.get("amount_paise") or 0) * sign
    if not pid:
        return []
    ops = [_bump(pid, life_spent=Increment(amount), life_expenses=Increment(sign))]
    month = (e.get("date") or "")[:7]
    if month:
        ops.append(_op(month_ref(pid, month), {f"spent_{e.get('category') or 'OTHER'}": Increment(amount),
                                               "property_id": pid, "month": month}))
    return ops


# ---------------------------------------------------------------------------
# reading them back
# ---------------------------------------------------------------------------

class Home:
    """One home's summaries, as plain values: residents (every status), unpaid bills, room occupancy, all-time money."""

    def __init__(self, prop: dict, home: dict, rosters: list[dict]):
        self.prop, self.pid, self.doc = prop, prop["id"], home
        base = {"property_id": prop["id"], "company_id": prop.get("company_id"), "property_name": prop.get("name")}
        self.residents = [{**{f: x for f, x in zip(R_FIELDS, v) if x is not None}, **base, "id": k[2:]}
                          for r in rosters for k, v in r.items() if k.startswith("r_")]
        self.bills = [{**dict(zip(B_FIELDS, v)), "id": k[2:], "property_id": prop["id"], "property_name": prop.get("name"),
                       "company_id": prop.get("company_id")} for k, v in home.items() if k.startswith("b_")]
        self.occ = {k[4:]: int(v) for k, v in home.items() if k.startswith("occ_") and v}
        self.months: dict[str, dict] = {}

    def life(self, key: str) -> int:
        return int(self.doc.get(key) or 0)

    def month(self, m: str) -> "Month":
        return Month(self.months.get(m) or {})


class Month:
    def __init__(self, d: dict):
        self.d = d
        num = lambda k: int(d.get(k) or 0)  # noqa: E731
        self.collected, self.payment_count, self.billed_paid = num("collected"), num("payment_count"), num("billed_paid")
        self.charges_billed, self.dep_in, self.dep_out = num("charges_billed"), num("dep_in"), num("dep_out")
        self.unstamped = num("collected_unstamped")
        self.by_mode = self._prefixed("mode_")
        self.rent_paid = self._prefixed("p_")
        self.carried = self._prefixed("k_")
        self.spent = self._prefixed("spent_")

    def _prefixed(self, prefix: str) -> dict[str, int]:
        return {k[len(prefix):]: int(v) for k, v in self.d.items() if k.startswith(prefix) and v}


def is_built(home: dict) -> bool:
    return bool(home.get("built_at")) and home.get("version") == VERSION


def load(prop: dict, months: Iterable[str] = ()) -> Optional[Home]:
    """The home's summaries with these months, or None if they were never built."""
    home = home_ref(prop["id"]).get().to_dict() or {}
    if not is_built(home):
        return None
    rosters = [s.to_dict() or {} for s in db().get_all([roster_ref(prop["id"], k) for k in range(SHARDS)])]
    h = Home(prop, home, rosters)
    load_months(h, months)
    return h


def load_months(h: Home, months: Iterable[str]) -> None:
    want = sorted(set(months) - set(h.months))
    if want:
        # get_all returns documents in any order: match them by id, never by position
        got = {s.id: s.to_dict() or {} for s in db().get_all([month_ref(h.pid, m) for m in want])}
        for m in want:
            h.months[m] = got.get(month_ref(h.pid, m).id, {})


def ensure(prop: dict, months: Iterable[str] = ()) -> Optional[Home]:
    """load(), building the summaries first if this home has none yet. None if that could not be done now
    (the caller then works the figures out from the records, as before)."""
    h = load(prop, months)
    if h is None and rebuild_property(prop, apply=True)["applied"]:
        h = load(prop, months)
    return h


# ---------------------------------------------------------------------------
# rebuilding them from the source records
# ---------------------------------------------------------------------------

def compute(prop: dict) -> dict[str, dict]:
    """Every summary document of one home, worked out from the records: {doc id: fields}. Reads them all."""
    from app.firestore_db.ops import _charge_out

    pid = prop["id"]
    base = {"property_id": pid}
    home: dict = {**base, "company_id": prop.get("company_id"), "life_collected": 0, "life_count": 0, "life_spent": 0,
                  "life_expenses": 0}
    rosters: list[dict] = [{**base, "shard": k} for k in range(SHARDS)]
    months: dict[str, dict] = {}

    def add(m: str, k: str, v: int) -> None:
        d = months.setdefault(m, {**base, "month": m})
        d[k] = d.get(k, 0) + v

    for s in stream_all(db().collection("residents").where("property_id", "==", pid)):
        r = {**(s.to_dict() or {}), "id": s.id}
        rosters[shard(s.id)][f"r_{s.id}"] = entry(r)
    for s in stream_all(db().collection("beds").where("property_id", "==", pid).where("is_active", "==", True)):
        b = s.to_dict() or {}
        if b.get("status") == "OCCUPIED" and b.get("room_id"):
            home[f"occ_{b['room_id']}"] = home.get(f"occ_{b['room_id']}", 0) + 1
    types = {}
    for s in stream_all(db().collection("charges").where("property_id", "==", pid)):
        c = _charge_out({**(s.to_dict() or {}), "id": s.id})
        types[c["id"]] = c.get("invoice_type")
        if c["status"] != "PAID":
            home[f"b_{c['id']}"] = [c.get(k) for k in B_FIELDS]
        if c.get("carried"):
            months.setdefault(c["billing_month"], {**base, "month": c["billing_month"]})[f"k_{c['resident_id']}"] = paise(c["amount"])
        elif c.get("invoice_type") != MOVE_OUT_BALANCE:
            add(c["billing_month"], "charges_billed", paise(c["amount"]))
    for s in stream_all(db().collection("payments").where("property_id", "==", pid).where("status", "==", "SUCCESS")):
        p = {**(s.to_dict() or {}), "id": s.id}
        a, mode = paise(p["amount"]), p.get("method") or "OTHER"
        paid_in = to_local(p.get("paid_at") or p.get("created_at"))[:7]
        for k, v in (("collected", a), (f"mode_{mode}", a), ("payment_count", 1)):
            add(paid_in, k, v)
        if not p.get("paid_at"):  # Finance counts these by when they were made; Home only counts what has a paid time
            add(paid_in, "collected_unstamped", a)
        home["life_collected"] += a
        home["life_count"] += 1
        home[f"life_mode_{mode}"] = home.get(f"life_mode_{mode}", 0) + a
        if p.get("billing_month"):
            if types.get(p.get("charge_id")) != MOVE_OUT_BALANCE:
                add(p["billing_month"], "billed_paid", a)
            if not p.get("charge_id"):
                add(p["billing_month"], f"p_{p['resident_id']}", a)
    for s in stream_all(db().collection("deposit_ledger").where("property_id", "==", pid)):
        e = s.to_dict() or {}
        kind = {"DEPOSIT_RECEIVED": "dep_in", "DEPOSIT_REFUNDED": "dep_out"}.get(e.get("type"))
        if kind:
            add(to_local(e["created_at"])[:7], kind, paise(e["amount"]))
    for s in stream_all(db().collection("expenses").where("property_id", "==", pid)):
        e = s.to_dict() or {}
        home["life_spent"] += int(e.get("amount_paise") or 0)
        home["life_expenses"] += 1
        if (e.get("date") or "")[:7]:
            add(e["date"][:7], f"spent_{e.get('category') or 'OTHER'}", int(e.get("amount_paise") or 0))
    out = {f"home_{pid}": home}
    out.update({f"roster_{pid}_{k}": r for k, r in enumerate(rosters)})
    out.update({f"month_{pid}_{m}": d for m, d in months.items()})
    return out


def _payment_logs(pid: str) -> list[tuple]:
    q = db().collection("payments").where("property_id", "==", pid).where("status", "==", "SUCCESS")
    return [log_write({**(s.to_dict() or {}), "id": s.id}) for s in stream_all(q)]


def _comparable(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in META and v not in (0, None)}


def _differences(stored: dict[str, dict], computed: dict[str, dict]) -> dict[str, list[str]]:
    out = {}
    for doc_id in sorted(set(stored) | set(computed)):
        a, b = _comparable(stored.get(doc_id, {})), _comparable(computed.get(doc_id, {}))
        fields = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        if fields:
            out[doc_id] = fields
    return out


def rebuild_property(prop: dict, apply: bool, tries: int = 3) -> dict:
    """Works one home's summaries out from its records and compares them with what is stored. With `apply`,
    stores them, unless something changed meanwhile on every try. Returns counts and ids only, never names."""
    pid = prop["id"]
    for _ in range(tries):
        gen = (home_ref(pid).get().to_dict() or {}).get("gen", 0)
        computed = compute(prop)
        stored_snaps = list(stream_all(db().collection(COL).where("property_id", "==", pid)))
        stored = {s.id: s.to_dict() or {} for s in stored_snaps}
        was_built = is_built(stored.get(f"home_{pid}", {}))
        diff = _differences(stored, computed)
        report = {"property_id": pid, "had_summaries": was_built, "mismatched_documents": len(diff),
                  "mismatched_fields": sum(len(v) for v in diff.values()), "mismatches": diff, "applied": False}
        if not apply:
            return report
        logs = [(ref, doc) for _, ref, doc in _payment_logs(pid)]
        logs = [(ref, doc) for ref, doc in logs if (ref.get().to_dict() or None) != doc]  # only missing or different ones
        stale = [s.reference for s in stored_snaps if s.id not in computed]
        if was_built and not diff and not stale and not logs:
            return report  # already right: a second run writes nothing

        def body(txn):
            if (home_ref(pid).get(transaction=txn).to_dict() or {}).get("gen", 0) != gen:
                return False
            for doc_id, fields in computed.items():
                if doc_id != f"home_{pid}":
                    txn.set(db().collection(COL).document(doc_id), fields)
            for ref in stale:
                txn.delete(ref)
            txn.set(home_ref(pid), {**computed[f"home_{pid}"], "gen": gen, "version": VERSION,
                                    "built_at": datetime.now(timezone.utc).isoformat()})
            return True

        for i in range(0, len(logs), 400):  # same ids every time, so writing them again changes nothing
            batch = db().batch()
            for ref, doc in logs[i:i + 400]:
                batch.set(ref, doc)
            batch.commit()
        if run_transaction(body):
            report["applied"] = True
            return report
    logger.warning(f"[summaries] home {pid} kept changing while being rebuilt; its screens are worked out from the records")
    return report


def rebuild_summaries(company_id: str, apply: bool = False) -> dict:
    """Every home of a company (switched-off ones too): rebuilds (apply=True) or only checks (dry run) its
    summary documents. Report: counts and ids only."""
    props = [{**(s.to_dict() or {}), "id": s.id} for s in db().collection("properties").where("company_id", "==", company_id).stream()]
    homes = [rebuild_property(p, apply) for p in props]
    return {"company_id": company_id, "apply": apply, "homes": len(homes),
            "homes_without_summaries": sum(1 for h in homes if not h["had_summaries"]),
            "homes_mismatched": sum(1 for h in homes if h["mismatched_documents"]),
            "mismatched_fields": sum(h["mismatched_fields"] for h in homes),
            "applied": sum(1 for h in homes if h["applied"]), "details": homes}


# ---------------------------------------------------------------------------
# list cursors
# ---------------------------------------------------------------------------

def encode_cursor(*parts: str) -> str:
    return base64.urlsafe_b64encode("\x1f".join(parts).encode()).decode().rstrip("=")


def decode_cursor(cursor: Optional[str]) -> Optional[list[str]]:
    if not cursor:
        return None
    try:
        return base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode().split("\x1f")
    except (ValueError, UnicodeDecodeError):
        return None


def newest_first(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda d: (d.get("created_at") or "", d["id"]), reverse=True)


def page_of(items: list[dict], limit: int, *, after: Optional[str] = None, page: int = 1) -> tuple[list[dict], Optional[str]]:
    """One page of a list already sorted newest_first(): the one after the cursor (else page number `page`),
    and the cursor of the next page (None on the last one)."""
    if (at := decode_cursor(after)) and len(at) == 2:
        items = [d for d in items if (d.get("created_at") or "", d["id"]) < (at[0], at[1])]
        start = 0
    else:
        start = (page - 1) * limit
    rows = items[start:start + limit]
    more = len(items) > start + limit
    return rows, (encode_cursor(rows[-1].get("created_at") or "", rows[-1]["id"]) if more and rows else None)


def matches(r: dict, q: Optional[str]) -> bool:
    """The residents search: name, phone or room, in any home size."""
    t = (q or "").strip().lower()
    if not t:
        return True
    return t in (r.get("full_name") or "").lower() or t in (r.get("phone") or "") or t in str(r.get("room_number") or "").lower()


def this_and(months: int, last: Optional[str] = None) -> list[str]:
    """The `months` months up to `last` (default: this month), oldest first."""
    from app.firestore_db.ops import _shift

    last = last or this_month()
    return [_shift(last, -i) for i in range(months - 1, -1, -1)]
