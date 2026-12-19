"""Photos residents attach to complaints. Like ID photos they live on their own Firestore documents.

Uploading and sending the complaint are two requests. Until the complaint claims it, a photo carries
`unattached_since` and is deleted after UNUSED_HOURS."""
import base64
from datetime import datetime, timedelta, timezone
from typing import Optional

from google.api_core.exceptions import FailedPrecondition, NotFound

from app.core.exceptions import BadRequestError, TooManyRequestsError
from app.firestore_db import repo
from app.firestore_db.client import db

IMAGE_TYPES = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))
DAILY, KEPT = 10, 60  # per resident, as on the Postgres backend
UNUSED_HOURS = 24
UNAVAILABLE = "That photo is no longer available. Please attach it again."


def photo_ref(photo_id: str):
    return db().collection("complaint_photos").document(photo_id)


def save(resident: dict, data: bytes) -> str:
    """Stores a photo for a complaint still to be sent. Returns its id."""
    kind = next((mime for magic, mime in IMAGE_TYPES if data.startswith(magic)), None)  # never from the sender
    if not kind:
        raise BadRequestError("The photo must be a JPG or PNG file.")
    if len(data) > repo.MAX_KYC_DOC_BYTES:
        raise BadRequestError(f"That photo is too large ({len(data) // 1024} KB). Use one under 700 KB.")
    if int(db().collection("complaint_photos").where("resident_id", "==", resident["id"]).count().get()[0][0].value) >= KEPT:
        raise TooManyRequestsError("You have reached the limit for photos. Please send this complaint without one.")
    if repo.count_attempt(f"complaint-photo:{resident['id']}", DAILY, 86400):
        raise TooManyRequestsError("You have added too many photos today. Please send this complaint without one.")
    photo_id = repo.new_id()
    photo_ref(photo_id).set({
        "company_id": resident["company_id"], "resident_id": resident["id"], "complaint_id": None, "content_type": kind,
        "data_b64": base64.b64encode(data).decode("ascii"), "uploaded_at": repo.now_iso(), "unattached_since": repo.now_iso()})
    return photo_id


def plan_attach(txn, photo_id: str, resident_id: str, complaint_id: str) -> tuple:
    """Reads only: checks the photo is this resident's and unused, and returns the write that claims it."""
    from google.cloud.firestore import DELETE_FIELD

    photo = (photo_ref(photo_id).get(transaction=txn).to_dict() if repo._is_doc_id(photo_id) else None) or {}
    if photo.get("resident_id") != resident_id or photo.get("complaint_id"):
        raise BadRequestError(UNAVAILABLE)
    return photo_ref(photo_id), {"complaint_id": complaint_id, "unattached_since": DELETE_FIELD}


def load(complaint: dict) -> Optional[tuple[bytes, str]]:
    photo_id = complaint.get("photo_path")
    photo = photo_ref(photo_id).get().to_dict() if repo._is_doc_id(photo_id) else None
    if not photo or photo.get("complaint_id") != complaint["id"]:
        return None
    return base64.b64decode(photo["data_b64"]), photo["content_type"]


def purge_unused() -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=UNUSED_HOURS)).isoformat()
    for snap in list(db().collection("complaint_photos").where("unattached_since", "<", cutoff).select(["unattached_since"]).limit(50).stream()):
        try:  # unless a complaint claimed it since it was read
            snap.reference.delete(option=db().write_option(last_update_time=snap.update_time))
        except (FailedPrecondition, NotFound):
            pass
