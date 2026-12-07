"""DATA_BACKEND=firestore: rooms + their beds, created together (manage/room/new.tsx always sends
auto_create_beds=true with a bed_count derived from the chosen sharing type)."""
from collections import defaultdict
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import BadRequestError, NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")

BED_LETTERS = "ABCDEFGH"


class RoomCreateRequest(BaseModel):
    property_id: str
    room_number: str = Field(min_length=1)
    floor_number: int = 0
    room_type: str = "DOUBLE_SHARING"
    base_monthly_rent: float = Field(gt=0)
    deposit_amount: float = 0
    auto_create_beds: bool = True
    bed_count: int = Field(default=2, ge=1, le=8)


def _own_property(property_id: str, current_user: FSUser) -> dict:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return prop


def _own_room(room_id: str, current_user: FSUser) -> dict:
    room = repo.get_room(room_id)
    if not room:
        raise NotFoundError("Room not found.")
    _own_property(room["property_id"], current_user)
    return room


def _room_out(room: dict, beds: list[dict], residents: Optional[list[dict]] = None) -> dict:
    occupied = sum(1 for b in beds if b.get("status") != "AVAILABLE")
    out = {
        "id": room["id"], "property_id": room.get("property_id"), "room_number": room["room_number"], "floor_number": room.get("floor", 0),
        "room_type": room.get("room_type", "DOUBLE_SHARING"), "base_rent": room.get("base_rent", 0),
        "deposit_amount": room.get("deposit_amount", 0), "total_beds": len(beds), "occupied_beds": occupied,
        "available_beds": len(beds) - occupied, "is_active": room.get("is_active", True),
    }
    if residents is not None:
        by_bed = {r.get("bed_id"): r for r in residents if r.get("bed_id")}
        out["beds"] = [{
            "id": b["id"], "bed_number": b.get("bed_number"), "status": "OCCUPIED" if b["id"] in by_bed else b.get("status"),
            "monthly_rent": b.get("monthly_rent"), "is_active": b.get("is_active", True),
            "resident_id": by_bed[b["id"]]["id"] if b["id"] in by_bed else None,
            "resident_name": by_bed[b["id"]].get("full_name") if b["id"] in by_bed else None,
        } for b in sorted(beds, key=lambda b: str(b.get("bed_number") or ""))]
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_room(payload: RoomCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(payload.property_id, current_user)
    room = repo.create_room(
        property_id=payload.property_id, room_number=payload.room_number.strip(), floor=payload.floor_number,
        room_type=payload.room_type, total_beds=payload.bed_count, base_rent=payload.base_monthly_rent,
        deposit_amount=payload.deposit_amount,
    )
    beds = []
    if payload.auto_create_beds:
        for i in range(payload.bed_count):
            beds.append(repo.create_bed(
                property_id=payload.property_id, room_id=room["id"], room_number=room["room_number"],
                bed_number=BED_LETTERS[i] if i < len(BED_LETTERS) else str(i + 1),
                monthly_rent=payload.base_monthly_rent,
            ))
    return APIResponse(success=True, message="Room created.", data=_room_out(room, beds))


@router.get("/floor-wise", status_code=status.HTTP_200_OK)
def floor_wise(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    rooms = repo.list_rooms(property_id)
    by_floor: dict[int, list[dict]] = defaultdict(list)
    for r in rooms:
        beds = repo.list_beds_by_room(r["id"])
        by_floor[r.get("floor", 0)].append(_room_out(r, beds))
    floors = []
    for floor_number in sorted(by_floor):
        rs = by_floor[floor_number]
        floors.append({
            "floor_number": floor_number, "rooms": rs, "total_rooms": len(rs),
            "total_beds": sum(r["total_beds"] for r in rs), "occupied_beds": sum(r["occupied_beds"] for r in rs),
            "available_beds": sum(r["available_beds"] for r in rs),
        })
    return APIResponse(success=True, message=f"{len(rooms)} rooms.", data={"floors": floors})


@router.get("/{room_id}", status_code=status.HTTP_200_OK)
def get_room(room_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    room = _own_room(room_id, current_user)
    beds = repo.list_beds_by_room(room_id)
    living = [r for st in ("ACTIVE", "NOTICE_PERIOD") for r in repo.list_residents(room["property_id"], status=st, limit=500)
              if r.get("room_id") == room_id]
    return APIResponse(success=True, message="Room.", data=_room_out(room, beds, living))


class RoomUpdateRequest(BaseModel):
    """Used for two unrelated edits from the same screen: room-field changes (room_number,
    floor_number, room_type, base_monthly_rent, deposit_amount) and/or adding more beds
    (add_beds) -- manage/room/[id].tsx calls this PATCH for either case, sometimes both fields
    present, sometimes just add_beds alone."""
    room_number: Optional[str] = None
    floor_number: Optional[int] = None
    room_type: Optional[str] = None
    base_monthly_rent: Optional[float] = Field(default=None, gt=0)
    deposit_amount: Optional[float] = Field(default=None, ge=0)
    add_beds: Optional[int] = Field(default=None, ge=1, le=8)


@router.patch("/{room_id}", status_code=status.HTTP_200_OK)
def update_room(room_id: str, payload: RoomUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    room = _own_room(room_id, current_user)
    patch = {}
    if payload.room_number is not None:
        patch["room_number"] = payload.room_number.strip()
    if payload.floor_number is not None:
        patch["floor"] = payload.floor_number
    if payload.room_type is not None:
        patch["room_type"] = payload.room_type
    if payload.base_monthly_rent is not None:
        patch["base_rent"] = payload.base_monthly_rent
    if payload.deposit_amount is not None:
        patch["deposit_amount"] = payload.deposit_amount
    if patch:
        room = repo.update_room(room_id, patch)
    if payload.add_beds:
        existing = repo.list_beds_by_room(room_id)
        start = len(existing)
        rent = patch.get("base_rent", room.get("base_rent", 0))
        for i in range(payload.add_beds):
            idx = start + i
            letter = BED_LETTERS[idx] if idx < len(BED_LETTERS) else str(idx + 1)
            repo.create_bed(property_id=room["property_id"], room_id=room_id, room_number=room["room_number"],
                             bed_number=letter, monthly_rent=rent)
    beds = repo.list_beds_by_room(room_id)
    return APIResponse(success=True, message="Room updated.", data=_room_out(room, beds))


@router.delete("/{room_id}", status_code=status.HTTP_200_OK)
def delete_room(room_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    room = _own_room(room_id, current_user)
    beds = repo.list_beds_by_room(room_id)
    if any(b.get("status") == "OCCUPIED" for b in beds):
        raise BadRequestError("This room has an active resident. Move them out before deleting it.")
    if repo.room_has_resident_history(room_id):
        repo.archive_room(room_id)
        for b in beds:
            repo.deactivate_bed(b["id"])
        return APIResponse(success=True, message="Room archived.", data={"archived": True, "status": "DEACTIVATED"})
    for b in beds:
        repo.delete_bed(b["id"])
    repo.delete_room_hard(room_id)
    return APIResponse(success=True, message="Room deleted.", data={"archived": False, "status": "DELETED"})
