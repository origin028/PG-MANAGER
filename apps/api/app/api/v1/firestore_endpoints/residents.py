"""DATA_BACKEND=firestore: onboard -> pending-approvals -> approve/reject, the exact path the
owner app's "Onboard a new resident" card and the Approve screen use. KYC document upload/verify
and self-service OTP registration are out of scope for the demo path (see CHANGES_SUMMARY follow-up)."""
import math
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from google.cloud.firestore import DELETE_FIELD
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.exceptions import BadRequestError, EmailDeliveryError, NotFoundError, TooManyRequestsError
from app.core.rate_limit import hit
from app.firestore_db import ops, repo, resident_import, screens, summaries
from app.firestore_db.auth_deps import FSUser, own_property, owns_record, require_fs_roles
from app.firestore_db.notifications import send_kyc_rejected_email, send_resident_welcome_email, send_signup_rejected_email
from app.schemas.common import APIResponse, PaginatedData
from app.schemas.resident import AdminResidentOnboardRequest, ResidentDetailRead, ResidentSummary
from app.schemas.resident_registration import ResidentApprovalActionRequest, ResidentRejectionActionRequest
from app.services.file_service import sniff_mime

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class DepositRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    note: Optional[str] = Field(default=None, max_length=255)
    idempotency_key: Optional[str] = Field(default=None, max_length=100)  # see payments.RepeatKey


class ResidentAccessRequest(BaseModel):
    enabled: bool


class SetPasswordRequest(BaseModel):
    password: str = Field(..., min_length=8)


class ResidentPatchRequest(BaseModel):
    """Allow-list for owner edits of resident profile, stay, bed, rent, deposit, and ID details.
    Never accepts company_id, kyc_status, approval_status, user_id, or status."""
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    date_of_birth: Optional[str] = None
    gender: Optional[str] = Field(default=None, max_length=30)
    occupation: Optional[str] = Field(default=None, max_length=100)
    emergency_contact_name: Optional[str] = Field(default=None, max_length=150)
    emergency_contact_phone: Optional[str] = Field(default=None, max_length=30)
    house_flat_no: Optional[str] = Field(default=None, max_length=100)
    street: Optional[str] = Field(default=None, max_length=200)
    landmark: Optional[str] = Field(default=None, max_length=200)
    city: Optional[str] = Field(default=None, max_length=100)
    state: Optional[str] = Field(default=None, max_length=100)
    pincode: Optional[str] = Field(default=None, max_length=20)
    check_in_date: Optional[str] = None
    expected_check_out_date: Optional[str] = None
    monthly_rent: Optional[float] = Field(default=None, ge=0, le=99_999_999, allow_inf_nan=False)
    rent_due_day: Optional[int] = Field(default=None, ge=1, le=28)
    security_deposit: Optional[float] = Field(default=None, ge=0, le=99_999_999, allow_inf_nan=False)
    biometric_id: Optional[str] = Field(default=None, max_length=64)
    id_proof_type: Optional[str] = Field(default=None, max_length=50)
    id_proof_number: Optional[str] = Field(default=None, max_length=50)
    # "Assign bed" / "Move bed": the handler validates the bed and frees the old one.
    room_id: Optional[str] = None
    bed_id: Optional[str] = None


def _actor(user: FSUser) -> dict:
    return {"id": user.id, "name": user.full_name}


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
    for field in ("date_of_birth", "check_in_date", "expected_check_out_date"):  # earlier versions stored whatever was typed
        try:
            merged[field] = date.fromisoformat(merged[field][:10]) if merged.get(field) else None
        except ValueError:
            merged[field] = None
    return ResidentDetailRead(**merged)


def _rent(asked: Optional[float], bed_id: Optional[str]) -> float:
    """The rent to start with: what was asked for, or the bed's own."""
    if asked is None and bed_id:
        asked = (repo.get_bed(bed_id) or {}).get("monthly_rent")
    rent = float(asked or 0)
    if not (math.isfinite(rent) and 0 <= rent <= 99_999_999):
        raise BadRequestError("Enter a valid monthly rent.")
    return rent


