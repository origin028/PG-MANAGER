"""DATA_BACKEND=firestore: available-beds lookup used by the Approve screen's "Assign a bed" step."""
from fastapi import APIRouter, Depends, Query, status

from app.core.exceptions import BadRequestError, NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


def _bed_out(b: dict) -> dict:
    return {"id": b["id"], "room_id": b["room_id"], "room_number": b.get("room_number"),
            "bed_number": b.get("bed_number"), "monthly_rent": b.get("monthly_rent"), "status": b.get("status")}


@router.get("", status_code=status.HTTP_200_OK)
def list_beds(property_id: str = Query(...), bed_status: str = Query("AVAILABLE", alias="status"),
              current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    beds = repo.list_available_beds(property_id) if bed_status == "AVAILABLE" else repo.list_beds_by_property(property_id)
    return APIResponse(success=True, message=f"{len(beds)} beds.", data=[_bed_out(b) for b in beds])


@router.get("/rooms/{room_id}/beds", status_code=status.HTTP_200_OK)
def list_beds_for_room(room_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    room = repo.get_room(room_id)
    if not room:
        raise NotFoundError("Room not found.")
    prop = repo.get_property(room["property_id"])
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Room not found.")
    beds = repo.list_beds_by_room(room_id)
    return APIResponse(success=True, message=f"{len(beds)} beds.", data=[_bed_out(b) for b in beds])


@router.delete("/{bed_id}", status_code=status.HTTP_200_OK)
def delete_bed(bed_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    bed = repo.get_bed(bed_id)
    if not bed:
        raise NotFoundError("Bed not found.")
    prop = repo.get_property(bed["property_id"])
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Bed not found.")
    if bed.get("status") == "OCCUPIED":
        raise BadRequestError("This bed is occupied. Move the resident out before removing it.")
    repo.delete_bed(bed_id)
    return APIResponse(success=True, message="Bed removed.", data={})
