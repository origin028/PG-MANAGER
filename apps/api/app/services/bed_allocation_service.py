"""The only place that decides whether a resident may be put in a room or bed.

Used by onboarding, sign-up approval, transfers and lead conversion. Callers must already have checked
that the user may act on `property_id`; because a bed has to be in that property, it is also in that company.
Nothing here commits.
"""
import uuid
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models.bed import Bed
from app.models.resident import Resident
from app.models.room import Room
from app.models.user import User

_SEES_OCCUPANTS = ("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER", "STAFF")


def usable_room(db: Session, room_id: uuid.UUID, property_id: uuid.UUID) -> Room:
    """A room in this property that has not been archived."""
    room = db.scalar(sa.select(Room).where(Room.id == room_id).execution_options(populate_existing=True))
    if not room:
        raise NotFoundError("Specified room not found.")
    if room.property_id != property_id:
        raise BadRequestError("Specified room does not belong to this property.")
    if not room.is_active:
        raise ConflictError(f"Room '{room.room_number}' has been archived and cannot be used.")
    return room


def claim_bed(
    db: Session,
    bed_id: uuid.UUID,
    property_id: uuid.UUID,
    room_id: Optional[uuid.UUID] = None,
    resident_id: Optional[uuid.UUID] = None,
) -> Bed:
    """Locks the bed, checks it can be given to a resident of this property, and marks it OCCUPIED.

    `room_id` is the room the caller asked for, if any. `resident_id` is the resident being moved, if they exist.
    The row lock makes competing claims, and deletion of the bed, wait for each other.
    """
    bed = db.scalar(
        sa.select(Bed).where(Bed.id == bed_id).with_for_update().execution_options(populate_existing=True)
    )
    if not bed or bed.is_deleted:
        raise NotFoundError("Specified bed not found.")
    room = db.scalar(sa.select(Room).where(Room.id == bed.room_id).execution_options(populate_existing=True))
    if not room or room.property_id != property_id or (bed.property_id and bed.property_id != property_id):
        raise BadRequestError("Specified bed does not belong to this property.")
    if room_id and room_id != bed.room_id:
        raise BadRequestError("Specified bed does not belong to the selected room.")
    if not bed.is_active or not room.is_active:
        raise ConflictError(f"Bed '{bed.bed_number}' is no longer in use and cannot be assigned.")

    holder = sa.select(Resident.id).where(Resident.bed_id == bed.id)
    if resident_id:
        holder = holder.where(Resident.id != resident_id)
    if bed.status != "AVAILABLE" or db.scalar(holder.limit(1)):
        raise ConflictError(f"Bed '{bed.bed_number}' is already occupied by another active resident or unavailable.")

    bed.status = "OCCUPIED"
    return bed


def release_bed(db: Session, bed_id: uuid.UUID) -> Optional[Bed]:
    """Locks the bed and makes it free again."""
    bed = db.scalar(
        sa.select(Bed).where(Bed.id == bed_id).with_for_update().execution_options(populate_existing=True)
    )
    if bed:
        bed.status = "AVAILABLE"
    return bed


def may_see_occupant(viewer: User, occupant: Optional[Resident]) -> bool:
    """Staff see who is in a bed. A resident sees only that it is taken, or their own name."""
    if occupant is None:
        return False
    return (viewer.role is not None and viewer.role.name in _SEES_OCCUPANTS) or occupant.user_id == viewer.id
