"""Life cycle of stored files: who a file belongs to, how many one person may keep, and when it goes.

Deleting a file cannot be undone, so every deletion goes through ``_delete_if_unused``, which first
searches the whole database for the file's random name. If that search fails, nothing is deleted.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, TooManyRequestsError
from app.core.logging import logger
from app.models.pending_registration import PendingResidentRegistration
from app.models.stored_upload import StoredUpload
from app.services.file_service import FileService, is_stored_key

REGISTRATION, KYC, COMPLAINT_PHOTO, MENU_PHOTO = "REGISTRATION", "KYC", "COMPLAINT_PHOTO", "MENU_PHOTO"
PAYMENT_PROOF = "PAYMENT_PROOF"

DAILY_FILES = {KYC: 20, COMPLAINT_PHOTO: 10, PAYMENT_PROOF: 10}  # per person per 24 hours; a KYC submission is up to 4 files
MAX_KEPT_FILES = {COMPLAINT_PHOTO: 60}  # per person, in total
# Files of sign-ups nobody has confirmed yet, all together: strangers can never fill the disk.
REGISTRATION_BYTES = 1024 * 1024 * 1024

UNUSED_GRACE = timedelta(hours=24)
EXPIRED_GRACE = timedelta(minutes=5)
KEEP_RECORD = timedelta(days=7)
_BATCH = 50

KYC_PATH_FIELDS = ("aadhaar_front_path", "aadhaar_back_path", "pan_card_path", "passport_path", "resident_selfie_path")
_NAME = re.compile(r"[0-9a-f]{32}(?=\.)")
# Column types that cannot hold a file name. Everything else, known or not, is searched.
_NOT_TEXT = (sa.Integer, sa.Numeric, sa.Boolean, sa.Date, sa.DateTime, sa.Time, sa.Interval, sa.Uuid, sa.LargeBinary)


def _check_quota(db: Session, purpose: str, owner_user_id: Optional[uuid.UUID], adding: int, new_bytes: int) -> None:
    if purpose == REGISTRATION:
        used = db.scalar(sa.select(sa.func.coalesce(sa.func.sum(StoredUpload.size_bytes), 0)).where(
            StoredUpload.purpose == REGISTRATION, StoredUpload.deleted_at.is_(None))) or 0
        if used + new_bytes > REGISTRATION_BYTES:
            logger.error("Unconfirmed sign-up files reached their storage limit (%d bytes).", used)
            raise TooManyRequestsError("Too many sign-ups are being processed right now. Please try again in an hour, "
                                       "or sign up now and add your ID photos later.")
        return
    mine = sa.select(sa.func.count()).select_from(StoredUpload).where(
        StoredUpload.owner_user_id == owner_user_id, StoredUpload.purpose == purpose)
    daily, kept = DAILY_FILES.get(purpose), MAX_KEPT_FILES.get(purpose)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    if daily and (db.scalar(mine.where(StoredUpload.created_at >= since)) or 0) + adding > daily:
        raise TooManyRequestsError("You have uploaded too many files today. Please try again tomorrow.")
    if kept and (db.scalar(mine.where(StoredUpload.deleted_at.is_(None))) or 0) + adding > kept:
        raise TooManyRequestsError("You have reached the limit for uploaded photos. Please contact your PG.")


def store(db: Session, files: Dict[str, Any], purpose: str, owner_user_id: Optional[uuid.UUID] = None) -> Dict[str, str]:
    """Checks every file first, then stores them all or none. Returns field name -> storage key.

    Commits, so call it before changing anything else in the session.
    """
    checked = {field: FileService.read_upload(upload, field) for field, upload in files.items()}
    if not checked:
        return {}
    _check_quota(db, purpose, owner_user_id, len(checked), sum(len(c) for c, _ in checked.values()))
    keys = {field: FileService.new_key(ext) for field, (_, ext) in checked.items()}
    db.add_all(StoredUpload(storage_key=keys[f], purpose=purpose, size_bytes=len(c), owner_user_id=owner_user_id)
               for f, (c, _) in checked.items())
    db.commit()
    try:
        for field, (content, _) in checked.items():
            FileService.save(keys[field], content)
    except Exception:
        discard(db, keys.values())
        raise
    return keys


def claim_photo(db: Session, key: Optional[str], owner_user_id: uuid.UUID) -> Optional[str]:
    """A photo may only be attached by the person who uploaded it, while the file still exists."""
    if not key:
        return None
    row = db.scalar(sa.select(StoredUpload).where(StoredUpload.storage_key == key).with_for_update())
    if not row or row.owner_user_id != owner_user_id or row.purpose != COMPLAINT_PHOTO or row.deleted_at:
        raise BadRequestError("That photo is no longer available. Please attach it again.")
    return key


def confirm_registration(db: Session, keys: Iterable[str], owner_user_id: uuid.UUID) -> None:
    """The sign-up is confirmed: its files now belong to the new resident. Does not commit."""
    db.execute(sa.update(StoredUpload).where(StoredUpload.storage_key.in_(list(keys)))
               .values(purpose=KYC, owner_user_id=owner_user_id))


def _names_in_use(db: Session, names: Set[str]) -> Set[str]:
    """Which of these random file names appear anywhere in the database (any table, any text or JSON column)."""
    inspector = sa.inspect(db.connection())
    found: Set[str] = set()
    for table_name in inspector.get_table_names():
        if table_name == StoredUpload.__tablename__:
            continue
        columns = [c["name"] for c in inspector.get_columns(table_name) if not isinstance(c["type"], _NOT_TEXT)]
        if not columns:
            continue
        table = sa.table(table_name, *(sa.column(c) for c in columns))
        text = sa.literal("")
        for c in table.c:
            text = text + sa.literal(" ") + sa.func.coalesce(sa.cast(c, sa.Text), "")
        for value in db.scalars(sa.select(text).select_from(table).where(sa.or_(*(text.contains(n) for n in names)))):
            found |= names & set(_NAME.findall(value))
    return found


def _delete_if_unused(db: Session, keys: List[str]) -> int:
    """Deletes the files nothing refers to and marks their rows. Does not commit."""
    by_name = {_NAME.search(k).group(): k for k in keys if is_stored_key(k)}
    if not by_name:
        return 0
    deleted = 0
    for name in set(by_name) - _names_in_use(db, set(by_name)):
        key = by_name[name]
        try:
            FileService.delete(key)
        except Exception:
            logger.exception("Could not delete a stored file; the next cleanup will try again.")
            continue
        db.execute(sa.update(StoredUpload).where(StoredUpload.storage_key == key).values(deleted_at=datetime.now(timezone.utc)))
        deleted += 1
    return deleted


def discard(db: Session, keys: Iterable[Optional[str]]) -> None:
    """Lets go of files this request stored or replaced. Call after commit or rollback. Never raises:
    anything left over is picked up by ``cleanup``."""
    try:
        if _delete_if_unused(db, [k for k in keys if k]):
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not discard stored files.")


def cleanup(db: Session, now: Optional[datetime] = None) -> dict:
    """Removes expired sign-ups with their files, then files that were stored but never used."""
    now = now or datetime.now(timezone.utc)
    expired = db.scalars(sa.select(PendingResidentRegistration).where(
        PendingResidentRegistration.expires_at < now - EXPIRED_GRACE).with_for_update(skip_locked=True)).all()
    keys = [(p.registration_data or {}).get(f) for p in expired for f in KYC_PATH_FIELDS]
    for p in expired:
        db.delete(p)
    db.commit()
    removed = 0
    keys = [k for k in keys if k]
    for i in range(0, len(keys), _BATCH):
        removed += _delete_if_unused(db, keys[i:i + _BATCH])
        db.commit()

    # Rows stay locked while their names are looked up, so claim_photo cannot attach one meanwhile.
    last_id = None
    while True:
        query = sa.select(StoredUpload).where(StoredUpload.deleted_at.is_(None), StoredUpload.created_at < now - UNUSED_GRACE)
        if last_id is not None:
            query = query.where(StoredUpload.id > last_id)
        rows = db.scalars(query.order_by(StoredUpload.id).limit(_BATCH).with_for_update(skip_locked=True)).all()
        if not rows:
            break
        last_id = rows[-1].id
        removed += _delete_if_unused(db, [r.storage_key for r in rows])
        db.commit()
    db.execute(sa.delete(StoredUpload).where(StoredUpload.deleted_at < now - KEEP_RECORD))
    db.commit()
    return {"status": "SUCCESS", "expired_registrations": len(expired), "files_deleted": removed}
