"""DATA_BACKEND=firestore: the owner's Attendance screen reads from a physical fingerprint bridge
device, which doesn't exist in this deployment -- always reports an empty, connected-but-unused
state rather than erroring, matching the screen's own "once the fingerprint machine is connected"
empty-state copy."""
from fastapi import APIRouter, Depends, Query, status

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, may_manage, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


@router.get("", status_code=status.HTTP_200_OK)
def get_attendance(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id or not may_manage(current_user, prop["id"]):
        raise NotFoundError("Property not found.")
    return APIResponse(success=True, message="Attendance.", data={"currently_in": 0, "currently_out": 0, "punches": []})
