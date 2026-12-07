"""DATA_BACKEND=firestore: onboard -> pending-approvals -> approve/reject, the exact path the
owner app's "Onboard a new resident" card and the Approve screen use. KYC document upload/verify
and self-service OTP registration are out of scope for the demo path (see CHANGES_SUMMARY follow-up)."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.core.exceptions import BadRequestError, ConflictError, EmailDeliveryError, NotFoundError, TooManyRequestsError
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
    # "Assign bed" / "Move bed": the handler validates the bed and frees the old one.
    room_id: Optional[str] = None
    bed_id: Optional[str] = None


def _detail(doc: dict) -> ResidentDetailRead:
    # The resident's own KYC (complete-kyc.tsx / POST /resident/kyc) stores discrete address
    # fields (house_flat_no/street/landmark/city/state), but ResidentDetailRead -- shared with
    # the Postgres path -- only declares one combined `permanent_address` string. Compose it so
    # the owner's resident-detail screen actually shows the address the resident submitted.
    merged = dict(doc)
    if not merged.get("permanent_address"):
        parts = [merged.get("house_flat_no"), merged.get("street"), merged.get("landmark"), merged.get("city"), merged.get("state")]
        composed = ", ".join(p for p in parts if p)
        if composed:
            merged["permanent_address"] = composed
    return ResidentDetailRead(**merged)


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
        # "resident_id" (not "id") -- the owner app's Approvals card uses this to open
        # /approve/[id]; leaving it unset pushed an id-less route the router couldn't match,
        # so every tap landed on "Unmatched Route" and broke navigation from there on.
        "resident_id": d["id"], "full_name": d.get("full_name"), "phone": d.get("phone"), "email": d.get("email"),
        "property_id": d.get("property_id"), "property_name": d.get("property_name"),
        "occupation": d.get("occupation"), "date_of_birth": d.get("date_of_birth"),
        "emergency_contact": d.get("emergency_contact_name"), "registered_at": d.get("created_at"),
        "house_flat_no": d.get("house_flat_no"), "street": d.get("street"), "landmark": d.get("landmark"),
        "city": d.get("city"), "state": d.get("state"),
    } for d in items]
    return APIResponse(success=True, message=f"{len(out)} pending.", data=out)


@router.get("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def get_resident_detail(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    detail = _detail(doc)
    detail.kyc_documents = repo.list_kyc_document_types(resident_id)
    return APIResponse(success=True, message="Resident.", data=detail)


@router.patch("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def update_resident_details(resident_id: str, payload: ResidentPatchRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    current = _own_resident(resident_id, current_user)
    patch = payload.model_dump(exclude_none=True)
    for k in ("room_id", "bed_id"):
        if k in patch:
            patch[k] = str(patch[k])
    new_bed = patch.get("bed_id")
    if new_bed and new_bed != current.get("bed_id"):
        bed = repo.get_bed(new_bed)
        if not bed or bed.get("property_id") != current["property_id"] or bed.get("status") != "AVAILABLE":
            raise BadRequestError("That bed is no longer free. Pick another.")
        patch.update(room_id=bed["room_id"], room_number=bed.get("room_number"), bed_number=bed.get("bed_number"))
        if current.get("bed_id"):
            repo.set_bed_status(current["bed_id"], "AVAILABLE")
        repo.set_bed_status(new_bed, "OCCUPIED")
    if "email" in patch:
        patch["email"] = patch["email"].strip().lower() or None
    doc = repo.update_resident(resident_id, patch)
    if current.get("user_id") and ("email" in patch or "phone" in patch):
        repo.sync_login_identifiers(current["user_id"], email=doc.get("email"), phone=doc.get("phone"))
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


@router.get("/{resident_id}/kyc-document/{doc_type}")
def get_resident_kyc_document(resident_id: str, doc_type: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Matches apps/mobile's kyc-doc.tsx, which fetches this with the owner's bearer token and
    expects the raw image bytes back (not a JSON envelope)."""
    import base64
    _own_resident(resident_id, current_user)
    normalized = doc_type.strip().lower().replace("-", "_").removesuffix("_file")
    doc = repo.get_kyc_document(resident_id, normalized)
    if not doc:
        raise NotFoundError(f"KYC document '{doc_type}' is not on record for this resident.")
    return Response(content=base64.b64decode(doc["data_b64"]), media_type=doc.get("content_type") or "image/jpeg")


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


