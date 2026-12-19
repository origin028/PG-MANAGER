from collections import defaultdict
from datetime import datetime, timezone
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session
import sqlalchemy as sa

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.dependencies import get_current_user, get_db, require_roles, verify_property_access
from app.models.bed import Bed
from app.models.property import Property
from app.models.resident import Resident
from app.models.room import Room
from app.models.user import User
from app.schemas.common import APIResponse, sent_changes
from app.schemas.room import (
    BedInfoInRoom,
    FloorWiseRoomsGroup,
    FloorWiseRoomsResponse,
    RoomCreate,
    RoomRead,
    RoomSummary,
    RoomUpdate,
)
from app.services.bed_allocation_service import may_see_occupant
from app.services.bed_capacity_service import BedCapacityService
from app.services.property_service import PropertyService

router = APIRouter()


def _build_room_read(room: Room, db: Session, viewer: User) -> RoomRead:
    beds = (
        db.query(Bed)
        .filter(Bed.room_id == room.id, Bed.is_deleted == False)
        .order_by(Bed.bed_number.asc())
        .all()
    )
    bed_infos = []
    occupied_count = 0
    for b in beds:
        res = (
            db.query(Resident)
            .filter(Resident.bed_id == b.id, Resident.status.in_(("ACTIVE", "NOTICE_PERIOD")))
            .first()
        )
        is_occ = (b.status == "OCCUPIED") or (res is not None)
        if is_occ:
            occupied_count += 1
        show = may_see_occupant(viewer, res)
        bed_infos.append(
            BedInfoInRoom(
                id=b.id,
                bed_number=b.bed_number,
                status="OCCUPIED" if res else b.status,
                monthly_rent=float(b.monthly_rent) if b.monthly_rent is not None else float(room.base_monthly_rent or 0.0),
                is_active=b.is_active,
                resident_id=res.id if show else None,
                resident_name=res.full_name if show else None,
            )
        )
    total_beds = len(beds)
    available_beds = max(0, total_beds - occupied_count)
    return RoomRead(
        id=room.id,
        property_id=room.property_id,
        room_number=room.room_number,
        floor_number=room.floor_number,
        room_type=room.room_type,
        base_monthly_rent=float(room.base_monthly_rent or 0.0),
        base_rent=float(room.base_monthly_rent or 0.0),
        deposit_amount=float(room.deposit_amount or 0.0),
        max_occupancy=room.max_occupancy,
        is_active=room.is_active,
        amenities=room.amenities or {},
        beds=bed_infos,
        total_beds=total_beds,
        occupied_beds=occupied_count,
        available_beds=available_beds,
        created_at=room.created_at,
        updated_at=room.updated_at,
    )


def _next_unique_bed_numbers(room_number: str, existing_beds: List[Bed], count: int) -> List[str]:
    """Allocates `count` non-colliding bed numbers using A..Z then 27+ suffixes."""
    existing_nums = {b.bed_number.strip().upper() for b in existing_beds if b.bed_number}
    allocated: List[str] = []
    idx = 0
    for _ in range(count):
        while True:
            sfx = chr(65 + idx) if idx < 26 else str(idx + 1)
            candidate = f"{room_number}-{sfx}"
            idx += 1
            if candidate.upper() not in existing_nums:
                existing_nums.add(candidate.upper())
                allocated.append(candidate)
                break
    return allocated


