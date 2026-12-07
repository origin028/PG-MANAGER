"""DATA_BACKEND=firestore: kitchen module toggle, kitchen staff logins, and the scan feed behind
the owner's "Recently scanned" card. The resident-side rotating QR token isn't ported yet for the
demo path, so `scan` accepts the resident's id directly as the token (see CHANGES_SUMMARY follow-up)."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")
KITCHEN_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF", "KITCHEN")


class KitchenToggle(BaseModel):
    enabled: bool


class StaffCreate(BaseModel):
    full_name: str = Field(min_length=2)
    username: str = Field(min_length=3)
    phone: str = Field(min_length=10)
    password: str = Field(min_length=6)


class StaffUpdate(BaseModel):
    is_active: Optional[bool] = None
    password: Optional[str] = None


class ScanIn(BaseModel):
    token: str = Field(min_length=1, max_length=2000)


def _staff_out(d: dict) -> dict:
    return {"id": d["id"], "name": d["name"], "username": d["username"], "phone": d["phone"], "is_active": d["is_active"]}


def _own_pid(property_id: str, current_user: FSUser) -> str:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return property_id


@router.get("/settings", status_code=status.HTTP_200_OK)
def get_kitchen_settings(property_id: Optional[str] = Query(None), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Without property_id (the owner's Kitchen screen) this is company-wide, like the Postgres
    path: on if the kitchen is on in any of the owner's PGs."""
    pids = [_own_pid(property_id, current_user)] if property_id else [p["id"] for p in repo.list_properties(current_user.company_id)]
    enabled = any(repo.get_kitchen_settings(pid).get("enabled", False) for pid in pids)
    staff = repo.list_kitchen_staff(current_user.company_id)
    return APIResponse(success=True, message="Kitchen settings.",
                        data={"enabled": enabled, "staff": [_staff_out(d) for d in staff]})


@router.put("/settings", status_code=status.HTTP_200_OK)
def set_kitchen_settings(payload: KitchenToggle, property_id: Optional[str] = Query(None), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    pids = [_own_pid(property_id, current_user)] if property_id else [p["id"] for p in repo.list_properties(current_user.company_id)]
    for pid in pids:
        repo.set_kitchen_settings(pid, payload.enabled)
    return APIResponse(success=True, message="Kitchen settings updated.", data={})


@router.post("/staff", status_code=status.HTTP_201_CREATED)
def create_kitchen_staff(payload: StaffCreate, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    d = repo.create_kitchen_staff(company_id=current_user.company_id, full_name=payload.full_name,
                                   username=payload.username, phone=payload.phone, password=payload.password)
    return APIResponse(success=True, message="Kitchen login created.", data=_staff_out(d))


@router.patch("/staff/{staff_id}", status_code=status.HTTP_200_OK)
def update_kitchen_staff(staff_id: str, payload: StaffUpdate, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    d = repo.update_kitchen_staff(staff_id, payload.model_dump(exclude_none=True))
    return APIResponse(success=True, message="Kitchen login updated.", data=_staff_out(d))


@router.post("/scan", status_code=status.HTTP_200_OK)
def scan_meal_pass(payload: ScanIn, property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*KITCHEN_ROLES))):
    resident = repo.get_resident(payload.token)
    if not resident:
        return APIResponse(success=True, message="Pass not recognized.",
                            data={"status": "INVALID", "ok": False, "message": "Pass not recognized.", "resident": None})
    hour = datetime.now(timezone.utc).hour
    meal = "BREAKFAST" if hour < 11 else "LUNCH" if hour < 16 else "DINNER"
    entry = repo.record_scan(resident["property_id"], resident["id"], resident.get("full_name"), resident.get("room_number"), meal)
    return APIResponse(success=True, message=f"{resident.get('full_name')} served.", data={
        "status": "SERVED", "ok": True, "message": "Meal served", "meal": meal, "served_at": entry["served_at"],
        "resident": {"name": resident.get("full_name"), "room": resident.get("room_number"), "bed": resident.get("bed_number")},
    })


@router.get("/today", status_code=status.HTTP_200_OK)
def kitchen_today(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*KITCHEN_ROLES))):
    data = repo.today_kitchen(property_id)
    return APIResponse(success=True, message="Today's meals.", data=data)
