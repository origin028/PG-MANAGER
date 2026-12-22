"""DATA_BACKEND=firestore: owner-side complaints list, assign, resolve. Residents create/view their
own complaints via /resident/complaints in resident_mobile.py."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import complaint_photos, repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user, homes_of, may_manage, only_my_homes, owns_record, require_fs_roles
from app.firestore_db.client import db
from app.firestore_db.fsutil import count
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class AssignRequest(BaseModel):
    assigned_staff_id: str


class ResolveRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    resolution_notes: str = Field(min_length=3, max_length=1000)
    status: str = Field(default="RESOLVED", pattern=r"(?i)^(resolved|closed)$")


def _own_complaint(complaint_id: str, current_user: FSUser) -> dict:
    c = repo.get_complaint(complaint_id)
    if not owns_record(c, current_user):
        raise NotFoundError("Complaint not found.")
    return c


@router.get("", status_code=status.HTTP_200_OK)
def list_complaints(page_size: int = Query(100, ge=1, le=500), after: Optional[str] = Query(None, pattern=r"^[A-Za-z0-9-]{1,64}$"),
                    state: Optional[Literal["open", "done"]] = Query(None), paged: bool = Query(False),
                    current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Newest first. state=open returns every complaint still to be dealt with, whatever the page size.
    With paged=true the reply is {items, total, next_cursor}: pass next_cursor back as `after` for the next page."""
    nxt = None
    if state == "open":
        items = repo.list_open_complaints(current_user.company_id)
    elif state == "done":
        items = repo.list_done_complaints(current_user.company_id, page_size + 1, after)
        if len(items) > page_size:
            items, nxt = items[:page_size], items[page_size - 1]["id"]
    else:
        items = repo.list_complaints(current_user.company_id, page_size + 1, after)
        if len(items) > page_size:
            items, nxt = items[:page_size], items[page_size - 1]["id"]
    items = only_my_homes(items, current_user)
    if not paged:
        return APIResponse(success=True, message=f"{len(items)} complaints.", data=items)
    if state == "open":
        total = len(items)
    else:
        mine = db().collection("complaints").where("company_id", "==", current_user.company_id)
        if state == "done":
            mine = mine.where("status", "in", ["RESOLVED", "CLOSED"])
        homes = homes_of(current_user)
        total = count(mine) if homes is None else sum(count(mine.where("property_id", "==", h)) for h in homes)
    return APIResponse(success=True, message=f"{len(items)} complaints.",
                       data={"items": items, "total": total, "page_size": page_size, "next_cursor": nxt})


@router.get("/{complaint_id}/photo", status_code=status.HTTP_200_OK)
def get_complaint_photo(complaint_id: str, current_user: FSUser = Depends(get_current_fs_user)):
    """Only for the resident who sent it and the owner or manager of that company."""
    c = repo.get_complaint(complaint_id)
    allowed = current_user.resident and c and c.get("resident_id") == current_user.resident["id"] if current_user.role_name == "RESIDENT" \
        else owns_record(c, current_user) and current_user.role_name in OWNER_ROLES
    photo = complaint_photos.load(c) if c and allowed else None
    if not photo:
        raise NotFoundError("No photo for this complaint.")
    return Response(content=photo[0], media_type=photo[1],
                    headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.post("/{complaint_id}/assign", status_code=status.HTTP_200_OK)
def assign_complaint(complaint_id: str, payload: AssignRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_complaint(complaint_id, current_user)
    staff = repo.get_staff(payload.assigned_staff_id)
    if not staff or not staff.get("is_active", True) or staff.get("company_id") != current_user.company_id \
            or (staff.get("property_id") and not may_manage(current_user, staff["property_id"])):
        raise NotFoundError("Staff member not found.")
    c = repo.assign_complaint(complaint_id, staff_id=staff["id"], staff_name=staff["name"])
    return APIResponse(success=True, message="Complaint assigned.", data=c)


@router.post("/{complaint_id}/resolve", status_code=status.HTTP_200_OK)
def resolve_complaint(complaint_id: str, payload: ResolveRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_complaint(complaint_id, current_user)
    c = repo.resolve_complaint(complaint_id, resolution_notes=payload.resolution_notes, status=payload.status.upper())
    return APIResponse(success=True, message="Complaint resolved.", data=c)
