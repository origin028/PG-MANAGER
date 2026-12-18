"""Small Firestore building blocks: transactions, complete reads, and newest-first pages.

Queries here only use equality filters plus document-id order. Firestore serves those from its
automatic single-field indexes, so nothing in this backend needs a composite index deployed.
"""
import time
import uuid
from typing import Callable, Iterator, Optional, TypeVar

from app.firestore_db.client import db

T = TypeVar("T")
PAGE = 500


def run_transaction(body: Callable[..., T]) -> T:
    """Runs body(txn) as one transaction, retried on contention. `body` must do all its reads before
    its writes and have no side effects outside the transaction."""
    from google.cloud import firestore

    return firestore.transactional(body)(db().transaction(max_attempts=10))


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


def newest_first_id() -> str:
    """Document id that sorts newest first, and ahead of the random (uuid4) ids older documents have."""
    return f"-{10**13 - int(time.time() * 1000):013d}-{uuid.uuid4().hex[:16]}"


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