@router.post("/{resident_id}/resend-invite", status_code=status.HTTP_200_OK, summary="Resend the welcome/invite email")
def resend_invite(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    if not doc.get("email"):
        raise BadRequestError("This resident has no email on file.")
    sent = send_resident_welcome_email(doc)
    if not sent:
        raise EmailDeliveryError("Failed to send the invite email. Check the email provider configuration.")
    return APIResponse(success=True, message="Invite email resent.", data={"invite_sent": True})


class KycActionRequest(BaseModel):
    notes: Optional[str] = None


@router.post("/{resident_id}/kyc/verify", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def verify_resident_kyc(resident_id: str, payload: KycActionRequest = KycActionRequest(),
                         current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    patch = {"kyc_status": "VERIFIED", "verified_at": datetime.now(timezone.utc).isoformat()}
    if payload.notes:
        patch["kyc_notes"] = payload.notes.strip()
    doc = repo.update_resident(resident_id, patch)
    return APIResponse(success=True, message="KYC verified.", data=_detail(doc))


@router.post("/{resident_id}/kyc/reject", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def reject_resident_kyc(resident_id: str, payload: KycActionRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.update_resident(resident_id, {
        "kyc_status": "REJECTED",
        "kyc_notes": (payload.notes or "").strip() or "KYC rejected by administrator.",
        "verified_at": None,
    })
    return APIResponse(success=True, message="KYC rejected.", data=_detail(doc))


class CheckoutRequest(BaseModel):
    damage_charges: float = Field(default=0, ge=0)
    force_checkout: bool = False


@router.post("/{resident_id}/checkout", status_code=status.HTTP_200_OK)
def checkout_resident(resident_id: str, payload: CheckoutRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """No invoicing system exists in this deployment (Postgres-only, not ported), so "unpaid dues"
    is the same PENDING_VERIFICATION-payments proxy the resident dashboard already uses. Refund
    policy matches get_deposit/get_my_deposit: 50% of the held deposit is refundable, dues and
    damage charges come out of that share first."""
    doc = _own_resident(resident_id, current_user)
    if doc.get("status") == "CHECKED_OUT":
        raise BadRequestError("Resident has already been checked out.")
    from app.firestore_db import ops

    unpaid_dues = round(sum(float(b["amount"]) - float(b.get("paid_amount") or 0)
                            for b in ops.resident_open_bills(doc, repo.list_payments_for_resident(resident_id))
                            if b["status"] != "PAID"), 2)
    held = float(doc.get("security_deposit") or 0)
    refundable_share = held / 2
    total_deductions = unpaid_dues + payload.damage_charges
    net_payable_by_resident = max(0.0, total_deductions - refundable_share)
    refund_amount = max(0.0, refundable_share - total_deductions)
    if net_payable_by_resident > 0 and not payload.force_checkout:
        raise ConflictError(
            f"Resident has an outstanding balance of Rs {net_payable_by_resident:,.2f} exceeding the refundable "
            f"deposit. Collect the outstanding dues, or check out anyway to record the balance as owed."
        )
    bed_id = doc.get("bed_id")
    bed_number = doc.get("bed_number")
    if bed_id:
        repo.set_bed_status(bed_id, "AVAILABLE")
    today = datetime.now(timezone.utc).date().isoformat()
    repo.update_resident(resident_id, {
        "status": "CHECKED_OUT", "actual_check_out_date": today, "expected_check_out_date": today,
        "bed_id": None, "room_id": None, "bed_number": None, "room_number": None,
    })
    repo.set_resident_access(resident_id, False)
    return APIResponse(success=True, message="Resident checked out and bed released.", data={
        "resident_id": resident_id, "status": "CHECKED_OUT", "check_out_date": today, "actual_check_out_date": today,
        "bed_released": bool(bed_id), "bed_id": bed_id, "bed_number": bed_number, "vacated_bed_id": bed_id,
        "security_deposit": held, "damage_charges": payload.damage_charges, "unpaid_invoices_total": unpaid_dues,
        "outstanding_dues": unpaid_dues, "deposit_refund_amount": refund_amount,
        "net_payable_by_resident": net_payable_by_resident,
    })
