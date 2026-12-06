"""DATA_BACKEND=firestore: the small cross-cutting endpoints every owner screen depends on
(the PG picker, the home-screen overview, the unread-notifications badge), plus property CRUD."""
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user, require_fs_roles
from app.schemas.common import APIResponse

properties_router = APIRouter()
reports_router = APIRouter()
notifications_router = APIRouter()
company_router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


@company_router.get("/bed-capacity", status_code=status.HTTP_200_OK)
def get_bed_capacity(current_user: FSUser = Depends(get_current_fs_user)):
    return APIResponse(success=True, message="Bed capacity.", data=repo.company_bed_capacity(current_user.company_id))


class PropertyCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    code: str = ""  # auto-generated from the name below when blank -- the form has no Code field
    property_type: str = "CO_LIVING"
    address_line1: str = ""
    city: str = ""
    state: str = ""
    pincode: str = ""
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    total_floors: int = 1


class PropertyUpdateRequest(BaseModel):
    name: Optional[str] = None
    code: Optional[str] = None
    property_type: Optional[str] = None
    address_line1: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    total_floors: Optional[int] = None


def _own_property(property_id: str, current_user: FSUser) -> dict:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return prop


@properties_router.get("", status_code=status.HTTP_200_OK)
def list_properties(current_user: FSUser = Depends(get_current_fs_user)):
    props = repo.list_properties(current_user.company_id)
    return APIResponse(success=True, message=f"{len(props)} properties.", data=props)


@properties_router.post("", status_code=status.HTTP_201_CREATED)
def create_property(payload: PropertyCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    code = payload.code.strip().upper()
    if not code:
        cleaned_name = re.sub(r"[^A-Za-z0-9]", "", payload.name).upper()[:6] or "PROP"
        code = f"{cleaned_name}_{uuid.uuid4().hex[:6].upper()}"
    prop = repo.create_property(
        company_id=current_user.company_id, name=payload.name, code=code,
        property_type=payload.property_type, address_line1=payload.address_line1, city=payload.city,
        state=payload.state, pincode=payload.pincode, contact_phone=payload.contact_phone,
        contact_email=payload.contact_email, total_floors=payload.total_floors,
    )
    return APIResponse(success=True, message="Property created.", data=prop)


@properties_router.get("/{property_id}", status_code=status.HTTP_200_OK)
def get_property(property_id: str, current_user: FSUser = Depends(get_current_fs_user)):
    prop = _own_property(property_id, current_user)
    return APIResponse(success=True, message="Property.", data=prop)


@properties_router.patch("/{property_id}", status_code=status.HTTP_200_OK)
def update_property(property_id: str, payload: PropertyUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    patch = payload.model_dump(exclude_none=True)
    if "code" in patch:
        patch["code"] = patch["code"].strip().upper()
    prop = repo.update_property(property_id, patch)
    return APIResponse(success=True, message="Property updated.", data=prop)


@properties_router.delete("/{property_id}", status_code=status.HTTP_200_OK)
def deactivate_property(property_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    prop = repo.deactivate_property(property_id)
    return APIResponse(success=True, message="Property deactivated.", data=prop)


@reports_router.get("/homes", status_code=status.HTTP_200_OK)
def get_homes_overview(current_user: FSUser = Depends(get_current_fs_user)):
    return APIResponse(success=True, message="Homes overview.", data=repo.homes_overview(current_user.company_id))


@notifications_router.get("/unread-count", status_code=status.HTTP_200_OK)
def unread_count(current_user: FSUser = Depends(get_current_fs_user)):
    # Push/in-app notifications aren't ported yet for the Firestore demo path; always 0 for now.
    return APIResponse(success=True, message="Unread count.", data={"unread_count": 0})