def _summary(doc: dict) -> ResidentSummary:
    return ResidentSummary(**doc)


def _own_property(property_id: str, current_user: FSUser) -> dict:
    """Loads a property and enforces the hard tenant boundary: nobody touches another company's
    property — the same rule the Postgres path enforces in verify_property_access(). Every
    handler below that takes a property_id or resident_id must go through this (or
    _own_resident) before touching repo data; none of the repo.* lookups filter by company
    themselves."""
    return own_property(property_id, current_user)


def _own_resident(resident_id: str, current_user: FSUser) -> dict:
    """Loads a resident and enforces the same tenant boundary, by company_id on the resident doc."""
    doc = repo.get_resident(resident_id)
    if not owns_record(doc, current_user):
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
            "monthly_rent": _rent(payload.monthly_rent, str(payload.bed_id) if payload.bed_id else None), "security_deposit": payload.security_deposit,
            "check_in_date": payload.check_in_date.isoformat() if payload.check_in_date else None,
            "date_of_birth": payload.date_of_birth.isoformat() if payload.date_of_birth else None,
            "gender": payload.gender, "occupation": payload.occupation,
            "emergency_contact_name": payload.emergency_contact_name, "emergency_contact_phone": payload.emergency_contact_phone,
            "room_id": str(payload.room_id) if payload.room_id else None, "bed_id": str(payload.bed_id) if payload.bed_id else None,
        },
    )
    repo.write_audit("RESIDENT_ONBOARDED", company_id=current_user.company_id, resource_id=doc["id"], actor=_actor(current_user),
                     details={"property_id": doc.get("property_id"), "bed_id": doc.get("bed_id")})
    doc["invite_sent"] = send_resident_welcome_email(doc)
    return APIResponse(success=True, message="Resident onboarded.", data=_detail(doc))


class ImportRequest(BaseModel):
    property_id: str
    csv: str = Field(..., max_length=400_000)
    kyc_deadline_days: Optional[int] = Field(default=None, ge=1, le=60)  # empty: the business's usual number
    no_kyc_deadline: bool = False  # already checked on paper: never paused for KYC


