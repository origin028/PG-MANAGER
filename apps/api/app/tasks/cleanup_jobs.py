"""Removes expired sign-ups and unused uploads.

With STORAGE_BACKEND=local the files are on the web service's own disk, which a separate cron
container cannot see, so the API process runs this itself (see ``cleanup_loop`` in main.py).
"""
import asyncio

from app.core.logging import logger
from app.db.session import SessionLocal
from app.services.upload_service import cleanup

INTERVAL_SECONDS = 15 * 60


def cleanup_uploads_job() -> dict:
    with SessionLocal() as db:
        return cleanup(db)


async def cleanup_loop() -> None:
    while True:
        await asyncio.sleep(INTERVAL_SECONDS)
        try:
            result = await asyncio.to_thread(cleanup_uploads_job)
            if result["expired_registrations"] or result["files_deleted"]:
                logger.info("upload cleanup: %s", result)
        except Exception:
            logger.exception("Upload cleanup failed; it will run again later.")
