"""DATA_BACKEND=firestore: the small cross-cutting endpoints every owner screen depends on
(the PG picker, the home-screen overview, the unread-notifications badge), plus property CRUD."""
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import BadRequestError, NotFoundError
from app.firestore_db import ops, repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user, homes_of, may_manage, only_my_homes, own_property, require_company_wide, require_fs_roles
from app.schemas.common import APIResponse

properties_router = APIRouter()
reports_router = APIRouter()
notifications_router = APIRouter()
company_router = APIRouter()
invoices_router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


@company_router.get("/bed-capacity", status_code=status.HTTP_200_OK)
def get_bed_capacity(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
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


def _home_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise BadRequestError("Enter a name for the home.")
    return name


def _own_property(property_id: str, current_user: FSUser) -> dict:
    return own_property(property_id, current_user)


@properties_router.get("", status_code=status.HTTP_200_OK)
def list_properties(current_user: FSUser = Depends(get_current_fs_user)):
    # The owner sees every PG of the company; residents only theirs; managers and staff the ones assigned to them, if any.
    props = [p for p in repo.list_properties(current_user.company_id) if may_manage(current_user, p["id"])]
    return APIResponse(success=True, message=f"{len(props)} properties.", data=props)


@properties_router.post("", status_code=status.HTTP_201_CREATED)
def create_property(payload: PropertyCreateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    require_company_wide(current_user)
    payload.name = _home_name(payload.name)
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
    # A contact sent as null is being cleared; null anywhere else means "leave it".
    patch = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k in ("contact_phone", "contact_email")}
    if "name" in patch:
        patch["name"] = _home_name(patch["name"])
    if "code" in patch:
        patch["code"] = patch["code"].strip().upper()
        if not patch["code"]:
            del patch["code"]
    if not patch:
        raise BadRequestError("Nothing to change.")
    prop = repo.update_property(property_id, patch)
    return APIResponse(success=True, message="Property updated.", data=prop)


@properties_router.delete("/{property_id}", status_code=status.HTTP_200_OK)
def deactivate_property(property_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    prop = repo.deactivate_property(property_id)
    return APIResponse(success=True, message="Property deactivated.", data=prop)


@reports_router.get("/homes", status_code=status.HTTP_200_OK)
def get_homes_overview(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    return APIResponse(success=True, message="Homes overview.", data=repo.homes_overview(current_user.company_id, homes_of(current_user)))


@reports_router.get("/occupancy", status_code=status.HTTP_200_OK)
def get_occupancy_report(property_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id or not may_manage(current_user, prop["id"]):
        raise NotFoundError("Property not found.")
    beds = repo.list_beds_by_property(property_id)
    total = len(beds)
    occupied = sum(1 for b in beds if b.get("status") == "OCCUPIED")
    return APIResponse(success=True, message="Occupancy.", data={
        "total_beds": total, "occupied_beds": occupied, "available_beds": total - occupied,
        "occupancy_rate_percent": (occupied / total * 100) if total else 0,
    })


@reports_router.get("/financial", status_code=status.HTTP_200_OK)
def get_financial_report(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Company-wide, not per-property -- matches manage/reports.tsx's useData("/reports/financial")
    call, which carries no property_id. All-time totals, expenses included; a manager sees only their homes."""
    from app.firestore_db import expenses, screens

    if (fast := screens.financial(current_user.company_id, homes_of(current_user))) is not None:
        return APIResponse(success=True, message="Financial report.", data=fast)
    paid = only_my_homes(repo.list_payments_by_company(current_user.company_id, status="SUCCESS"), current_user)
    homes = only_my_homes(repo.list_properties(current_user.company_id), current_user, "id")
    limited = homes_of(current_user)
    spent_paise, spent_count = expenses.company_total(current_user.company_id, limited)
    due = sum(ops.amount_due(ops.property_invoices_slow(p["id"])) for p in homes)
    gross = round(sum(p["amount"] for p in paid), 2)
    by_mode: dict[str, float] = {}
    for p in paid:
        mode = p.get("method") or "OTHER"
        by_mode[mode] = round(by_mode.get(mode, 0) + p["amount"], 2)
    return APIResponse(success=True, message="Financial report.", data={
        "gross_collections": gross, "total_expenses": spent_paise / 100, "net_operating_profit": round(gross - spent_paise / 100, 2),
        "pending_rent": round(due, 2), "collections_by_mode": by_mode,
        "payment_count": len(paid), "expense_count": spent_count,
    })


@notifications_router.get("/unread-count", status_code=status.HTTP_200_OK)
def unread_count(current_user: FSUser = Depends(get_current_fs_user)):
    # Push/in-app notifications aren't ported yet for the Firestore demo path; always 0 for now.
    return APIResponse(success=True, message="Unread count.", data={"unread_count": 0})
