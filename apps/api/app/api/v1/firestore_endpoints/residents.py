"""DATA_BACKEND=firestore: onboard -> pending-approvals -> approve/reject, the exact path the
owner app's "Onboard a new resident" card and the Approve screen use. KYC document upload/verify
and self-service OTP registration are out of scope for the demo path (see CHANGES_SUMMARY follow-up)."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError, TooManyRequestsError
from app.core.rate_limit import hit
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.firestore_db.notifications import send_resident_welcome_email
from app.schemas.common import APIResponse, PaginatedData
from app.schemas.resident import AdminResidentOnboardRequest, ResidentDetailRead, ResidentSummary
from app.schemas.resident_registration import ResidentApprovalActionRequest, ResidentRejectionActionRequest

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class DepositRequest(BaseModel):
    amount: float = Field(ge=0)
    note: Optional[str] = None


class ResidentAccessRequest(BaseModel):
    enabled: bool


class SetPasswordRequest(BaseModel):
    password: str = Field(..., min_length=8)


class ResidentPatchRequest(BaseModel):
    """Deliberately narrow allow-list — mirrors the Postgres path's trimmed edit form (Full
    name/Mobile/Email/Monthly rent/Security deposit). Never accepts company_id, kyc_status,
    approval_status, or status: those must stay out of a free-form PATCH."""
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    monthly_rent: Optional[float] = None
    security_deposit: Optional[float] = None


def _detail(doc: dict) -> ResidentDetailRead:
    return ResidentDetailRead(**doc)


def _summary(doc: dict) -> ResidentSummary:
    return ResidentSummary(**doc)


def _own_property(property_id: str, current_user: FSUser) -> dict:
    """Loads a property and enforces the hard tenant boundary: nobody touches another company's
    property — the same rule the Postgres path enforces in verify_property_access(). Every
    handler below that takes a property_id or resident_id must go through this (or
    _own_resident) before touching repo data; none of the repo.* lookups filter by company
    themselves."""
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return prop


def _own_resident(resident_id: str, current_user: FSUser) -> dict:
    """Loads a resident and enforces the same tenant boundary, by company_id on the resident doc."""
    doc = repo.get_resident(resident_id)
    if not doc or doc.get("company_id") != current_user.company_id:
        raise NotFoundError("Resident not found.")
    return doc


@router.post("", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_201_CREATED)
@router.post("/onboard", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_201_CREATED)
def onboard_resident(payload: AdminResidentOnboardRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = _own_property(str(payload.property_id), current_user)
    doc = repo.onboard_resident(
        company_id=current_user.company_id, property_id=str(payload.property_id),
        property_name=prop["name"] if prop else "", full_name=payload.full_name, phone=payload.phone,
        email=payload.email,
        extra={
            "monthly_rent": payload.monthly_rent, "security_deposit": payload.security_deposit,
            "check_in_date": payload.check_in_date.isoformat() if payload.check_in_date else None,
            "date_of_birth": payload.date_of_birth.isoformat() if payload.date_of_birth else None,
            "gender": payload.gender, "occupation": payload.occupation,
            "emergency_contact_name": payload.emergency_contact_name, "emergency_contact_phone": payload.emergency_contact_phone,
            "room_id": str(payload.room_id) if payload.room_id else None, "bed_id": str(payload.bed_id) if payload.bed_id else None,
        },
    )
    doc["invite_sent"] = send_resident_welcome_email(doc)
    return APIResponse(success=True, message="Resident onboarded.", data=_detail(doc))


@router.get("", response_model=APIResponse[PaginatedData[ResidentSummary]], status_code=status.HTTP_200_OK)
def list_residents(property_id: str = Query(...), status_filter: Optional[str] = Query(None, alias="status"),
                    page_size: int = Query(100, alias="page_size"), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    items = repo.list_residents(property_id, status=status_filter, limit=page_size)
    summaries = [_summary(d) for d in items]
    return APIResponse(success=True, message=f"{len(summaries)} residents.",
                        data=PaginatedData(items=summaries, total=len(summaries), page=1, page_size=page_size, total_pages=1))


@router.get("/pending-approvals", status_code=status.HTTP_200_OK)
def list_pending_resident_approvals(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    items = repo.list_pending_approvals(property_id)
    out = [{
        "id": d["id"], "full_name": d.get("full_name"), "phone": d.get("phone"), "email": d.get("email"),
        "property_id": d.get("property_id"), "property_name": d.get("property_name"),
        "occupation": d.get("occupation"), "date_of_birth": d.get("date_of_birth"),
        "emergency_contact": d.get("emergency_contact_name"),
    } for d in items]
    return APIResponse(success=True, message=f"{len(out)} pending.", data=out)


@router.get("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def get_resident_detail(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    return APIResponse(success=True, message="Resident.", data=_detail(doc))


@router.patch("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def update_resident_details(resident_id: str, payload: ResidentPatchRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.update_resident(resident_id, payload.model_dump(exclude_none=True))
    return APIResponse(success=True, message="Resident updated.", data=_detail(doc))


@router.post("/{resident_id}/approve", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def approve_resident_registration(resident_id: str, payload: ResidentApprovalActionRequest,
                                   current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.approve_resident(
        resident_id, room_id=str(payload.room_id), bed_id=str(payload.bed_id),
        monthly_rent=float(payload.monthly_rent or 0), rent_due_day=int(payload.rent_due_day or 5),
    )
    doc["invite_sent"] = send_resident_welcome_email(doc)
    return APIResponse(success=True, message="Resident approved.", data=_detail(doc))


@router.post("/{resident_id}/reject", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def reject_resident_registration(resident_id: str, payload: ResidentRejectionActionRequest,
                                  current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.reject_resident(resident_id, payload.reason)
    return APIResponse(success=True, message="Resident rejected.", data=_detail(doc))


@router.get("/{resident_id}/deposit", status_code=status.HTTP_200_OK)
def get_deposit(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    held = float(doc.get("security_deposit") or 0)
    refund = held / 2
    return APIResponse(success=True, message="Deposit.", data={
        "deposit_held": held, "refund_if_moving_out_today": refund, "retained_by_policy": held - refund,
        "entries": [{"type": "deposit", "amount": held, "note": "Current balance", "at": doc.get("updated_at") or doc.get("created_at")}] if held else [],
    })


@router.post("/{resident_id}/deposit", status_code=status.HTTP_200_OK)
def record_deposit(resident_id: str, payload: DepositRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    repo.record_deposit(resident_id, payload.amount)
    return APIResponse(success=True, message="Deposit recorded.", data={})


@router.post("/{resident_id}/access", status_code=status.HTTP_200_OK)
def set_resident_access(resident_id: str, payload: ResidentAccessRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.set_resident_access(resident_id, payload.enabled)
    return APIResponse(success=True, message="Access updated.", data=_detail(doc))


@router.post("/{resident_id}/set-password", status_code=status.HTTP_200_OK, summary="Owner sets or resets a resident's login password directly")
def set_resident_password(resident_id: str, payload: SetPasswordRequest, request: Request,
                           current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """No-email path for lost-password recovery. Residents already get a working password at
    onboarding/approval time (their own phone number — see repo.onboard_resident/approve_resident);
    this is for when that needs to change."""
    wait = hit(f"fs-set-password:{current_user.id}", 10, 3600)
    if wait:
        raise TooManyRequestsError(f"Too many password resets. Try again in {wait // 60 + 1} minutes.")
    _own_resident(resident_id, current_user)
    repo.link_resident_login(resident_id, payload.password)
    return APIResponse(success=True, message="Password set.", data={})
