"""DATA_BACKEND=firestore: kitchen module toggle, kitchen staff logins, meal pass scanning and the
feed behind the owner's "Recently scanned" card. The pass checks live in firestore_db/meals.py."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError, PermissionDeniedError
from app.firestore_db import meals, repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")
KITCHEN_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF", "KITCHEN")


class KitchenToggle(BaseModel):
    enabled: bool


class StaffCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    username: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9._@-]+$")
    phone: str = Field(min_length=10, max_length=15)
    password: str = Field(min_length=6, max_length=128)


class StaffUpdate(BaseModel):
    is_active: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)


class ScanIn(BaseModel):
    token: str = Field(min_length=1, max_length=2000)


def _staff_out(d: dict) -> dict:
    return {"id": d["id"], "name": d["name"], "username": d["username"], "phone": d["phone"], "is_active": d["is_active"]}


def _own_pid(property_id: str, current_user: FSUser) -> str:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return property_id


def _scanner_homes(current_user: FSUser) -> set[str]:
    """Homes this login may serve: the ones assigned to it, else every home of its company."""
    homes = {p["id"] for p in repo.list_properties(current_user.company_id)}
    if current_user.property_ids and current_user.role_name != "SUPER_ADMIN":
        homes &= set(current_user.property_ids)
    return homes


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
    staff = repo.get_kitchen_staff(staff_id)
    if not staff or staff.get("company_id") != current_user.company_id:
        raise NotFoundError("Kitchen staff not found.")
    d = repo.update_kitchen_staff(staff_id, is_active=payload.is_active, password=payload.password)
    return APIResponse(success=True, message="Kitchen login updated.", data=_staff_out(d))


@router.post("/scan", status_code=status.HTTP_200_OK)
def scan_meal_pass(payload: ScanIn, property_id: Optional[str] = Query(None), current_user: FSUser = Depends(require_fs_roles(*KITCHEN_ROLES))):
    """Always 200 with a status the scanner screen shows as green (SERVED) or red (anything else)."""
    homes = _scanner_homes(current_user)
    if property_id:
        homes &= {_own_pid(property_id, current_user)}
    if not any(repo.get_kitchen_settings(pid).get("enabled") for pid in homes):
        raise PermissionDeniedError("The kitchen module is switched off. The owner can turn it on in the app.")
    r = meals.scan(payload.token, company_id=current_user.company_id, homes=homes, served_by=current_user.id)
    res = r.resident
    return APIResponse(success=True, message=r.message, data={
        "status": r.status, "ok": r.status == "SERVED", "message": r.message, "meal": r.meal, "served_at": r.served_at,
        "resident": {"name": res.get("full_name"), "room": res.get("room_number"), "bed": res.get("bed_number")} if res else None,
    })


@router.get("/today", status_code=status.HTTP_200_OK)
def kitchen_today(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*KITCHEN_ROLES))):
    if property_id not in _scanner_homes(current_user):
        raise NotFoundError("Property not found.")
    day = meals.local().date().isoformat()
    current, upcoming = meals.current_meal(property_id)
    data = repo.meal_day_ref(property_id, day).get().to_dict() or repo.empty_meal_day()
    return APIResponse(success=True, message="Today's meals.", data={
        **data, "date": day, "current_meal": current.meal if current else None, "next_meal": upcoming.meal if upcoming else None,
        "residents": len(repo.residents_for_report(property_id, ("ACTIVE", "NOTICE_PERIOD"))),
    })
