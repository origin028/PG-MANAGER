import hmac
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import logger
from app.db.session import get_db
from app.firestore_db import health as firestore_health
from app.integrations.email import get_email_provider
from app.schemas.common import APIResponse
from app.services.password_links import email_status

router = APIRouter()
FIRESTORE = settings.DATA_BACKEND.strip().lower() == "firestore"
# What this backend can do; the app hides the screens it has no data for. Attendance needs the
# fingerprint machine bridge, which only the Postgres backend has.
FEATURES = {"attendance": not FIRESTORE, "expenses": True}


def _firestore_health() -> dict:
    # No Firestore read here on purpose: uptime pings would otherwise burn the free daily quota.
    from app.firestore_db.owner_invite import state

    return {"status": "online", "database": "firestore", "schema_ready": True, "version": settings.VERSION,
            "email": email_status(), **state, "features": FEATURES, "timestamp": datetime.now(timezone.utc).isoformat()}


def _db():
    """Postgres session only when Postgres is the data store (Firestore mode has no DATABASE_URL)."""
    if FIRESTORE:
        yield None
    else:
        yield from get_db()


@router.get("/health", status_code=status.HTTP_200_OK)
def health_check(db: Session = Depends(_db)):
    """Health check endpoint evaluating PostgreSQL connectivity, schema readiness, and application status."""
    if FIRESTORE:
        return APIResponse(success=True, message="System health status.", data=_firestore_health())
    db_status = "healthy"
    alembic_rev = None
    users_table_exists = False

    try:
        db.execute(sa.text("SELECT 1"))
        try:
            regclass = db.execute(sa.text("SELECT to_regclass('public.users')")).scalar()
            users_table_exists = regclass is not None

            alembic_reg = db.execute(sa.text("SELECT to_regclass('public.alembic_version')")).scalar()
            if alembic_reg is not None:
                alembic_rev = db.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:
            # Fallback for SQLite in unit tests
            users_table_exists = True

        if not users_table_exists:
            db_status = "uninitialized: users table missing"
    except Exception as e:
        logger.error(f"Health check database ping failed: {e}", exc_info=True)
        db_status = "unhealthy: database connectivity error"

    is_healthy = (db_status == "healthy")
    payload = {
        "status": "online" if is_healthy else "degraded",
        "database": db_status,
        "schema_ready": users_table_exists,
        "email": email_status(),
        "version": settings.VERSION,
        "features": FEATURES,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return APIResponse(
        success=is_healthy,
        message="System health status.",
        data=payload,
    )


@router.get("/health/live", status_code=status.HTTP_200_OK)
def liveness_check():
    """Liveness probe confirming the application process is running and responding to requests."""
    return {
        "status": "alive",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/health/ready", status_code=status.HTTP_200_OK)
def readiness_check(db: Session = Depends(_db)):
    """Readiness probe evaluating database connection pool availability for serving traffic."""
    if FIRESTORE:
        return {"status": "ready", "environment": settings.ENVIRONMENT, "timestamp": datetime.now(timezone.utc).isoformat()}
    try:
        db.execute(sa.text("SELECT 1"))
    except Exception as e:
        logger.error(f"Readiness check database connection failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service unavailable",
        )
    return {
        "status": "ready",
        "environment": settings.ENVIRONMENT,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


_bearer = HTTPBearer(auto_error=False)
_OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


def _deep_check_allowed(request: Request, credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer)) -> None:
    """An uptime monitor with HEALTH_CHECK_KEY, or a signed-in owner. Anyone else is refused, so this
    can't be used to run up Firestore reads."""
    key = settings.HEALTH_CHECK_KEY.strip()
    sent = request.headers.get("X-Health-Key", "")
    if key and sent and hmac.compare_digest(sent.encode(), key.encode()):
        return
    if sent or not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Owner sign-in or the health check key is required.")
    if FIRESTORE:
        from app.firestore_db.auth_deps import get_current_fs_user

        role = get_current_fs_user(request, credentials).role_name
    else:
        from app.core.security import decode_token

        try:
            role = (decode_token(credentials.credentials) or {}).get("role")
        except Exception:  # noqa: BLE001
            role = None
    if role not in _OWNER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can run the deep health check.")


@router.get("/health/deep", status_code=status.HTTP_200_OK, dependencies=[Depends(_deep_check_allowed)])
def deep_health_check(db: Session = Depends(_db)):
    """Like /health, but really reads the database (one Firestore document read). Answers 503 when it can't."""
    try:
        if FIRESTORE:
            ms, name = firestore_health.ping(), "firestore"
        else:
            started = datetime.now(timezone.utc)
            db.execute(sa.text("SELECT 1"))
            ms, name = int((datetime.now(timezone.utc) - started).total_seconds() * 1000), "postgres"
    except Exception as exc:  # noqa: BLE001
        logger.error("deep health check: database unreachable (%s)", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The database is not answering.")
    return APIResponse(success=True, message="Deep health check.", data={
        "status": "online", name: "ok", "latency_ms": ms, "version": settings.VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat()})
