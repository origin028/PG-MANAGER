"""DATA_BACKEND=firestore: owner alerts on the phone. The alert is saved in the inbox first
(ops.notify_owners); the push is then sent from a small background pool, so the request that caused
it neither waits for Expo nor fails when Expo does. Tokens Expo reports as dead are deleted."""
import hashlib
import threading
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Optional

from app.core.logging import logger
from app.firestore_db import client
from app.integrations.push_notifications import DEAD, get_push_provider, is_expo_token

OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="owner-push")
_pending: set[Future] = set()
_lock = threading.Lock()


def token_doc_id(user_id: str, token: str) -> str:
    return hashlib.sha256(f"{user_id}:{token}".encode()).hexdigest()[:40]


def _owner_tokens(company_id: str) -> list[tuple]:
    """(reference, token) of every active owner's and manager's registered phone."""
    db = client.db()
    users = [s for s in db.collection("users").where("company_id", "==", company_id).stream()
             if (s.to_dict() or {}).get("role_name") in OWNER_ROLES and (s.to_dict() or {}).get("is_active", True)]
    out = []
    for u in users:
        for t in db.collection("device_tokens").where("user_id", "==", u.id).stream():
            token = (t.to_dict() or {}).get("device_token") or ""
            if (t.to_dict() or {}).get("is_active", True) and is_expo_token(token):
                out.append((t.reference, token))
    return out


def send_owner_push(company_id: str, title: str, body: str, link: Optional[str]) -> int:
    """Sends now, in this thread. Returns how many phones Expo accepted it for. Never raises."""
    try:
        targets = _owner_tokens(company_id)
        if not targets:
            return 0
        messages = [{"to": tok, "title": title[:200], "body": body[:1000], "data": {"link": link}} for _, tok in targets]
        results = get_push_provider().send_many(messages)
        for (ref, _), err in zip(targets, results):
            if err == DEAD:
                ref.delete()  # the app was removed or the phone signed out elsewhere
        return sum(1 for err in results if err is None)
    except Exception as exc:  # noqa: BLE001 -- a push must never break anything
        logger.warning(f"[push] owner alert not pushed: {type(exc).__name__}")
        return 0


def push_owners_later(company_id: str, title: str, body: str, link: Optional[str]) -> None:
    """Queues the push and returns at once."""
    try:
        f = _pool.submit(send_owner_push, company_id, title, body, link)
        with _lock:
            _pending.add(f)
        f.add_done_callback(lambda done: _forget(done))
    except Exception as exc:  # noqa: BLE001 -- e.g. the pool is shutting down
        logger.warning(f"[push] owner alert not queued: {type(exc).__name__}")


def _forget(f: Future) -> None:
    with _lock:
        _pending.discard(f)


def drain(timeout: float = 10) -> None:
    """Waits for queued pushes (tests and the cron jobs, which exit right after)."""
    with _lock:
        todo = set(_pending)
    wait(todo, timeout=timeout)
