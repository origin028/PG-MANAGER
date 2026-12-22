"""The deep health check's one Firestore read (GET /api/v1/health/deep). /health itself never reads."""
import time

from app.firestore_db.client import db


def ping() -> int:
    """Reads one (normally missing) document and returns how long that took, in ms. Raises if Firestore is unreachable."""
    started = time.perf_counter()
    db().collection("health_checks").document("ping").get()
    return int((time.perf_counter() - started) * 1000)
