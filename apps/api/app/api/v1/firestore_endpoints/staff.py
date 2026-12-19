"""DATA_BACKEND=firestore: owner's staff register (people on payroll)."""
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


def _check_property(property_id: Optional[str], current_user: FSUser) -> None:
    prop = repo.get_property(property_id) if property_id else None
    if property_id and (not prop or prop.get("company_id") != current_user.company_id):
        raise NotFoundError("Property not found.")


class StaffCreateRequest(BaseModel):
    name: str = Field(min_length=2)
    role: str = "HOUSEKEEPING"
    phone: str
    salary: float = 0
    joining_date: Optional[str] = None
    property_id: Optional[str] = None


class StaffUpdateRequest(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    phone: Optional[str] = None
    salary: Optional[float] = None
    joining_date: Optional[str] = None
    property_id: Optional[str] = None


def _own_staff(staff_id: str, current_user: FSUser) -> dict:
    s = repo.get_staff(staff_id)
    if not s or s.get("company_id") != current_user.company_id:
        raise NotFoundError("Staff member not found.")
    return s


@router.get("", status_code=status.HTTP_200_OK)
def list_staff(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    items = repo.list_staff(current_user.company_id)
    return APIResponse(success=True, message=f"{len(items)} staff.", data=items)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_staff(payload: StaffCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _check_property(payload.property_id, current_user)
    s = repo.create_staff(
        company_id=current_user.company_id, property_id=payload.property_id, name=payload.name,
        role=payload.role, phone=payload.phone, salary=payload.salary, joining_date=payload.joining_date,
    )
    return APIResponse(success=True, message="Staff added.", data=s)


@router.patch("/{staff_id}", status_code=status.HTTP_200_OK)
def update_staff(staff_id: str, payload: StaffUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_staff(staff_id, current_user)
    _check_property(payload.property_id, current_user)
    s = repo.update_staff(staff_id, payload.model_dump(exclude_none=True))
    return APIResponse(success=True, message="Staff updated.", data=s)


@router.delete("/{staff_id}", status_code=status.HTTP_200_OK)
def deactivate_staff(staff_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_staff(staff_id, current_user)
    repo.deactivate_staff(staff_id)
    return APIResponse(success=True, message="Staff removed.", data={})
