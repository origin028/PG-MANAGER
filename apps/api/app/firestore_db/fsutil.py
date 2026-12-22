"""Small Firestore building blocks: transactions, complete reads, and newest-first pages.

Queries here only use equality filters plus document-id order. Firestore serves those from its
automatic single-field indexes, so nothing in this backend needs a composite index deployed.
"""
import random
import threading
import time
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterator, Optional, TypeVar
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.exceptions import ConflictError
from app.firestore_db.client import db

from google.api_core import exceptions as _gexc
from google.auth.exceptions import TransportError as _TransportError

T = TypeVar("T")

# Firestore cannot answer right now: the free daily quota is used up, it is down, or it took too long. These say
# nothing about the data, so they must reach the client as a 503 (app/main.py), never be read as "nothing there".
DATABASE_DOWN = (_gexc.ResourceExhausted, _gexc.TooManyRequests, _gexc.ServiceUnavailable, _gexc.DeadlineExceeded,
                 _gexc.InternalServerError, _gexc.BadGateway, _gexc.GatewayTimeout, _gexc.Unknown, _gexc.RetryError,
                 _TransportError)
PAGE = 500
MAX_TRIES = 12
_retry_turn = threading.Lock()


def now_local() -> datetime:
    """The PG's wall clock. Due dates, "this month" and move-in/out days are decided by it, not by UTC."""
    return datetime.now(timezone.utc).astimezone(ZoneInfo(settings.PG_TIMEZONE))


def today_iso() -> str:
    return now_local().date().isoformat()


def this_month() -> str:
    return today_iso()[:7]


def to_local(value: Optional[str]) -> str:
    """A stored timestamp as "YYYY-MM-DDTHH:MM:SS" at the PG. Plain dates are returned as they are."""
    if not value or len(value) <= 10:
        return value or ""
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value[:19]
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(ZoneInfo(settings.PG_TIMEZONE)).isoformat()[:19]


def month_start_utc(month: str) -> str:
    """When a month begins at the PG, in the form timestamps are stored in."""
    return datetime.fromisoformat(f"{month}-01").replace(tzinfo=ZoneInfo(settings.PG_TIMEZONE)).astimezone(timezone.utc).isoformat()


def run_transaction(body: Callable[..., T]) -> T:
    """Runs body(txn) as one transaction. `body` must do all its reads before its writes and have no
    side effects outside the transaction, because it is run again when another request got in first.

    The client library retries without waiting (and not at all when a read is the part that lost), which
    makes requests that arrive together keep colliding: each holds a read lock the others need released, so
    a burst could use up every try. Retries therefore take turns within this server; the random pause does
    the same job between servers."""
    from google.api_core.exceptions import Aborted
    from google.cloud import firestore

    for attempt in range(MAX_TRIES):
        try:
            with _retry_turn if attempt else nullcontext():
                return firestore.transactional(body)(db().transaction(max_attempts=1))
        except (Aborted, ValueError) as exc:
            if not isinstance(exc, Aborted) and not isinstance(exc.__cause__, Aborted):
                raise
        time.sleep(random.uniform(0, min(1.5, 0.05 * 2**attempt)))
    raise ConflictError("Someone else is changing this right now. Please try again.")


REPEAT_SECONDS = 20


def is_repeat(doc: dict, key: Optional[str], **same) -> bool:
    """Is `doc` the result of this very request, sent twice (double tap, or a retry after the reply was lost)?
    Newer apps send a key per form. Older ones do not: for those, an identical entry seconds ago is the repeat."""
    if any(doc.get(k) != v for k, v in same.items()):
        return False
    if key:
        return doc.get("repeat_key") == key
    return (doc.get("created_at") or "") > (datetime.now(timezone.utc) - timedelta(seconds=REPEAT_SECONDS)).isoformat()


def stream_all(query) -> Iterator:
    """Every matching document, fetched page by page. Use this, never limit(), for totals."""
    last = None
    while True:
        q = query.order_by("__name__").limit(PAGE)
        page = list((q.start_after(last) if last is not None else q).stream())
        yield from page
        if len(page) < PAGE:
            return
        last = page[-1]


def count(query, transaction=None) -> int:
    """How many documents match: a count aggregation, billed as one read per 1,000 matches. Falls back to reading
    ids only on an emulator without aggregations; quota and outage errors are raised, never counted as zero."""
    try:
        return int(query.count().get(transaction=transaction)[0][0].value)
    except DATABASE_DOWN:
        raise
    except Exception:  # noqa: BLE001 -- older emulators without aggregation support
        return sum(1 for _ in query.select([]).stream(transaction=transaction))


def newest_first_id() -> str:
    """Document id that sorts newest first, and ahead of the random (uuid4) ids older documents have."""
    return f"-{10**17 - time.time_ns() // 1000:017d}-{uuid.uuid4().hex[:16]}"


def newest(query, limit: int, after: Optional[str] = None) -> list[dict]:
    """The newest `limit` documents, optionally continuing after a previous page's last id.

    Documents with a newest_first_id() cost one read each. Documents from before those ids existed have
    to be read together and sorted, but that set no longer grows and is only touched once the newer
    ones run out."""
    collection = query._parent
    out: list[dict] = []
    if after is None or after.startswith("-"):
        q = query.order_by("__name__")
        if after:
            q = q.start_after({"__name__": collection.document(after)})
        page = [{**(s.to_dict() or {}), "id": s.id} for s in q.limit(limit).stream()]
        out = [d for d in page if d["id"].startswith("-")]
        if len(out) == limit or len(page) == len(out) < limit:
            return out
        after = None
    old = [{**(s.to_dict() or {}), "id": s.id} for s in
           query.order_by("__name__").start_at({"__name__": collection.document("0")}).stream()]
    old.sort(key=lambda d: (d.get("created_at") or "", d["id"]), reverse=True)
    if after:
        old = old[next((i + 1 for i, d in enumerate(old) if d["id"] == after), len(old)):]
    return (out + old)[:limit]
