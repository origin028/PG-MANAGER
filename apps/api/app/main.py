import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import api_router
from app.core import error_reporting
from app.core.config import settings
from app.core.exceptions import ConflictError, PGException
from app.core.http import BodySizeLimitMiddleware, RequestContextMiddleware
from app.core.logging import logger, setup_logging
from app.schemas.common import ErrorDetail, ErrorResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup lifecycle
    setup_logging()
    logger.info(f"Starting {settings.PROJECT_NAME} v{settings.VERSION} [{settings.ENVIRONMENT}]")
    if error_reporting.init():
        logger.info("Crash reporting is on (SENTRY_DSN).")

    if settings.DATA_BACKEND.strip().lower() == "firestore":
        logger.info("DATA_BACKEND=firestore: skipping Postgres connectivity check and role bootstrap.")
    else:
        # 1. Non-destructive database connectivity ping
        try:
            from app.db.session import engine
            import sqlalchemy as sa
            with engine.connect() as conn:
                conn.execute(sa.text("SELECT 1"))
            logger.info("Database connection verified successfully.")
        except Exception as exc:
            logger.error(f"Database connectivity verification check failed: {type(exc).__name__}")
            if settings.is_production:
                raise RuntimeError("Database connectivity check failed on startup.") from exc

        # 2. Idempotent system role bootstrap (schema is migrated by the release step, never at boot)
        try:
            from app.db.session import SessionLocal
            from app.services.role_service import ensure_system_roles_exist

            with SessionLocal() as db:
                ensure_system_roles_exist(db)
            logger.info("System roles verified and active.")
        except Exception as exc:
            logger.error(f"Error ensuring system roles on startup: {exc}", exc_info=True)
            if settings.is_production:
                raise RuntimeError("System role bootstrap failed. Run `alembic upgrade head` first.") from exc

    if settings.DATA_BACKEND.strip().lower() != "firestore":
        from app.tasks.cleanup_jobs import cleanup_loop
    else:
        from app.firestore_db.kyc import cleanup_loop
    background = [asyncio.create_task(cleanup_loop())]

    from app.services.password_links import log_email_setup

    log_email_setup()
    if settings.DATA_BACKEND.strip().lower() == "firestore":
        from app.firestore_db.owner_invite import invite_loop

        background.append(asyncio.create_task(invite_loop()))
    elif settings.OWNER_INVITE_EMAIL.strip():
        logger.warning("OWNER_INVITE_EMAIL is only used with DATA_BACKEND=firestore. Here, run scripts/create_owner.py.")

    yield
    for task in background:
        task.cancel()
    # Shutdown lifecycle
    logger.info("Application shutdown completed.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Unified backend API for the Smart Group PGs Management System (admin web/app and resident web/app). Deployed by Origin.",
    openapi_url="/api/v1/openapi.json" if settings.docs_enabled else None,
    docs_url="/api/v1/docs" if settings.docs_enabled else None,
    redoc_url=None,
    lifespan=lifespan,
)

# Innermost, so a 413 still carries CORS headers, a request id and a log line.
app.add_middleware(BodySizeLimitMiddleware)
# Explicit allow-list only. Never reflect arbitrary origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Property-Id", "X-Request-ID", "Idempotency-Key"],
    expose_headers=["X-Request-ID"],
    max_age=600,
)
app.add_middleware(RequestContextMiddleware)


_HTTP_ERROR_CODES = {
    400: "BAD_REQUEST", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED", 409: "CONFLICT", 413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE", 422: "VALIDATION_ERROR", 429: "RATE_LIMITED",
}


# Global Exception Handlers
@app.exception_handler(PGException)
async def pg_exception_handler(request: Request, exc: PGException):
    res = JSONResponse(
        status_code=exc.status_code,
        content=ErrorResponse(
            success=False,
            error=ErrorDetail(
                code=exc.code,
                message=exc.message,
                details=exc.details,
            ),
        ).model_dump(mode="json"),
    )
    return res


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for err in exc.errors():
        field_loc = " -> ".join(str(loc) for loc in err.get("loc", []))
        errors.append(f"{field_loc}: {err.get('msg')}")
    res = JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=ErrorResponse(
            success=False,
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message="Request payload validation failed.",
                details=errors,
            ),
        ).model_dump(mode="json"),
    )
    return res


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    res = JSONResponse(
        status_code=exc.status_code,
        content=ErrorResponse(
            success=False,
            error=ErrorDetail(
                code=_HTTP_ERROR_CODES.get(exc.status_code, "HTTP_ERROR"),
                message=str(exc.detail),
                details=None,
            ),
        ).model_dump(mode="json"),
    )
    return res


