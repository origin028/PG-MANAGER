"""HTTP middleware: request IDs, security headers, request body size cap."""
import re
import time
import uuid

from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings
from app.core.logging import logger

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Resource-Policy": "same-site",
}


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attaches a request id, logs one line per request, and sets security headers."""

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", "")[:64] or uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        response.headers["X-Request-ID"] = request_id
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api"):
            response.headers.setdefault("Cache-Control", "no-store")
            logger.info(
                "request_id=%s ip=%s %s %s -> %s %dms",
                request_id, request.client.host if request.client else "-", request.method, request.url.path, response.status_code, elapsed_ms,
            )
        return response


MB = 1024 * 1024
DEFAULT_MAX_BODY = 1 * MB
# Multipart upload routes only. ID documents: at most 4 photos of 5 MB; single photos: one of 5 MB.
_UPLOAD_LIMITS = (
    (re.compile(r"/(auth/resident/register/otp/request|resident/kyc)/?$"), 21 * MB),
    (re.compile(r"/(resident/complaints/upload-photo|food-menus?/[^/]+/image)/?$"), 6 * MB),
)


def max_body_bytes(path: str, content_type: str) -> int:
    if content_type.strip().lower().startswith("multipart/form-data"):
        for pattern, limit in _UPLOAD_LIMITS:
            if pattern.search(path):
                return limit
    return DEFAULT_MAX_BODY


class BodySizeLimitMiddleware:
    """Refuses oversized request bodies before they are parsed, spooled or held in memory.

    Content-Length is checked up front; the bytes actually received are counted too, because a
    chunked request has no Content-Length.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        limit = max_body_bytes(scope["path"], headers.get(b"content-type", ""))
        message_text = f"This request is too large. The limit here is {limit // MB} MB."

        declared = headers.get(b"content-length", "")
        if declared.isdigit() and int(declared) > limit:
            response = JSONResponse(
                {"success": False, "error": {"code": "PAYLOAD_TOO_LARGE", "message": message_text, "details": None}},
                status_code=413, headers={"Connection": "close"},
            )
            return await response(scope, receive, send)

        received = 0

        async def counted_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(status_code=413, detail=message_text)
            return message

        await self.app(scope, counted_receive, send)
