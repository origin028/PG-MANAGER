"""DATA_BACKEND=firestore: owner's staff register (people on payroll)."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, only_my_homes, own_property, owns_record, require_company_wide, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


def _check_property(property_id: Optional[str], current_user: FSUser) -> None:
    if property_id:
        own_property(property_id, current_user)
    else:  # staff for every home
        require_company_wide(current_user)


class _StaffFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    joining_date: Optional[str] = None
    property_id: Optional[str] = None

    @field_validator("joining_date")
    @classmethod
    def real_date(cls, v: Optional[str]) -> Optional[str]:
        try:
            return date.fromisoformat(v[:10]).isoformat() if v else None
        except ValueError:
            raise ValueError("Joining date must look like 2026-08-14.")


class StaffCreateRequest(_StaffFields):
    name: str = Field(min_length=2, max_length=150)
    role: str = Field(default="HOUSEKEEPING", max_length=50)
    phone: str = Field(min_length=1, max_length=30)
    salary: float = Field(default=0, ge=0, le=99_999_999, allow_inf_nan=False)


class StaffUpdateRequest(_StaffFields):
    name: Optional[str] = Field(default=None, min_length=2, max_length=150)
    role: Optional[str] = Field(default=None, max_length=50)
    phone: Optional[str] = Field(default=None, min_length=1, max_length=30)
    salary: Optional[float] = Field(default=None, ge=0, le=99_999_999, allow_inf_nan=False)


def _named(s: dict) -> dict:
    prop = repo.get_property(s["property_id"]) if s.get("property_id") else None
    return {**s, "property_name": prop.get("name") if prop else None}


def _own_staff(staff_id: str, current_user: FSUser) -> dict:
    s = repo.get_staff(staff_id)
    if not owns_record(s, current_user):
        raise NotFoundError("Staff member not found.")
    return s


@router.get("", status_code=status.HTTP_200_OK)
def list_staff(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    items = only_my_homes(repo.list_staff(current_user.company_id), current_user)
    return APIResponse(success=True, message=f"{len(items)} staff.", data=items)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_staff(payload: StaffCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _check_property(payload.property_id, current_user)
    s = repo.create_staff(
        company_id=current_user.company_id, property_id=payload.property_id, name=payload.name,
        role=payload.role, phone=payload.phone, salary=payload.salary, joining_date=payload.joining_date,
    )
    return APIResponse(success=True, message="Staff added.", data=_named(s))


@router.patch("/{staff_id}", status_code=status.HTTP_200_OK)
def update_staff(staff_id: str, payload: StaffUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_staff(staff_id, current_user)
    _check_property(payload.property_id, current_user)
    # Sent as null, the joining date and home are cleared; the rest are required, so null leaves them.
    patch = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k in ("joining_date", "property_id")}
    s = repo.update_staff(staff_id, patch) if patch else repo.get_staff(staff_id)
    return APIResponse(success=True, message="Staff updated.", data=_named(s))


@router.delete("/{staff_id}", status_code=status.HTTP_200_OK)
def deactivate_staff(staff_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_staff(staff_id, current_user)
    repo.deactivate_staff(staff_id)
    return APIResponse(success=True, message="Staff removed.", data={})