@router.get("/import/template")
def import_template(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = _own_property(property_id, current_user)
    return Response(content=resident_import.template(prop), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="residents_template.csv"'})


@router.post("/import/check", status_code=status.HTTP_200_OK)
def import_check(payload: ImportRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Reads the file and says what is wrong with each row. Writes nothing."""
    result = resident_import.check(_own_property(payload.property_id, current_user), payload.csv)
    result.pop("_plan")
    msg = f"{result['ok']} ready, {result['error']} with problems, {result['already_imported']} already added."
    return APIResponse(success=True, message=msg, data=result)


@router.post("/import", status_code=status.HTTP_200_OK)
def import_residents(payload: ImportRequest, background: BackgroundTasks,
                     current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Adds every resident in the file, or none when any row has a problem. Sending it again is safe."""
    prop = _own_property(payload.property_id, current_user)
    days = None if payload.no_kyc_deadline else payload.kyc_deadline_days or repo.company_kyc_days(current_user.company_id)
    result = resident_import.run(prop, payload.csv, kyc_days=days, actor=_actor(current_user))
    made = result.pop("residents")
    for doc in made:  # the same welcome email "Add resident" sends
        if doc.get("email"):
            background.add_task(send_resident_welcome_email, doc)
    result["invites"] = sum(1 for d in made if d.get("email"))
    return APIResponse(success=True, message=f"{result['imported']} residents added.", data=result)


CURSOR = r"^[A-Za-z0-9_=-]{1,300}$"


@router.get("", response_model=APIResponse[PaginatedData[ResidentSummary]], status_code=status.HTTP_200_OK)
def list_residents(property_id: str = Query(...), status_filter: Optional[str] = Query(None, alias="status"),
                    page: Optional[int] = Query(None, ge=1), page_size: int = Query(100, ge=1, le=500),
                    q: Optional[str] = Query(None, max_length=100), after: Optional[str] = Query(None, pattern=CURSOR),
                    current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Newest first. `q` searches name, phone and room across the whole home. Page with `after` (the
    next_cursor of the page before) or `page`; with neither, the whole home in one reply (older apps)."""
    prop = _own_property(property_id, current_user)
    rows = screens.resident_rows(prop, status_filter, q)
    if rows is None:
        rows = summaries.newest_first([r for r in repo.list_residents(property_id, status=status_filter) if summaries.matches(r, q)])
    size = page_size if page or after else max(len(rows), page_size)
    items, nxt = summaries.page_of(rows, size, after=after, page=page or 1)
    return APIResponse(success=True, message=f"{len(items)} residents.",
                        data=PaginatedData(items=[_summary(d) for d in items], total=len(rows), page=page or 1, page_size=size,
                                           total_pages=max(1, math.ceil(len(rows) / size)), next_cursor=nxt))


@router.get("/pending-approvals", status_code=status.HTTP_200_OK)
def list_pending_resident_approvals(property_id: str = Query(...), paged: bool = Query(False),
                                    page_size: int = Query(50, ge=1, le=200), after: Optional[str] = Query(None, pattern=CURSOR),
                                    current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Newest first. With paged=true: {items, total, next_cursor} one page at a time; else every one (older apps)."""
    prop = _own_property(property_id, current_user)
    rows = screens.resident_rows(prop, "PENDING_APPROVAL")
    if rows is None:
        rows = summaries.newest_first(repo.list_pending_approvals(property_id))
    page, nxt = summaries.page_of(rows, page_size, after=after) if paged else (rows, None)
    out = [_pending_out(d) for d in screens.full_records(page)]
    data = {"items": out, "total": len(rows), "page_size": page_size, "next_cursor": nxt} if paged else out
    return APIResponse(success=True, message=f"{len(rows)} pending.", data=data)


def _pending_out(d: dict) -> dict:
    return {
        # "resident_id" (not "id") -- the owner app's Approvals card uses this to open
        # /approve/[id]; leaving it unset pushed an id-less route the router couldn't match,
        # so every tap landed on "Unmatched Route" and broke navigation from there on.
        "resident_id": d["id"], "full_name": d.get("full_name"), "phone": d.get("phone"), "email": d.get("email"),
        "property_id": d.get("property_id"), "property_name": d.get("property_name"),
        "occupation": d.get("occupation"), "date_of_birth": d.get("date_of_birth"),
        "emergency_contact": d.get("emergency_contact_name"), "registered_at": d.get("created_at"),
        "house_flat_no": d.get("house_flat_no"), "street": d.get("street"), "landmark": d.get("landmark"),
        "city": d.get("city"), "state": d.get("state"), "pincode": d.get("pincode"),
    }


@router.get("/pending-approvals/{resident_id}", status_code=status.HTTP_200_OK)
def get_pending_resident_approval(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """One sign-up, for the approval screen: it opens by id, so the applicant's details never sit in a page
    address (browser history, shared screenshots of the URL bar)."""
    doc = _own_resident(resident_id, current_user)
    if doc.get("status") != "PENDING_APPROVAL":
        raise NotFoundError("This sign-up was already approved or rejected.")
    return APIResponse(success=True, message="Sign-up.", data=_pending_out(doc))


@router.get("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def get_resident_detail(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    detail = _detail(doc)
    detail.kyc_documents = repo.list_kyc_document_types(resident_id)
    return APIResponse(success=True, message="Resident.", data=detail)


@router.patch("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def update_resident_details(resident_id: str, payload: ResidentPatchRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    before = _own_resident(resident_id, current_user)
    if payload.monthly_rent is not None:
        ops.carry_resident_rent(before)  # months that have ended keep the rent they had
    changes = {
        k: v for k, v in payload.model_dump(exclude_unset=True).items()
        if v is not None or k in repo.EDIT_CLEARABLE_FIELDS
    }
    doc = repo.edit_resident(resident_id, changes, actor=_actor(current_user))
    # Which fields changed, never their values: they include ID numbers.
    repo.write_audit("RESIDENT_EDITED", company_id=current_user.company_id, resource_id=resident_id, actor=_actor(current_user),
                     details={"fields": sorted(changes)})
    return APIResponse(success=True, message="Resident updated.", data=_detail(doc))


@router.post("/{resident_id}/approve", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def approve_resident_registration(resident_id: str, payload: ResidentApprovalActionRequest,
                                   current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.approve_resident(
        resident_id, room_id=str(payload.room_id) if payload.room_id else None,
        bed_id=str(payload.bed_id) if payload.bed_id else None,
        monthly_rent=_rent(payload.monthly_rent, str(payload.bed_id) if payload.bed_id else None),
        rent_due_day=int(payload.rent_due_day or 5), check_in_date=payload.check_in_date.isoformat() if payload.check_in_date else None,
    )
    repo.write_audit("SIGNUP_APPROVED", company_id=current_user.company_id, resource_id=resident_id, actor=_actor(current_user),
                     details={"bed_id": doc.get("bed_id"), "monthly_rent": doc.get("monthly_rent")})
    if payload.security_deposit and payload.security_deposit > 0:
        # The deposit typed on the approval screen is money received: hold it now, or move-out refunds nothing.
        held = repo.record_deposit(resident_id, float(payload.security_deposit), note="Deposit received at joining",
                                   actor=_actor(current_user), key=f"approve:{resident_id}")
        doc = {**doc, "security_deposit": held["deposit_held"]}
    doc["invite_sent"] = send_resident_welcome_email(doc)
    return APIResponse(success=True, message="Resident approved.", data=_detail(doc))


@router.post("/{resident_id}/reject", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def reject_resident_registration(resident_id: str, payload: ResidentRejectionActionRequest,
                                  current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    reason = payload.reason.strip()
    if len(reason) < 2:
        raise BadRequestError("Give a reason. It is sent to the applicant.")
    doc = repo.reject_resident(resident_id, reason, actor=_actor(current_user))
    send_signup_rejected_email(doc, reason)
    return APIResponse(success=True, message="Resident rejected.", data=_detail(doc))


@router.get("/{resident_id}/deposit", status_code=status.HTTP_200_OK)
def get_deposit(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    held = float(doc.get("security_deposit") or 0)
    refund = repo.refund_if_leaving(held)
    return APIResponse(success=True, message="Deposit.", data={
        "deposit_held": held, "refund_if_moving_out_today": refund, "retained_by_policy": round(held - refund, 2),
        "refund_percent": settings.DEPOSIT_REFUND_PERCENT,
        "entries": [{"type": e["type"], "amount": e["amount"], "note": e.get("note"), "at": e["created_at"]}
                    for e in repo.list_deposit_entries(doc)],
        # The final settlement, once they have moved out: dues, damage, refund and what they still owe.
        "settlement": repo.get_settlement(resident_id) if doc.get("status") == "CHECKED_OUT" else None,
    })


@router.post("/{resident_id}/deposit", status_code=status.HTTP_200_OK)
def record_deposit(resident_id: str, payload: DepositRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    data = repo.record_deposit(resident_id, float(payload.amount), note=payload.note, actor=_actor(current_user),
                               key=payload.idempotency_key)
    return APIResponse(success=True, message="Deposit recorded.", data=data)


@router.get("/{resident_id}/kyc-document/{doc_type}")
def get_resident_kyc_document(resident_id: str, doc_type: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Matches apps/mobile's kyc-doc.tsx, which fetches this with the owner's bearer token and
    expects the raw image bytes back (not a JSON envelope)."""
    _own_resident(resident_id, current_user)
    normalized = doc_type.strip().lower().replace("-", "_").removesuffix("_file")
    doc = repo.get_kyc_document(resident_id, normalized)
    if not doc:
        raise NotFoundError(f"KYC document '{doc_type}' is not on record for this resident.")
    content = repo.open_photo(doc)
    # Older uploads were stored with whatever type the sender claimed, so go by the bytes themselves.
    kind = sniff_mime(content)
    safe = kind in ("image/jpeg", "image/png", "application/pdf")
    return Response(content=content, media_type=kind if safe else "application/octet-stream",
                    headers={"X-Content-Type-Options": "nosniff", **({} if safe else {"Content-Disposition": "attachment"})})


@router.post("/{resident_id}/access", status_code=status.HTTP_200_OK)
def set_resident_access(resident_id: str, payload: ResidentAccessRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_resident(resident_id, current_user)
    doc = repo.set_resident_access(resident_id, payload.enabled, actor=_actor(current_user))
    return APIResponse(success=True, message="Access updated.", data=_detail(doc))


@router.post("/{resident_id}/set-password", status_code=status.HTTP_200_OK, summary="Owner sets or resets a resident's login password directly")
def set_resident_password(resident_id: str, payload: SetPasswordRequest, request: Request,
                           current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """No-email path for lost-password recovery. Residents choose their own password
    from the emailed code; this is for those without email, or who lost it. Ends their old sessions."""
    # An owner may set passwords for a whole floor on move-in day.
    wait = hit(f"fs-set-password:{current_user.id}", 60, 3600)
    if wait:
        raise TooManyRequestsError(f"Too many password resets. Try again in {wait // 60 + 1} minutes.")
    resident = _own_resident(resident_id, current_user)
    user = repo.link_resident_login(resident_id, payload.password)
    repo.clear_login_locks(user)
    repo.write_audit("RESIDENT_PASSWORD_SET", company_id=resident["company_id"], resource_id=resident_id, actor=_actor(current_user))
    return APIResponse(success=True, message="Password set.", data={})


@router.post("/{resident_id}/resend-invite", status_code=status.HTTP_200_OK, summary="Resend the welcome/invite email")
def resend_invite(resident_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    doc = _own_resident(resident_id, current_user)
    if not doc.get("email"):
        raise BadRequestError("This resident has no email on file.")
    if not doc.get("user_id") or doc.get("status") not in repo.LIVE_STATUSES:
        raise BadRequestError("Only a current resident can be invited.")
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
    # kyc_due_at "" clears the deadline, which also reopens access that was paused for missing KYC.
    patch = {"kyc_status": "VERIFIED", "kyc_due_at": "", "verified_at": datetime.now(timezone.utc).isoformat()}
    if payload.notes:
        patch["kyc_notes"] = payload.notes.strip()
    doc = repo.update_resident(resident_id, patch)
    repo.write_audit("KYC_VERIFIED", company_id=current_user.company_id, resource_id=resident_id, actor=_actor(current_user))
    return APIResponse(success=True, message="KYC verified.", data=_detail(doc))


@router.post("/{resident_id}/kyc/reject", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def reject_resident_kyc(resident_id: str, payload: KycActionRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    before = _own_resident(resident_id, current_user)
    reason = " ".join((payload.notes or "").split())
    if len(reason) < 3:
        raise BadRequestError("Say what is wrong with the documents, e.g. \"PAN photo is blurry\". The resident is sent this.")
    doc = repo.update_resident(resident_id, {
        "kyc_status": "REJECTED",
        "kyc_notes": reason,
        "verified_at": DELETE_FIELD,
        # A fresh deadline: they need time to take new photos, not a lock-out for the owner's rejection.
        "kyc_due_at": repo.kyc_deadline(before["company_id"]),
    })
    repo.write_audit("KYC_REJECTED", company_id=current_user.company_id, resource_id=resident_id, actor=_actor(current_user))
    send_kyc_rejected_email(doc, reason)
    return APIResponse(success=True, message="KYC rejected.", data=_detail(doc))


class UndoRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


@router.post("/{resident_id}/kyc/undo", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def undo_resident_kyc(resident_id: str, payload: UndoRequest, current_user: FSUser = Depends(require_fs_roles("SUPER_ADMIN"))):
    """Owner only: a KYC verified by mistake goes back to waiting for a check, with a fresh deadline."""
    before = _own_resident(resident_id, current_user)
    if before.get("kyc_status") != "VERIFIED":
        raise BadRequestError("Only a verified KYC can be undone.")
    reason = " ".join(payload.reason.split())
    doc = repo.update_resident(resident_id, {"kyc_status": "SUBMITTED", "verified_at": DELETE_FIELD, "kyc_notes": reason,
                                             "kyc_due_at": repo.kyc_deadline(before["company_id"])})
    repo.write_audit("KYC_UNDONE", company_id=current_user.company_id, resource_id=resident_id, actor=_actor(current_user),
                     details={"reason": reason})
    return APIResponse(success=True, message="KYC approval undone.", data=_detail(doc))


@router.post("/{resident_id}/checkout/undo", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK)
def undo_resident_checkout(resident_id: str, payload: UndoRequest, current_user: FSUser = Depends(require_fs_roles("SUPER_ADMIN"))):
    """Owner only: puts back a resident who was moved out by mistake (bed, login, deposit and bills)."""
    _own_resident(resident_id, current_user)
    repo.undo_checkout(resident_id, reason=" ".join(payload.reason.split()), actor=_actor(current_user))
    return APIResponse(success=True, message="Move-out undone. The resident is back in their bed.", data=_detail(repo.get_resident(resident_id)))


class CheckoutRequest(BaseModel):
    damage_charges: float = Field(default=0, ge=0, le=99_999_999, allow_inf_nan=False)
    damage_reason: Optional[str] = Field(default=None, max_length=300)
    force_checkout: bool = False


@router.post("/{resident_id}/checkout", status_code=status.HTTP_200_OK)
def checkout_resident(resident_id: str, payload: CheckoutRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Unpaid dues are the same open bills the resident and "Who owes" see. Refund
    policy matches get_deposit/get_my_deposit: DEPOSIT_REFUND_PERCENT of the held deposit is refundable,
    dues and damage charges come out of that share first. What is left owed stays in "Who owes"."""
    doc = _own_resident(resident_id, current_user)
    if doc.get("status") == "CHECKED_OUT":
        raise BadRequestError("Resident has already been checked out.")
    reason = " ".join((payload.damage_reason or "").split())
    if payload.damage_charges > 0 and len(reason) < 3:
        raise BadRequestError("Say what the damage charge is for, e.g. \"Broken wardrobe door\".")
    ops.carry_resident_rent(doc)
    out = repo.checkout_resident(resident_id, damage=payload.damage_charges, force=payload.force_checkout,
                                 actor=_actor(current_user), damage_reason=reason or None)
    bed_id = out["bed_id"]
    return APIResponse(success=True, message="Resident checked out and bed released.", data={
        "resident_id": resident_id, "status": "CHECKED_OUT", "check_out_date": out["check_out_date"],
        "actual_check_out_date": out["check_out_date"],
        "bed_released": out["bed_released"], "bed_id": bed_id, "bed_number": out["bed_number"], "vacated_bed_id": bed_id,
        "security_deposit": out["deposit_held"], "damage_charges": payload.damage_charges, "unpaid_invoices_total": out["dues"],
        "outstanding_dues": out["dues"], "deposit_refund_amount": out["refund"],
        "net_payable_by_resident": out["still_owed"], "advance_credit": out["advance_credit"],
    })