@app.exception_handler(DataError)
async def data_error_handler(request: Request, exc: DataError):
    """The database refused a value: text longer than its column, or a number out of range."""
    logger.warning("rejected value on %s %s: %s", request.method, request.url.path, type(exc.orig).__name__)
    return await pg_exception_handler(request, PGException(
        status.HTTP_422_UNPROCESSABLE_ENTITY, "One of the values is too long or too large. Please shorten it and try again.", "VALIDATION_ERROR"))


@app.exception_handler(IntegrityError)
async def integrity_error_handler(request: Request, exc: IntegrityError):
    """The database refused a row. Endpoints check for duplicates first; this is for two requests at the same moment."""
    logger.warning("conflicting write on %s %s: %s", request.method, request.url.path, type(exc.orig).__name__)
    if getattr(exc.orig, "sqlstate", None) == "23502":  # a required value was missing
        return await pg_exception_handler(request, PGException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "A required value is missing.", "VALIDATION_ERROR"))
    return await pg_exception_handler(request, ConflictError(
        "This was already saved, or it clashes with another record. Refresh and check before trying again."))


DATABASE_BUSY = ("The database is busy or over its daily limit right now, so nothing was shown or changed. "
                 "Please try again in a few minutes.")
DATABASE_RETRY_SECONDS = 60


async def database_unavailable_handler(request: Request, exc: Exception):
    logger.error("request_id=%s database unavailable (%s) on %s %s", getattr(request.state, "request_id", "-"),
                 type(exc).__name__, request.method, request.url.path)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=ErrorResponse(success=False, error=ErrorDetail(
            code="DATABASE_UNAVAILABLE", message=DATABASE_BUSY, details={"retry_after_seconds": DATABASE_RETRY_SECONDS},
        )).model_dump(mode="json"),
        headers={"Retry-After": str(DATABASE_RETRY_SECONDS), "X-Request-ID": getattr(request.state, "request_id", "-")},
    )


from app.firestore_db.fsutil import DATABASE_DOWN  # noqa: E402

for _exc in DATABASE_DOWN:
    app.add_exception_handler(_exc, database_unavailable_handler)


def safe_traceback(exc: BaseException) -> str:
    """The stack (file, line, function) of an error and of what caused it, without any message text."""
    import traceback

    lines, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        lines.append(f"{type(exc).__module__}.{type(exc).__name__}")
        lines += [f"  {f.filename}:{f.lineno} in {f.name}" for f in traceback.extract_tb(exc.__traceback__)]
        exc = exc.__cause__ or exc.__context__
    return "\n".join(lines)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "-")
    # Where it broke and what kind of error, but not the error's message or values: those can hold a
    # resident's phone number, email or ID details, and logs are kept and shared with the host.
    logger.error("request_id=%s unhandled %s on %s %s\n%s", request_id, type(exc).__name__,
                 request.method, request.url.path, safe_traceback(exc))
    error_reporting.capture(exc, request_id)
    res = JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=ErrorResponse(
            success=False,
            error=ErrorDetail(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected server error occurred. Please contact administrator.",
                details=None,
            ),
        ).model_dump(mode="json"),
        # This response skips the request middleware, so add the id here: it is what a resident reads out to support.
        headers={"X-Request-ID": request_id},
    )
    return res


# Root discovery endpoint
@app.get("/", tags=["Root"])
def root():
    payload = {
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "health": "/api/v1/health",
    }
    if settings.docs_enabled:
        payload["docs"] = "/api/v1/docs"
    return payload


# Mount the versioned API router under /api
app.include_router(api_router, prefix="/api")
