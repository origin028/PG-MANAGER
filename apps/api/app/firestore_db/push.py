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


def may_get(user: dict, property_id: Optional[str]) -> bool:
    """Whether this owner or manager may see an alert about this home (None: a company-wide alert), as
    auth_deps.homes_of decides: the owner and managers of every home get all; others only their homes'."""
    if user.get("role_name") not in OWNER_ROLES or not user.get("is_active", True):
        return False
    homes = user.get("property_ids") or []
    return user.get("role_name") == "SUPER_ADMIN" or not homes or (property_id is not None and property_id in homes)


def _owner_tokens(company_id: str, property_id: Optional[str] = None) -> list[tuple]:
    """(reference, token) of the registered phone of every active owner and manager who may see the alert."""
    db = client.db()
    users = [s for s in db.collection("users").where("company_id", "==", company_id).stream()
             if may_get(s.to_dict() or {}, property_id)]
    return [t for u in users for t in _user_tokens(u.id)]


def _user_tokens(user_id: str) -> list[tuple]:
    db = client.db()
    out = []
    for t in db.collection("device_tokens").where("user_id", "==", user_id).stream():
        token = (t.to_dict() or {}).get("device_token") or ""
        if (t.to_dict() or {}).get("is_active", True) and is_expo_token(token):
            out.append((t.reference, token))
    return out


def send_owner_push(company_id: str, title: str, body: str, link: Optional[str], property_id: Optional[str] = None) -> int:
    """Sends now, in this thread. Returns how many phones Expo accepted it for. Never raises."""
    return _send(lambda: _owner_tokens(company_id, property_id), title, body, link)


def send_user_push(user_id: str, title: str, body: str, link: Optional[str]) -> int:
    """One login's phones (a resident's), now, in this thread. Never raises."""
    return _send(lambda: _user_tokens(user_id), title, body, link)


def _send(find, title: str, body: str, link: Optional[str]) -> int:
    try:
        targets = find()
        if not targets:
            return 0
        messages = [{"to": tok, "title": title[:200], "body": body[:1000], "data": {"link": link}} for _, tok in targets]
        results = get_push_provider().send_many(messages)
        for (ref, _), err in zip(targets, results):
            if err == DEAD:
                ref.delete()  # the app was removed or the phone signed out elsewhere
        return sum(1 for err in results if err is None)
    except Exception as exc:  # noqa: BLE001 -- a push must never break anything
        logger.warning(f"[push] alert not pushed: {type(exc).__name__}")
        return 0


def push_owners_later(company_id: str, title: str, body: str, link: Optional[str], property_id: Optional[str] = None) -> None:
    """Queues the push and returns at once."""
    try:
        f = _pool.submit(send_owner_push, company_id, title, body, link, property_id)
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
