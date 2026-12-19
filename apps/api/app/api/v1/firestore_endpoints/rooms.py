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


class RoomCreateRequest(BaseModel):
    property_id: str
    room_number: str = Field(min_length=1)
    floor_number: int = Field(default=0, ge=0)
    room_type: str = "DOUBLE_SHARING"
    base_monthly_rent: float = Field(gt=0, le=99_999_999, allow_inf_nan=False)
    deposit_amount: float = Field(default=0, ge=0, le=99_999_999, allow_inf_nan=False)
    auto_create_beds: bool = True
    bed_count: int = Field(default=2, ge=1, le=8)


def _room_number(raw: str) -> str:
    number = " ".join(raw.split())
    if not 1 <= len(number) <= 50:
        raise BadRequestError("Enter a room number of up to 50 characters.")
    return number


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
    taken = {r.get("bed_id") for r in residents or []}
    occupied = sum(1 for b in beds if b.get("status") != "AVAILABLE" or b["id"] in taken)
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
        } for b in beds]
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_room(payload: RoomCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(payload.property_id, current_user)
    room = {
        "id": repo.new_id(), "property_id": payload.property_id, "room_number": _room_number(payload.room_number), "floor": payload.floor_number,
        "room_type": payload.room_type, "total_beds": payload.bed_count, "base_rent": payload.base_monthly_rent,
        "deposit_amount": payload.deposit_amount, "is_active": True,
    }
    repo.save_room(current_user.company_id, room, add_beds=payload.bed_count if payload.auto_create_beds else 0, new_room=True)
    beds = repo.list_beds_by_room(room["id"])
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
    living = repo.list_residents_in_room(room_id)
    return APIResponse(success=True, message="Room.", data=_room_out(room, beds, living))


class RoomUpdateRequest(BaseModel):
    """Used for two unrelated edits from the same screen: room-field changes (room_number,
    floor_number, room_type, base_monthly_rent, deposit_amount) and/or adding more beds
    (add_beds) -- manage/room/[id].tsx calls this PATCH for either case, sometimes both fields
    present, sometimes just add_beds alone."""
    room_number: Optional[str] = None
    floor_number: Optional[int] = Field(default=None, ge=0)
    room_type: Optional[str] = None
    base_monthly_rent: Optional[float] = Field(default=None, gt=0, le=99_999_999, allow_inf_nan=False)
    deposit_amount: Optional[float] = Field(default=None, ge=0, le=99_999_999, allow_inf_nan=False)
    add_beds: Optional[int] = Field(default=None, ge=1, le=9)  # the app's box takes one digit


@router.patch("/{room_id}", status_code=status.HTTP_200_OK)
def update_room(room_id: str, payload: RoomUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    room = _own_room(room_id, current_user)
    patch = {}
    if payload.room_number is not None:
        patch["room_number"] = _room_number(payload.room_number)
    if payload.floor_number is not None:
        patch["floor"] = payload.floor_number
    if payload.room_type is not None:
        patch["room_type"] = payload.room_type
    if payload.base_monthly_rent is not None:
        patch["base_rent"] = payload.base_monthly_rent
    if payload.deposit_amount is not None:
        patch["deposit_amount"] = payload.deposit_amount
    room = repo.save_room(current_user.company_id, room, patch=patch, add_beds=payload.add_beds or 0)
    beds = repo.list_beds_by_room(room_id)
    return APIResponse(success=True, message="Room updated.", data=_room_out(room, beds))


@router.delete("/{room_id}", status_code=status.HTTP_200_OK)
def delete_room(room_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_room(room_id, current_user)
    if repo.delete_room(room_id):
        return APIResponse(success=True, message="Room archived.", data={"archived": True, "status": "DEACTIVATED"})
    return APIResponse(success=True, message="Room deleted.", data={"archived": False, "status": "DELETED"})
