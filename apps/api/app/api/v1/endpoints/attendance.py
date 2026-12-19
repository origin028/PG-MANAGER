"""Fingerprint-machine attendance: device ingestion + owner views."""
import hashlib
import hmac
import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AuthenticationError, BadRequestError, NotFoundError, PermissionDeniedError
from app.core.logging import logger
from app.db.session import get_db
from app.dependencies import require_roles, verify_property_access
from app.models.attendance import AttendanceDeviceKey, AttendanceLog
from app.models.property import Company, Property
from app.models.resident import Resident
from app.models.user import User
from app.schemas.common import APIResponse
from app.services.audit_service import record_audit_log

router = APIRouter()


class Punch(BaseModel):
    device_user_id: str = Field(min_length=1, max_length=64)
    punched_at: datetime
    direction: Optional[str] = Field(default=None, pattern="^(IN|OUT)$")


class PunchBatch(BaseModel):
    property_id: uuid.UUID
    punches: List[Punch] = Field(min_length=1, max_length=500)


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _shared_key_allows(prop: Property, db: Session) -> bool:
    """The old deployment-wide key only works for listed homes/companies, or when there is just one company."""
    allowed = {x.strip().lower() for x in settings.ATTENDANCE_DEVICE_KEY_SCOPE.split(",") if x.strip()}
    if allowed:
        return str(prop.id) in allowed or str(prop.company_id) in allowed
    return db.scalar(sa.select(sa.func.count(Company.id))) == 1


def _authorize_device(key: str, property_id: uuid.UUID, db: Session) -> None:
    if not key:
        raise AuthenticationError("Invalid device key.")
    device = db.scalar(
        sa.select(AttendanceDeviceKey).where(
            AttendanceDeviceKey.key_hash == _hash_key(key), AttendanceDeviceKey.revoked_at.is_(None)
        )
    )
    if device:
        if device.property_id != property_id:
            raise PermissionDeniedError("This device key belongs to a different property.")
        device.last_used_at = datetime.now(timezone.utc)
        return

    configured = settings.ATTENDANCE_DEVICE_KEY
    if not configured or not hmac.compare_digest(key.encode(), configured.encode()):
        raise AuthenticationError("Invalid device key.")
    prop = db.get(Property, property_id)
    if not prop:
        raise NotFoundError("Property not found.")
    if not _shared_key_allows(prop, db):
        logger.warning(
            "Attendance punches refused for property %s: the shared ATTENDANCE_DEVICE_KEY is not allowed for it. "
            "Issue the property its own device key, or add it to ATTENDANCE_DEVICE_KEY_SCOPE.", property_id,
        )
        raise PermissionDeniedError("The shared device key is not allowed for this property. Use the property's own device key.")


