"""DATA_BACKEND=firestore: rooms + their beds, created together (manage/room/new.tsx always sends
auto_create_beds=true with a bed_count derived from the chosen sharing type)."""
from collections import defaultdict

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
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


def _room_out(room: dict, beds: list[dict]) -> dict:
    occupied = sum(1 for b in beds if b.get("status") != "AVAILABLE")
    return {
        "id": room["id"], "room_number": room["room_number"], "floor_number": room.get("floor", 0),
        "room_type": room.get("room_type", "DOUBLE_SHARING"), "base_rent": room.get("base_rent", 0),
        "deposit_amount": room.get("deposit_amount", 0), "total_beds": len(beds), "occupied_beds": occupied,
        "available_beds": len(beds) - occupied, "is_active": room.get("is_active", True),
    }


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
    return APIResponse(success=True, message="Room.", data=_room_out(room, beds))
