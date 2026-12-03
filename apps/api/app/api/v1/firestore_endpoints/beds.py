"""DATA_BACKEND=firestore: available-beds lookup used by the Approve screen's "Assign a bed" step."""
from fastapi import APIRouter, Depends, Query, status

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


@router.get("", status_code=status.HTTP_200_OK)
def list_beds(property_id: str = Query(...), bed_status: str = Query("AVAILABLE", alias="status"),
              current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    beds = repo.list_available_beds(property_id) if bed_status == "AVAILABLE" else []
    return [{"id": b["id"], "room_id": b["room_id"], "room_number": b.get("room_number"),
             "bed_number": b.get("bed_number"), "monthly_rent": b.get("monthly_rent")} for b in beds]
