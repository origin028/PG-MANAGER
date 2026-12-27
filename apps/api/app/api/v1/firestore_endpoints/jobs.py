"""DATA_BACKEND=firestore: daily jobs started over HTTP by Google Cloud Scheduler, which sends the shared secret
JOBS_SECRET in the X-Jobs-Secret header. With JOBS_SECRET empty these endpoints do not exist (404).
The same jobs also run as a command (python -m app.tasks.firestore_jobs); both are safe to run twice."""
import hmac

from fastapi import APIRouter, Header, status

from app.core.config import settings
from app.core.exceptions import NotFoundError, PermissionDeniedError
from app.core.logging import logger
from app.schemas.common import APIResponse

router = APIRouter()


def _check(secret: str) -> None:
    want = settings.JOBS_SECRET or ""
    if not want:
        raise NotFoundError("Not found.")
    if not hmac.compare_digest(secret.encode(), want.encode()):
        raise PermissionDeniedError("Not allowed.")


@router.post("/rent-reminders", status_code=status.HTTP_200_OK)
def run_rent_reminders(x_jobs_secret: str = Header(default="", max_length=512)):
    _check(x_jobs_secret)
    from app.tasks.firestore_jobs import rent_reminders

    result = rent_reminders()
    logger.info(f"[jobs] rent-reminders: {result}")
    return APIResponse(success=True, message=f"Reminders sent to {result['reminded']} residents.", data=result)