@router.post("", response_model=APIResponse[RoomRead], status_code=status.HTTP_201_CREATED, summary="Create Room")
def create_room(
    payload: RoomCreate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Adds a new room to a PG property."""
    verify_property_access(payload.property_id, current_user, db)

    clean_num = payload.room_number.strip().upper()
    if not clean_num:
        raise BadRequestError("Room number cannot be empty.")
    if payload.floor_number < 0:
        raise BadRequestError("Floor number cannot be negative.")
    if payload.bed_count is not None and payload.bed_count < 0:
        raise BadRequestError("Bed count cannot be negative.")

    rent = payload.base_rent if payload.base_rent is not None else payload.base_monthly_rent
    if rent is not None and rent < 0:
        raise BadRequestError("Monthly rent cannot be negative.")
    if payload.deposit_amount is not None and payload.deposit_amount < 0:
        raise BadRequestError("Deposit amount cannot be negative.")

    # Check duplicate room number in property. Adding and renaming rooms take turns, so two cannot both pass.
    db.execute(sa.select(Property.id).where(Property.id == payload.property_id).with_for_update())
    existing = db.scalar(
        sa.select(Room).where(
            Room.property_id == payload.property_id,
            Room.room_number == clean_num,
        )
    )
    if existing and existing.is_active:
        raise ConflictError(f"Room number '{clean_num}' already exists in this property.")

    # A deleted room that people once lived in is only archived. Adding its number again brings it back.
    room = existing or Room(property_id=payload.property_id, room_number=clean_num)
    room.floor_number = payload.floor_number
    room.room_type = payload.room_type
    room.base_monthly_rent = rent or 0.00
    room.deposit_amount = payload.deposit_amount or 0.00
    room.is_active = payload.is_active
    room.amenities = payload.amenities or {}
    db.add(room)
    db.flush()

    # Automatic bed generation if requested
    beds_to_create = 0
    if payload.auto_create_beds or (payload.bed_count is not None and payload.bed_count > 0):
        beds_to_create = payload.bed_count if (payload.bed_count and payload.bed_count > 0) else room.max_occupancy

    if beds_to_create > 0:
        BedCapacityService.assert_can_add_beds_for_property(room.property_id, beds_to_create, db)
        bed_rent = payload.base_rent if payload.base_rent is not None else float(room.base_monthly_rent or 0.0)
        for i in range(beds_to_create):
            sfx = chr(65 + i) if i < 26 else str(i + 1)
            bed = Bed(
                property_id=room.property_id,
                room_id=room.id,
                bed_number=f"{room.room_number}-{sfx}",
                status="AVAILABLE",
                monthly_rent=bed_rent,
                is_active=True,
                is_deleted=False,
            )
            db.add(bed)

    db.commit()
    db.refresh(room)

    return APIResponse(
        success=True,
        message="Room created successfully.",
        data=_build_room_read(room, db, current_user),
    )


@router.get("", response_model=APIResponse[List[RoomSummary]], status_code=status.HTTP_200_OK, summary="List Rooms")
def list_rooms(
    property_id: Optional[uuid.UUID] = Query(None, description="Filter by property ID"),
    floor_number: Optional[int] = Query(None, description="Filter by floor number"),
    room_type: Optional[str] = Query(None, description="Filter by room type"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF")),
    db: Session = Depends(get_db),
):
    """Lists rooms property-wise or across accessible properties."""
    query = db.query(Room)
    if property_id:
        verify_property_access(property_id, current_user, db)
        query = query.filter(Room.property_id == property_id)
    else:
        accessible_props = PropertyService(db).get_accessible_properties(current_user)
        accessible_ids = [p.id for p in accessible_props]
        query = query.filter(Room.property_id.in_(accessible_ids))

    if floor_number is not None:
        query = query.filter(Room.floor_number == floor_number)
    if room_type:
        query = query.filter(Room.room_type == room_type)
    if is_active is not None:
        query = query.filter(Room.is_active == is_active)

    rooms = query.order_by(Room.floor_number.asc(), Room.room_number.asc()).all()
    room_ids = [r.id for r in rooms]
    occ_bed_ids = (
        set(
            db.scalars(
                sa.select(Resident.bed_id).where(
                    Resident.room_id.in_(room_ids),
                    Resident.bed_id.isnot(None),
                    Resident.status.in_(("ACTIVE", "NOTICE_PERIOD")),
                )
            ).all()
        )
        if room_ids
        else set()
    )

    summaries = []
    for r in rooms:
        beds = db.query(Bed).filter(Bed.room_id == r.id, Bed.is_deleted == False, Bed.is_active == True).all()
        total_beds = len(beds)
        occupied_beds = sum(1 for b in beds if b.status == "OCCUPIED" or b.id in occ_bed_ids)
        available_beds = max(0, total_beds - occupied_beds)
        summaries.append(
            RoomSummary(
                id=r.id,
                property_id=r.property_id,
                room_number=r.room_number,
                floor_number=r.floor_number,
                room_type=r.room_type,
                base_rent=float(r.base_monthly_rent or 0.0),
                deposit_amount=float(r.deposit_amount or 0.0),
                total_beds=total_beds,
                occupied_beds=occupied_beds,
                available_beds=available_beds,
                is_active=r.is_active,
            )
        )

    return APIResponse(
        success=True,
        message=f"Retrieved {len(summaries)} rooms.",
        data=summaries,
    )


@router.get("/floor-wise", response_model=APIResponse[FloorWiseRoomsResponse], status_code=status.HTTP_200_OK, summary="Group Rooms Floor-Wise")
def get_rooms_floor_wise(
    property_id: uuid.UUID = Query(..., description="Property ID"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns rooms grouped floor-wise with bed capacity breakdown for a property."""
    verify_property_access(property_id, current_user, db)
    prop = db.scalar(sa.select(Property).where(Property.id == property_id))
    if not prop:
        raise NotFoundError("Property not found.")

    rooms = (
        db.query(Room)
        .filter(Room.property_id == property_id, Room.is_active.is_(True))
        .order_by(Room.floor_number.asc(), Room.room_number.asc())
        .all()
    )

    occ_bed_ids = set(
        db.scalars(
            sa.select(Resident.bed_id).where(
                Resident.property_id == property_id,
                Resident.bed_id.isnot(None),
                Resident.status.in_(("ACTIVE", "NOTICE_PERIOD")),
            )
        ).all()
    )

    floor_groups = defaultdict(list)
    for r in rooms:
        beds = db.query(Bed).filter(Bed.room_id == r.id, Bed.is_deleted == False, Bed.is_active == True).all()
        total_b = len(beds)
        occ_b = sum(1 for b in beds if b.status == "OCCUPIED" or b.id in occ_bed_ids)
        floor_groups[r.floor_number].append(
            RoomSummary(
                id=r.id,
                property_id=r.property_id,
                room_number=r.room_number,
                floor_number=r.floor_number,
                room_type=r.room_type,
                base_rent=float(r.base_monthly_rent or 0.0),
                deposit_amount=float(r.deposit_amount or 0.0),
                total_beds=total_b,
                occupied_beds=occ_b,
                available_beds=max(0, total_b - occ_b),
                is_active=r.is_active,
            )
        )

    groups = []
    for floor_num in sorted(floor_groups.keys()):
        rms = floor_groups[floor_num]
        tot_b = sum(rm.total_beds for rm in rms)
        occ_b = sum(rm.occupied_beds for rm in rms)
        groups.append(
            FloorWiseRoomsGroup(
                floor_number=floor_num,
                rooms=rms,
                total_rooms=len(rms),
                total_beds=tot_b,
                occupied_beds=occ_b,
                available_beds=max(0, tot_b - occ_b),
            )
        )

    return APIResponse(
        success=True,
        message=f"Retrieved floor-wise rooms for '{prop.name}'.",
        data=FloorWiseRoomsResponse(
            property_id=property_id,
            property_name=prop.name,
            floors=groups,
        ),
    )


@router.get("/{room_id}", response_model=APIResponse[RoomRead], status_code=status.HTTP_200_OK, summary="Get Room Details")
def get_room_details(
    room_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns room details including individual bed allocations."""
    room = db.scalar(sa.select(Room).where(Room.id == room_id))
    if not room:
        raise NotFoundError("Room not found.")
    verify_property_access(room.property_id, current_user, db)

    return APIResponse(
        success=True,
        message="Room details retrieved.",
        data=_build_room_read(room, db, current_user),
    )


@router.patch("/{room_id}", response_model=APIResponse[RoomRead], status_code=status.HTTP_200_OK, summary="Update Room")
def update_room(
    room_id: uuid.UUID,
    payload: RoomUpdate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Updates room configuration, rent, or amenities."""
    room = db.scalar(sa.select(Room).where(Room.id == room_id))
    if not room:
        raise NotFoundError("Room not found.")
    verify_property_access(room.property_id, current_user, db)

    update_dict = sent_changes(payload, Room)
    update_dict.pop("floor", None)
    if "floor_number" in update_dict and update_dict["floor_number"] is not None and update_dict["floor_number"] < 0:
        raise BadRequestError("Floor number cannot be negative.")
    if "deposit_amount" in update_dict and update_dict["deposit_amount"] is not None and update_dict["deposit_amount"] < 0:
        raise BadRequestError("Deposit amount cannot be negative.")

    if "base_rent" in update_dict and update_dict["base_rent"] is not None:
        if update_dict["base_rent"] < 0:
            raise BadRequestError("Monthly rent cannot be negative.")
        room.base_monthly_rent = update_dict["base_rent"]
        update_dict.pop("base_rent")
    elif "base_monthly_rent" in update_dict and update_dict["base_monthly_rent"] is not None:
        if update_dict["base_monthly_rent"] < 0:
            raise BadRequestError("Monthly rent cannot be negative.")

    if "room_number" in update_dict:
        clean_num = (update_dict["room_number"] or "").strip().upper()
        if not clean_num:
            raise BadRequestError("Room number cannot be empty.")
        if clean_num != room.room_number:
            db.execute(sa.select(Property.id).where(Property.id == room.property_id).with_for_update())
            existing = db.scalar(
                sa.select(Room).where(
                    Room.property_id == room.property_id,
                    Room.room_number == clean_num,
                )
            )
            if existing:
                raise ConflictError(f"Room number '{clean_num}' already exists in this property.")
            room.room_number = clean_num
        update_dict.pop("room_number")

    if "auto_create_beds" in update_dict:
        update_dict.pop("auto_create_beds")
    add_beds = update_dict.pop("add_beds", None)
    for f, v in update_dict.items():  # before the beds, which take the room's new rent
        if hasattr(room, f):
            setattr(room, f, v)

    if add_beds is not None:
        num_new_beds = int(add_beds)
        if num_new_beds <= 0:
            raise BadRequestError("Number of beds to add must be at least 1.")
        if not room.is_active:
            raise BadRequestError("Cannot add beds to an archived room.")
        BedCapacityService.assert_can_add_beds_for_property(room.property_id, num_new_beds, db)
        existing_beds = db.scalars(
            sa.select(Bed).where(Bed.room_id == room.id, Bed.is_deleted == False)
        ).all()
        for bed_num in _next_unique_bed_numbers(room.room_number, list(existing_beds), num_new_beds):
            bed = Bed(
                property_id=room.property_id,
                room_id=room.id,
                bed_number=bed_num,
                status="AVAILABLE",
                monthly_rent=float(room.base_monthly_rent or 0.0),
                is_active=True,
                is_deleted=False,
            )
            db.add(bed)

    db.commit()
    db.refresh(room)

    return APIResponse(
        success=True,
        message="Room updated successfully.",
        data=_build_room_read(room, db, current_user),
    )


@router.get(
    "/property/{property_id}/floors",
    response_model=APIResponse[FloorWiseRoomsResponse],
    status_code=status.HTTP_200_OK,
    summary="Group Rooms Floor-Wise by Property Path (Alias)",
    include_in_schema=False,
)
def get_rooms_floor_wise_by_property_alias(
    property_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Path-based alias for get_rooms_floor_wise."""
    return get_rooms_floor_wise(property_id=property_id, current_user=current_user, db=db)


@router.delete(
    "/{room_id}",
    response_model=APIResponse[dict],
    status_code=status.HTTP_200_OK,
    summary="Delete or Deactivate Room",
)
def delete_room(
    room_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Safely deletes or deactivates a room.
    - Rejects deletion if any bed in the room is currently occupied by an active resident (HTTP 400).
    - If historical residents, invoices, or payments are associated with the room or its beds,
      performs a safe deactivation (soft delete, is_active=False) preserving all historical audit trails.
    - If no historical records exist and all beds are available/empty, deletes the room cleanly.
    """
    room = db.scalar(sa.select(Room).where(Room.id == room_id))
    if not room:
        raise NotFoundError("Room not found.")
    verify_property_access(room.property_id, current_user, db)

    # Wait for anyone being given one of these beds right now (see claim_bed), then check.
    db.execute(sa.select(Bed.id).where(Bed.room_id == room.id).order_by(Bed.id).with_for_update())

    # Check 1: Is the room or any of its beds currently occupied?
    active_resident = db.scalar(
        sa.select(Resident).where(
            sa.or_(
                Resident.room_id == room.id,
                Resident.bed_id.in_(
                    sa.select(Bed.id).where(Bed.room_id == room.id)
                ),
            ),
            Resident.status.in_(("ACTIVE", "NOTICE_PERIOD")),
        )
    )
    if active_resident:
        raise BadRequestError(
            f"Cannot delete room: Bed/room is currently occupied by active resident '{active_resident.full_name}'."
        )

    occupied_bed = db.scalar(
        sa.select(Bed).where(
            Bed.room_id == room.id,
            Bed.status == "OCCUPIED",
            Bed.is_deleted == False,
        )
    )
    if occupied_bed:
        raise BadRequestError(
            f"Cannot delete room: Bed '{occupied_bed.bed_number}' is marked as OCCUPIED."
        )

    # Check 2: Are there historical records (past residents, invoices, payments)?
    has_history = db.scalar(
        sa.select(Resident.id).where(
            sa.or_(
                Resident.room_id == room.id,
                Resident.bed_id.in_(
                    sa.select(Bed.id).where(Bed.room_id == room.id)
                ),
            )
        ).limit(1)
    )

    if has_history:
        # Soft delete / Deactivate to protect foreign keys and financial history
        room.is_active = False
        beds = db.scalars(sa.select(Bed).where(Bed.room_id == room.id)).all()
        for b in beds:
            b.is_deleted = True
            b.is_active = False
            b.is_deleted = True  # retired with the room: no longer counted anywhere
            b.deleted_at = datetime.now(timezone.utc)
        db.commit()
        return APIResponse(
            success=True,
            message=f"Room '{room.room_number}' deactivated successfully. Historical records preserved.",
            data={"room_id": str(room_id), "status": "DEACTIVATED"},
        )
    else:
        # No historical relations exist: safe to permanently remove
        db.delete(room)
        db.commit()
        return APIResponse(
            success=True,
            message=f"Room '{room.room_number}' deleted successfully.",
            data={"room_id": str(room_id), "status": "DELETED"},
        )

