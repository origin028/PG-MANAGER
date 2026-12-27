"""Small in-process sliding-window rate limiter.

Single-instance by design (this deployment runs one API process; 800 residents).
If the API is ever scaled to several instances, swap ``_hits`` for Redis behind the
same ``rate_limit`` dependency without touching any endpoint.
"""
import hashlib
import ipaddress
import threading
import time
from collections import OrderedDict, deque
from typing import Optional

from fastapi import Request

from app.core.config import settings
from app.core.exceptions import PGException

_lock = threading.Lock()


class _Windows:
    """Timestamps per key, bounded in both key size and key count. Callers hold ``_lock``."""

    MAX_KEYS = 50_000
    MAX_KEY_LENGTH = 128
    MAX_EVENTS = 1_000
    SWEEP_SECONDS = 60

    def __init__(self) -> None:
        self._data: "OrderedDict[str, tuple]" = OrderedDict()  # key -> (timestamps, expires_at)
        self._next_sweep = 0.0

    def __len__(self) -> int:
        return len(self._data)

    def clear(self) -> None:
        self._data.clear()
        self._next_sweep = 0.0

    @classmethod
    def _key(cls, key: str) -> str:
        return key if len(key) <= cls.MAX_KEY_LENGTH else hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()

    def events(self, key: str, window: int, now: float) -> deque:
        """Live timestamps for the key. Looking a key up never stores it."""
        key = self._key(key)
        entry = self._data.get(key)
        if not entry:
            return deque()
        q = entry[0]
        while q and now - q[0] > window:
            q.popleft()
        if not q:
            del self._data[key]
        else:
            self._data.move_to_end(key)  # keys still under pressure are evicted last
        return q

    def add(self, key: str, window: int, now: float) -> None:
        q = self.events(key, window, now)
        q.append(now)
        if len(q) > self.MAX_EVENTS:
            q.popleft()
        key = self._key(key)
        self._data[key] = (q, now + window)
        self._data.move_to_end(key)
        if now >= self._next_sweep:
            self._next_sweep = now + self.SWEEP_SECONDS
            for stale in [k for k, (_, expires_at) in self._data.items() if expires_at < now]:
                del self._data[stale]
        while len(self._data) > self.MAX_KEYS:
            self._data.popitem(last=False)

    def pop(self, key: str) -> None:
        self._data.pop(self._key(key), None)


_hits = _Windows()


def reset_rate_limits() -> None:
    with _lock:
        _hits.clear()
        _failures.clear()


def ip_bucket(host: Optional[str]) -> str:
    """Address to count a client under. One IPv6 customer holds a whole /64, so that is one client."""
    if not host:
        return "unknown"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(ip), 64), strict=False))


def client_ip(request: Request) -> str:
    return ip_bucket(request.client.host if request.client else None)


def hit(key: str, limit: int, window_seconds: int) -> int:
    """Records a hit; returns 0 if allowed, otherwise seconds until retry."""
    now = time.monotonic()
    with _lock:
        q = _hits.events(key, window_seconds, now)
        if len(q) >= limit:
            return max(1, int(window_seconds - (now - q[0])))
        _hits.add(key, window_seconds, now)
        return 0


def enforce(key: str, limit: int, window_seconds: int) -> None:
    """Records a hit and raises 429 once the key is over its limit."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    retry_after = hit(key, limit, window_seconds)
    if retry_after:
        raise PGException(
            status_code=429,
            message=f"Too many requests. Try again in {retry_after} seconds.",
            code="RATE_LIMITED",
            details={"retry_after_seconds": retry_after},
        )


def rate_limit(bucket: str, limit: int, window_seconds: int):
    """FastAPI dependency limiting ``limit`` requests per ``window_seconds`` per client IP."""

    def dependency(request: Request) -> None:
        enforce(f"{bucket}:{client_ip(request)}", limit, window_seconds)

    return dependency


# ---- Account lockout (failed credential attempts) ---------------------------
_failures = _Windows()


def lockout_seconds_remaining(key: str, limit: Optional[int] = None) -> int:
    """Seconds until the key may retry, or 0 when not locked. ``limit`` defaults to LOGIN_MAX_ATTEMPTS."""
    window = settings.LOGIN_LOCKOUT_MINUTES * 60
    now = time.monotonic()
    with _lock:
        q = _failures.events(key, window, now)
        if len(q) >= (settings.LOGIN_MAX_ATTEMPTS if limit is None else limit):
            return max(1, int(window - (now - q[0])))
    return 0


def failures_left(key: str, limit: Optional[int] = None) -> int:
    """Wrong tries left before ``key`` is locked."""
    window = settings.LOGIN_LOCKOUT_MINUTES * 60
    with _lock:
        used = len(_failures.events(key, window, time.monotonic()))
    return max(0, (settings.LOGIN_MAX_ATTEMPTS if limit is None else limit) - used)


def record_failure(key: str) -> None:
    with _lock:
        _failures.add(key, settings.LOGIN_LOCKOUT_MINUTES * 60, time.monotonic())


def clear_failures(key: str) -> None:
    with _lock:
        _failures.pop(key)


def clear_account_failures(account_key: str) -> None:
    """After a password reset: forgets wrong guesses from every address ("<account_key>|<address>")."""
    with _lock:
        for key in [k for k in _failures._data if k == account_key or k.startswith(f"{account_key}|")]:
            _failures.pop(key)


# ---- Per-route limits for the auth router -----------------------------------
# (path suffix, limit, window seconds). OTP routes send email, so they are the tightest.
AUTH_LIMITS = [
    # A whole building signs up on one Wi-Fi on move-in day: the per-phone (1 a minute) and per-email
    # (6 an hour) limits stop abuse of one person; this only stops one address flooding.
    ("/otp/request", 30, 300),
    ("/otp/verify", 10, 300),
    ("/resend-otp", 5, 300),
    ("/login/verify", 10, 300),
    ("/register/verify", 10, 300),
    ("/change-password/request-otp", 5, 300),
    ("/change-password/verify-otp", 10, 300),
    ("/change-password/reset-with-otp", 10, 300),
    ("/password-link/request", 5, 300),
    ("/password-link/check", 20, 300),
    ("/password-link/set", 10, 300),
    ("/admin/register", 5, 3600),
    ("/resident/register", 10, 3600),
    ("/admin/login", 10, 60),
    ("/login", 10, 60),
]
# Refresh is limited per session instead (see throttle_refresh): a filled per-IP bucket would sign
# out everyone else behind the same router.
REFRESH_LIMIT = (30, 60)


def throttle_refresh(session_key: Optional[str], request: Request) -> None:
    """Limits a genuine token by its own session, and junk tokens by address."""
    who = f"s:{session_key}" if session_key else f"ip:{client_ip(request)}"
    enforce(f"auth/refresh:{who}", *REFRESH_LIMIT)


def auth_throttle(request: Request) -> None:
    """Router-level dependency applying the strictest matching limit for the auth path."""
    path = request.url.path.rstrip("/")
    for suffix, limit, window in AUTH_LIMITS:
        if path.endswith(suffix):
            enforce(f"auth{suffix}:{client_ip(request)}", limit, window)
            return