@router.post("/punches", status_code=status.HTTP_200_OK)
def ingest_punches(
    payload: PunchBatch,
    x_device_key: str = Header("", alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    """Called by the fingerprint machine / bridge script. Authenticated with that home's device key."""
    _authorize_device(x_device_key, payload.property_id, db)

    residents = {
        r.biometric_id: r.id
        for r in db.scalars(
            sa.select(Resident).where(Resident.property_id == payload.property_id, Resident.biometric_id.is_not(None))
        )
    }
    accepted = duplicates = unmatched = 0
    for punch in sorted(payload.punches, key=lambda p: _utc(p.punched_at)):
        at = _utc(punch.punched_at)
        exists = db.scalar(
            sa.select(AttendanceLog.id).where(
                AttendanceLog.property_id == payload.property_id,
                AttendanceLog.device_user_id == punch.device_user_id,
                AttendanceLog.punched_at == at,
            )
        )
        if exists:
            duplicates += 1
            continue
        direction = punch.direction
        if direction is None:
            # Single-button machines send no direction: alternate IN/OUT per person per day.
            last = db.scalar(
                sa.select(AttendanceLog)
                .where(
                    AttendanceLog.property_id == payload.property_id,
                    AttendanceLog.device_user_id == punch.device_user_id,
                    AttendanceLog.punched_at >= datetime.combine(at.date(), time.min, tzinfo=timezone.utc),
                    AttendanceLog.punched_at < at,
                )
                .order_by(AttendanceLog.punched_at.desc())
            )
            direction = "OUT" if last is not None and last.direction == "IN" else "IN"
        resident_id = residents.get(punch.device_user_id)
        if resident_id is None:
            unmatched += 1
        db.add(
            AttendanceLog(
                property_id=payload.property_id,
                resident_id=resident_id,
                device_user_id=punch.device_user_id,
                punched_at=at,
                direction=direction,
            )
        )
        db.flush()  # session has autoflush off; later punches in this batch must see this one
        accepted += 1
    db.commit()
    return {"success": True, "data": {"accepted": accepted, "duplicates": duplicates, "unmatched": unmatched}}


@router.get("", status_code=status.HTTP_200_OK)
def list_attendance(
    property_id: uuid.UUID,
    day: Optional[date] = Query(None, description="Defaults to today (UTC)"),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Punches for one property and day, plus who is currently in / out."""
    verify_property_access(property_id, current_user, db)
    day = day or datetime.now(timezone.utc).date()
    start = datetime.combine(day, time.min, tzinfo=timezone.utc)
    rows = db.scalars(
        sa.select(AttendanceLog)
        .where(
            AttendanceLog.property_id == property_id,
            AttendanceLog.punched_at >= start,
            AttendanceLog.punched_at < start + timedelta(days=1),
        )
        .order_by(AttendanceLog.punched_at)
    ).all()
    names = {
        r.id: (r.user.full_name if r.user else None)
        for r in db.scalars(sa.select(Resident).where(Resident.property_id == property_id))
    }
    latest = {}
    for row in rows:
        latest[row.device_user_id] = row
    return APIResponse(
        success=True,
        message="Attendance retrieved.",
        data={
            "date": str(day),
            "punches": [
                {
                    "resident_id": str(r.resident_id) if r.resident_id else None,
                    "resident_name": names.get(r.resident_id),
                    "device_user_id": r.device_user_id,
                    "direction": r.direction,
                    "punched_at": r.punched_at.isoformat(),
                }
                for r in rows
            ],
            "currently_in": sum(1 for r in latest.values() if r.direction == "IN"),
            "currently_out": sum(1 for r in latest.values() if r.direction == "OUT"),
        },
    )


class BiometricAssign(BaseModel):
    biometric_id: Optional[str] = Field(default=None, max_length=64)


@router.put("/residents/{resident_id}/biometric-id", status_code=status.HTTP_200_OK)
def assign_biometric_id(
    resident_id: uuid.UUID,
    payload: BiometricAssign,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Links a resident to the user id enrolled on the fingerprint machine."""
    resident = db.get(Resident, resident_id)
    if not resident:
        raise NotFoundError("Resident not found.")
    verify_property_access(resident.property_id, current_user, db)
    bio = (payload.biometric_id or "").strip() or None
    if bio:
        clash = db.scalar(
            sa.select(Resident.id).where(
                Resident.property_id == resident.property_id, Resident.biometric_id == bio, Resident.id != resident.id
            )
        )
        if clash:
            raise BadRequestError("That fingerprint id is already assigned to another resident in this property.")
    resident.biometric_id = bio
    db.commit()
    return APIResponse(success=True, message="Fingerprint id updated.", data={"biometric_id": bio})


# ---------------------------------------------------------------------------
# Device keys: one per fingerprint machine, valid for a single home. The key is
# shown once when it is created; only its hash is stored.
# ---------------------------------------------------------------------------
class DeviceKeyCreate(BaseModel):
    property_id: uuid.UUID
    label: Optional[str] = Field(default=None, max_length=100)


def _device_key_out(k: AttendanceDeviceKey) -> dict:
    return {
        "id": str(k.id),
        "property_id": str(k.property_id),
        "label": k.label,
        "created_at": k.created_at.isoformat() if k.created_at else None,
        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
    }


def _issue_key(property_id: uuid.UUID, label: Optional[str], user: User, db: Session) -> tuple[AttendanceDeviceKey, str]:
    secret = f"pgdk_{secrets.token_urlsafe(32)}"
    record = AttendanceDeviceKey(property_id=property_id, label=label, key_hash=_hash_key(secret), created_by_user_id=user.id)
    db.add(record)
    db.flush()
    return record, secret


def _get_active_key(key_id: uuid.UUID, user: User, db: Session) -> AttendanceDeviceKey:
    record = db.scalar(
        sa.select(AttendanceDeviceKey)
        .where(AttendanceDeviceKey.id == key_id, AttendanceDeviceKey.revoked_at.is_(None))
        .with_for_update()
    )
    if not record:
        raise NotFoundError("Device key not found.")
    verify_property_access(record.property_id, user, db)
    return record


def _audit_key(action: str, record: AttendanceDeviceKey, user: User, db: Session) -> None:
    record_audit_log(
        db=db, action=action, resource_type="attendance_device_key", user_id=user.id, user_email=user.email,
        user_role=user.role.name, company_id=user.company_id, property_id=record.property_id,
        resource_id=str(record.id), details={"label": record.label}, commit=False,
    )


@router.get("/device-keys", status_code=status.HTTP_200_OK)
def list_device_keys(
    property_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Active device keys of one home. The keys themselves cannot be read back."""
    verify_property_access(property_id, current_user, db)
    rows = db.scalars(
        sa.select(AttendanceDeviceKey)
        .where(AttendanceDeviceKey.property_id == property_id, AttendanceDeviceKey.revoked_at.is_(None))
        .order_by(AttendanceDeviceKey.created_at)
    ).all()
    return APIResponse(success=True, message="Device keys.", data=[_device_key_out(k) for k in rows])


@router.post("/device-keys", status_code=status.HTTP_201_CREATED)
def create_device_key(
    payload: DeviceKeyCreate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Issues a key for one home's fingerprint machine. This is the only time the key is shown."""
    verify_property_access(payload.property_id, current_user, db)
    record, secret = _issue_key(payload.property_id, (payload.label or "").strip() or None, current_user, db)
    _audit_key("CREATE_ATTENDANCE_DEVICE_KEY", record, current_user, db)
    db.commit()
    return APIResponse(
        success=True,
        message="Device key created. Copy it now, it will not be shown again.",
        data={**_device_key_out(record), "device_key": secret},
    )


@router.post("/device-keys/{key_id}/rotate", status_code=status.HTTP_200_OK)
def rotate_device_key(
    key_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Replaces a key. The old one stops working immediately."""
    old = _get_active_key(key_id, current_user, db)
    old.revoked_at = datetime.now(timezone.utc)
    record, secret = _issue_key(old.property_id, old.label, current_user, db)
    _audit_key("ROTATE_ATTENDANCE_DEVICE_KEY", record, current_user, db)
    db.commit()
    return APIResponse(
        success=True,
        message="Device key replaced. Copy it now, it will not be shown again.",
        data={**_device_key_out(record), "device_key": secret},
    )


@router.delete("/device-keys/{key_id}", status_code=status.HTTP_200_OK)
def revoke_device_key(
    key_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    record = _get_active_key(key_id, current_user, db)
    record.revoked_at = datetime.now(timezone.utc)
    _audit_key("REVOKE_ATTENDANCE_DEVICE_KEY", record, current_user, db)
    db.commit()
    return APIResponse(success=True, message="Device key revoked.", data={"id": str(key_id)})
