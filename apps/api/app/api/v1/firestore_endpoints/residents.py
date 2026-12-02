"""DATA_BACKEND=firestore: onboard -> pending-approvals -> approve/reject, the exact path the
owner app's "Onboard a new resident" card and the Approve screen use. KYC document upload/verify
and self-service OTP registration are out of scope for the demo path (see CHANGES_SUMMARY follow-up)."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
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


def _detail(doc: dict) -> ResidentDetailRead:
    return ResidentDetailRead(**doc)


def _summary(doc: dict) -> ResidentSummary:
    return ResidentSummary(**doc)


@router.post("", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_201_CREATED)
def onboard_resident(payload: AdminResidentOnboardRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = repo.get_property(str(payload.property_id))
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
    return APIResponse(success=True, message="Resident onboarded.", data=_detail(doc))


@router.get("", response_model=APIResponse[PaginatedData[ResidentSummary]], status_code=status.HTTP_200_OK)
def list_residents(property_id: str = Query(...), status_filter: Optional[str] = Query(None, alias="status"),
                    page_size: int = Query(100, alias="page_size"), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    items = repo.list_residents(property_id, status=status_filter, limit=page_size)
    summaries = [_summary(d) for d in items]
    return APIResponse(success=True, message=f"{len(summaries)} residents.",
                        data=PaginatedData(items=summaries, total=len(summaries), page=1, page_size=page_size, total_pages=1))


@router.get("/pending-approvals", status_code=status.HTTP_200_OK)
def list_pending_resident_approvals(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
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
    doc = repo.get_resident(resident_id)
    if not doc:
        raise NotFoundError("Resident not found.")
    return APIResponse(success=True, message="Resident.", data=_detail(doc))


@router.patch("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def update_resident_details(resident_id: str, payload: dict, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = repo.update_resident(resident_id, payload)
    return APIResponse(success=True, message="Resident updated.", data=_detail(doc))


@router.post("/{resident_id}/approve", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def approve_resident_registration(resident_id: str, payload: ResidentApprovalActionRequest,
                                   current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = repo.approve_resident(
        resident_id, room_id=str(payload.room_id), bed_id=str(payload.bed_id),
        monthly_rent=float(payload.monthly_rent or 0), rent_due_day=int(payload.rent_due_day or 5),
    )
    return APIResponse(success=True, message="Resident approved.", data=_detail(doc))


@router.post("/{resident_id}/reject", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def reject_resident_registration(resident_id: str, payload: ResidentRejectionActionRequest,
                                  current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = repo.reject_resident(resident_id, payload.reason)
    return APIResponse(success=True, message="Resident rejected.", data=_detail(doc))


@router.post("/{resident_id}/deposit", status_code=status.HTTP_200_OK)
def record_deposit(resident_id: str, payload: DepositRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    repo.record_deposit(resident_id, payload.amount)
    return APIResponse(success=True, message="Deposit recorded.", data={})


@router.post("/{resident_id}/access", status_code=status.HTTP_200_OK)
def set_resident_access(resident_id: str, payload: ResidentAccessRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = repo.set_resident_access(resident_id, payload.enabled)
    return APIResponse(success=True, message="Access updated.", data=_detail(doc))
