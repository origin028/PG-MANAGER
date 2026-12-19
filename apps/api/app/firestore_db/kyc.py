"""ID photos: reading them from a form, and holding them for a sign-up whose email isn't verified yet."""
import asyncio
import base64
from datetime import date, datetime, timedelta, timezone

from app.core.exceptions import BadRequestError
from app.core.logging import logger
from app.firestore_db.repo import MAX_KYC_DOC_BYTES, db, new_id, now_iso

# The five documents the KYC form asks for; stored under these names, so a resident has at most five.
DOC_TYPES = ("aadhaar_front", "aadhaar_back", "pan_card", "passport", "resident_selfie")
FILE_TYPES = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"%PDF-", "application/pdf"))
PENDING = "pending_registration_photos"
Photos = dict[str, tuple[str, bytes]]


def check_birth_date(value: str) -> None:
    try:
        ok = len(value) == 10 and date(1900, 1, 1) <= date.fromisoformat(value) <= date.today()
    except ValueError:
        ok = False
    if not ok:
        raise BadRequestError("Check the date of birth. It must look like 1999-08-14.")


async def read_photos(form) -> Photos:
    """{doc_type: (content type, bytes)} for every `<doc_type>_file` in the form."""
    photos: Photos = {}
    for key, value in form.items():
        if not (key.endswith("_file") and hasattr(value, "read")):
            continue
        doc_type = key[: -len("_file")]
        if doc_type not in DOC_TYPES:
            raise BadRequestError("Unknown document type.")
        content = await value.read()
        if not content:
            continue
        label = doc_type.replace("_", " ").title()
        if len(content) > MAX_KYC_DOC_BYTES:
            raise BadRequestError(f"{label} photo is too large ({len(content) // 1024} KB). Please retake it at a lower resolution and try again.")
        # The type comes from the file itself, never from the sender: the owner's app opens these.
        kind = next((mime for magic, mime in FILE_TYPES if content.startswith(magic)), None)
        if not kind:
            raise BadRequestError(f"{label} must be a JPG, PNG or PDF file.")
        photos[doc_type] = (kind, content)
    return photos


def hold_photos(photos: Photos) -> str:
    """Keeps a sign-up's photos until the emailed code is entered. Returns the key to collect them with."""
    purge_held_photos()
    key = new_id()
    for doc_type, (content_type, data) in photos.items():
        db().collection(PENDING).document(f"{key}_{doc_type}").set({
            "key": key, "doc_type": doc_type, "content_type": content_type,
            "data_b64": base64.b64encode(data).decode("ascii"), "created_at": now_iso()})
    return key


def take_photos(key: str) -> Photos:
    """The held photos, removed from the holding area."""
    photos: Photos = {}
    for snap in list(db().collection(PENDING).where("key", "==", key).stream()):
        d = snap.to_dict()
        photos[d["doc_type"]] = (d["content_type"], base64.b64decode(d["data_b64"]))
        snap.reference.delete()
    return photos


def purge_held_photos() -> None:
    """Deletes photos of sign-ups that were never finished; their codes last 15 minutes."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    for snap in list(db().collection(PENDING).where("created_at", "<", cutoff).select(["key"]).limit(50).stream()):
        snap.reference.delete()


async def cleanup_loop() -> None:
    from app.firestore_db.complaint_photos import purge_unused

    while True:
        for purge in (purge_held_photos, purge_unused):
            try:
                await asyncio.to_thread(purge)
            except Exception:
                logger.exception("Clearing unfinished sign-ups or unused photos failed; it will run again later.")
        await asyncio.sleep(15 * 60)
