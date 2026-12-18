"""DATA_BACKEND=firestore: owner posts/manages announcements; residents read them via
/announcements/resident (see resident_mobile.py)."""
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_active_resident, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


def _check_property(property_id: Optional[str], current_user: FSUser) -> None:
    prop = repo.get_property(property_id) if property_id else None
    if property_id and (not prop or prop.get("company_id") != current_user.company_id):
        raise NotFoundError("Property not found.")


@router.get("/resident", status_code=status.HTTP_200_OK)
def list_for_resident(current_user: FSUser = Depends(require_active_resident)):
    r = repo.get_resident_by_user_id(current_user.id)
    if not r:
        return APIResponse(success=True, message="0 announcements.", data=[])
    items = repo.list_announcements_for_property(r["property_id"])
    return APIResponse(success=True, message=f"{len(items)} announcements.", data=items)


class AnnouncementRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)
    property_id: Optional[str] = None
    is_active: bool = True


class StatusRequest(BaseModel):
    is_active: bool


def _own_announcement(announcement_id: str, current_user: FSUser) -> dict:
    a = repo.get_announcement(announcement_id)
    if not a or a.get("company_id") != current_user.company_id:
        raise NotFoundError("Announcement not found.")
    return a


@router.get("", status_code=status.HTTP_200_OK)
def list_announcements(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    items = repo.list_announcements(current_user.company_id)
    return APIResponse(success=True, message=f"{len(items)} announcements.", data=items)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_announcement(payload: AnnouncementRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _check_property(payload.property_id, current_user)
    a = repo.create_announcement(company_id=current_user.company_id, title=payload.title,
                                  content=payload.content, property_id=payload.property_id)
    return APIResponse(success=True, message="Announcement posted.", data=a)


@router.put("/{announcement_id}", status_code=status.HTTP_200_OK)
def update_announcement(announcement_id: str, payload: AnnouncementRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_announcement(announcement_id, current_user)
    _check_property(payload.property_id, current_user)
    a = repo.update_announcement(announcement_id, payload.model_dump())
    return APIResponse(success=True, message="Announcement updated.", data=a)


@router.patch("/{announcement_id}/status", status_code=status.HTTP_200_OK)
def set_announcement_status(announcement_id: str, payload: StatusRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_announcement(announcement_id, current_user)
    a = repo.update_announcement(announcement_id, {"is_active": payload.is_active})
    return APIResponse(success=True, message="Status updated.", data=a)


@router.delete("/{announcement_id}", status_code=status.HTTP_200_OK)
def delete_announcement(announcement_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_announcement(announcement_id, current_user)
    repo.delete_announcement(announcement_id)
    return APIResponse(success=True, message="Announcement deleted.", data={})
