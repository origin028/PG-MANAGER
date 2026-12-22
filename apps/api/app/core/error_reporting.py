"""Optional crash reporting (Sentry). Off unless SENTRY_DSN is set AND the sentry-sdk package is
installed; otherwise every call here is a no-op. Nothing personal is sent: no request bodies,
headers, cookies, query strings, user details or local variables, and exception messages are
replaced by the exception type (they can contain phone numbers or emails)."""
from app.core.config import settings
from app.core.logging import logger

_enabled = False


def _scrub(event, _hint):
    event.pop("user", None)
    event.pop("breadcrumbs", None)
    req = event.get("request") or {}
    event["request"] = {k: req[k] for k in ("method",) if k in req}
    for exc in (event.get("exception") or {}).get("values", []):
        exc["value"] = exc.get("type", "error")
        for frame in (exc.get("stacktrace") or {}).get("frames", []):
            frame.pop("vars", None)
    return event


def init() -> bool:
    """Turns reporting on when configured. Returns whether it is on."""
    global _enabled
    _enabled = False
    if not settings.SENTRY_DSN.strip():
        return False
    try:
        import sentry_sdk
    except ImportError:
        logger.warning("SENTRY_DSN is set but sentry-sdk is not installed: crash reporting stays off.")
        return False
    sentry_sdk.init(dsn=settings.SENTRY_DSN.strip(), environment=settings.ENVIRONMENT, release=settings.VERSION,
                    send_default_pii=False, include_local_variables=False, max_breadcrumbs=0,
                    traces_sample_rate=0, before_send=_scrub, default_integrations=False)
    _enabled = True
    return True


def capture(exc: BaseException, request_id: str) -> None:
    """Reports one unhandled error, tagged with the request id. Never raises."""
    if not _enabled:
        return
    try:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("request_id", request_id)
            sentry_sdk.capture_exception(exc)
    except Exception:  # noqa: BLE001 -- reporting must never break the error response
        pass
