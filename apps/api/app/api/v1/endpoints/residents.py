from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
import secrets
from typing import List, Optional
import uuid
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import Response
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.services.file_service import FileService
from app.services.deposit_service import DepositService, compute_exit_settlement
from app.core.clock import today
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.security import get_password_hash
from pydantic import BaseModel, Field

from app.services.audit_service import record_audit_log
from app.services.bed_allocation_service import claim_bed, release_bed, usable_room
from app.services.finance_service import OPEN
from app.dependencies import accessible_property_ids, get_current_user, get_db, require_roles, verify_property_access
from app.models.bed import Bed
from app.models.invoice import Invoice
from app.models.property import Property
from app.models.payment import Payment
from app.models.receipt import Receipt
from app.models.resident import LIVING_STATUSES as LIVING, Resident
from app.models.role import Role
from app.models.room import Room
from app.models.user import User
from app.repositories.resident_repository import ResidentRepository
from app.schemas.common import APIResponse, PaginatedData, sent_changes
from app.schemas.resident import (
    AdminResidentOnboardRequest,
    KYCActionRequest,
    ResidentCheckoutRequest,
    ResidentCheckoutResponse,
    ResidentDetailRead,
    ResidentProfileMeRead,
    ResidentRead,
    ResidentSummary,
    ResidentUpdateRequest,
)
from app.schemas.resident_registration import (
    PendingResidentApprovalItem,
    ResidentApprovalActionRequest,
    ResidentRejectionActionRequest,
)
from app.services.otp_service import normalize_phone
from app.services.property_service import PropertyService


def _login_account(resident: Resident, current_user: User, db: Session) -> Optional[User]:
    """The resident's own login. Refuses a link to a staff, owner or other-company account."""
    user = db.get(User, resident.user_id) if resident.user_id else None
    if user and (user.company_id != current_user.company_id or not user.role or user.role.name != "RESIDENT"):
        raise ConflictError(
            "This resident record is linked to a login that is not a resident account of your company, "
            "so it cannot be changed from here. Please contact support."
        )
    return user


def mask_kyc_number(num: Optional[str]) -> Optional[str]:
    if not num:
        return None
    clean = str(num).strip()
    if len(clean) >= 4:
        return "X" * (len(clean) - 4) + clean[-4:]
    return "****"


def _build_resident_detail(resident: Resident, db: Session) -> ResidentDetailRead:
    user = db.get(User, resident.user_id) if resident.user_id else None
    prop = db.get(Property, resident.property_id) if resident.property_id else None
    room = db.get(Room, resident.room_id) if resident.room_id else None
    bed = db.get(Bed, resident.bed_id) if resident.bed_id else None

    addr_parts = [
        resident.house_flat_no,
        resident.street,
        resident.landmark,
        resident.city,
        resident.state,
    ]
    perm_addr = ", ".join(p for p in addr_parts if p) or None

    detail = ResidentDetailRead(
        id=resident.id,
        user_id=resident.user_id,
        full_name=resident.full_name or (user.full_name if user else None),
        phone=resident.phone or (user.phone if user else None),
        email=resident.email or (user.email if user else None),
        property_id=resident.property_id,
        property_name=prop.name if prop else None,
        room_id=resident.room_id,
        room_number=room.room_number if room else None,
        bed_id=resident.bed_id,
        bed_number=bed.bed_number if bed else None,
        check_in_date=resident.check_in_date,
        expected_check_out_date=resident.expected_check_out_date,
        actual_check_out_date=resident.actual_check_out_date,
        monthly_rent=float(resident.monthly_rent or 0.0),
        rent_due_day=resident.rent_due_day,
        security_deposit=float(resident.security_deposit or 0.0),
        status=resident.status,
        kyc_status=resident.kyc_status or "PENDING",
        id_proof_type=resident.id_proof_type,
        id_proof_number_masked=resident.id_proof_number_masked,
        kyc_document_type=resident.id_proof_type,
        kyc_document_number=resident.id_proof_number_masked,
        date_of_birth=resident.date_of_birth,
        gender=resident.gender,
        occupation=resident.occupation,
        emergency_contact_name=resident.emergency_contact_name or resident.emergency_contact,
        emergency_contact_phone=resident.emergency_contact_phone,
        house_flat_no=resident.house_flat_no,
        street=resident.street,
        landmark=resident.landmark,
        city=resident.city,
        state=resident.state,
        permanent_address=perm_addr,
        pincode=resident.pincode,
        biometric_id=resident.biometric_id,
        verified_at=getattr(resident, "verified_at", None),
        created_at=resident.created_at,
        updated_at=resident.updated_at,
    )
    from app.services import portal_service

    detail.portal_enabled = resident.portal_enabled
    detail.portal_reason = resident.portal_reason
    detail.kyc_due_at = resident.kyc_due_at if resident.kyc_status != "VERIFIED" else None
    detail.kyc_days_left = portal_service.days_left(resident)
    detail.kyc_submitted = portal_service.kyc_submitted(resident)
    detail.kyc_documents = [
        kind for kind in ("aadhaar_front", "aadhaar_back", "pan_card", "passport", "resident_selfie")
        if getattr(resident, f"{kind}_path", None)
    ]
    return detail


router = APIRouter()


@router.get("/me", response_model=APIResponse[ResidentProfileMeRead], status_code=status.HTTP_200_OK)
def get_resident_profile_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieves the authenticated resident's profile and allocated stay details."""
    resident = db.scalar(
        sa.select(Resident).where(Resident.user_id == current_user.id)
    )
    if not resident:
        raise NotFoundError("Resident profile not found for this account.")

    property_record = db.get(Property, resident.property_id)
    room_record = db.get(Room, resident.room_id) if resident.room_id else None
    bed_record = db.get(Bed, resident.bed_id) if resident.bed_id else None

    profile_data = ResidentProfileMeRead(
        resident_id=resident.id,
        user_id=current_user.id,
        full_name=current_user.full_name,
        phone=current_user.phone,
        email=current_user.email,
        property_id=resident.property_id,
        property_name=property_record.name if property_record else "Unknown Property",
        property_address=property_record.address_line1 if property_record else None,
        room_id=resident.room_id,
        room_number=room_record.room_number if room_record else None,
        bed_id=resident.bed_id,
        bed_number=bed_record.bed_number if bed_record else None,
        check_in_date=resident.check_in_date,
        expected_check_out_date=resident.expected_check_out_date,
        monthly_rent=float(resident.monthly_rent),
        security_deposit=float(resident.security_deposit),
        kyc_status=resident.kyc_status,
        status=resident.status,
        approval_status=getattr(current_user, "approval_status", "APPROVED"),
    )

    return APIResponse(
        success=True,
        message="Resident profile retrieved successfully.",
        data=profile_data,
    )


@router.post("", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_201_CREATED, summary="Manually Onboard Resident")
@router.post("/onboard", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_201_CREATED, summary="Manually Onboard Resident")
def onboard_resident(
    payload: AdminResidentOnboardRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Manually onboards a resident into a PG property.
    Creates both User account and Resident profile, assigns room and bed atomically.
    """
    verify_property_access(payload.property_id, current_user, db)

    clean_phone = normalize_phone(payload.phone)
    clean_email = payload.email.strip().lower() if payload.email else None

    # An unapproved self sign-up must not block the owner from adding the real person
    from app.services.phone_claim_service import release

    release(db, clean_phone, clean_email, by_owner=True)

    # Check duplicate phone
    existing_phone = db.scalar(sa.select(User).where(User.phone == clean_phone))
    if existing_phone:
        raise ConflictError(f"A user with phone number '{clean_phone}' already exists.")

    if clean_email:
        existing_email = db.scalar(sa.select(User).where(User.email == clean_email))
        if existing_email:
            raise ConflictError(f"A user with email '{clean_email}' already exists.")

    # Room and Bed validation & atomic allocation
    room_id = payload.room_id
    bed = None
    if payload.bed_id:
        bed = claim_bed(db, payload.bed_id, payload.property_id, room_id=payload.room_id)
        room_id = bed.room_id
    elif payload.room_id:
        usable_room(db, payload.room_id, payload.property_id)

    # Get Resident Role
    resident_role = db.scalar(sa.select(Role).where(Role.name == "RESIDENT"))
    if not resident_role:
        resident_role = Role(name="RESIDENT", display_name="Resident")
        db.add(resident_role)
        db.flush()

    init_password = secrets.token_urlsafe(16)
    user = User(
        company_id=current_user.company_id,
        role_id=resident_role.id,
        full_name=payload.full_name.strip(),
        phone=clean_phone,
        email=clean_email,
        password_hash=get_password_hash(init_password),
        is_active=True,
        is_verified=True,
        approval_status="APPROVED",
    )
    db.add(user)
    db.flush()

    masked_doc = mask_kyc_number(payload.id_proof_number or payload.pan_number)
    rent_val = payload.monthly_rent if payload.monthly_rent is not None else (float(bed.monthly_rent) if bed and bed.monthly_rent else 0.0)

    resident = Resident(
        property_id=payload.property_id,
        room_id=room_id,
        bed_id=payload.bed_id,
        user_id=user.id,
        full_name=payload.full_name.strip(),
        phone=clean_phone,
        email=clean_email,
        date_of_birth=payload.date_of_birth,
        gender=payload.gender,
        occupation=payload.occupation,
        emergency_contact_name=payload.emergency_contact_name,
        emergency_contact_phone=payload.emergency_contact_phone,
        house_flat_no=payload.house_flat_no,
        street=payload.street,
        landmark=payload.landmark,
        city=payload.city,
        state=payload.state,
        pincode=payload.pincode,
        check_in_date=payload.check_in_date or today(),
        monthly_rent=rent_val,
        status="ACTIVE",
        kyc_status="PENDING",
        id_proof_type=payload.id_proof_type,
        id_proof_number_masked=masked_doc,
    )
    DepositService(db).set_agreed(resident, payload.security_deposit)
    db.add(resident)
    db.flush()
    from app.services import portal_service

    portal_service.start_deadline(db, resident)
    db.commit()
    db.refresh(resident)

    invite_sent = _send_invite(db, user, resident)
    data = _build_resident_detail(resident, db)
    data.invite_sent = invite_sent
    return APIResponse(
        success=True,
        message=f"Resident '{resident.full_name}' added."
        + (f" We emailed {clean_email} a code to set their password." if invite_sent else
           " Set a password for them below so they can sign in now."),
        data=data,
    )


def _days_left(r: Resident):
    from app.services import portal_service

    return portal_service.days_left(r)


class AccessSwitch(BaseModel):
    enabled: bool


@router.post("/{resident_id}/access", status_code=status.HTTP_200_OK, summary="Turn a resident's app access on or off")
def set_resident_access(
    resident_id: uuid.UUID,
    payload: AccessSwitch,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Owner's on/off switch. Turning on a resident past their KYC deadline gives them a fresh deadline."""
    from app.services import portal_service

    resident = db.get(Resident, resident_id)
    if not resident:
        raise NotFoundError("Resident not found.")
    verify_property_access(resident.property_id, current_user, db)
    portal_service.set_access(db, resident, payload.enabled)
    record_audit_log(
        db=db, action="RESIDENT_ACCESS_ON" if payload.enabled else "RESIDENT_ACCESS_OFF", resource_type="residents",
        user_id=current_user.id, user_email=current_user.email, user_role=current_user.role.name if current_user.role else None,
        property_id=resident.property_id, resource_id=str(resident.id), details={"kyc_due_at": str(resident.kyc_due_at)},
    )
    db.commit()
    db.refresh(resident)
    left = portal_service.days_left(resident)
    msg = ("App access turned on." + (f" They have {left} days to finish KYC." if left is not None else "")) if payload.enabled else "App access turned off."
    return APIResponse(success=True, message=msg, data=_build_resident_detail(resident, db))


def _send_invite(db: Session, user: User, resident: Resident) -> bool:
    from app.services.otp_service import OTPService

    prop = db.get(Property, resident.property_id)
    return OTPService(db).send_account_invite(user, prop.name if prop else "your PG")


class SetPasswordRequest(BaseModel):
    password: str = Field(..., min_length=8)


@router.post("/{resident_id}/set-password", status_code=status.HTTP_200_OK, summary="Owner sets or resets a resident's login password directly")
def set_resident_password(
    resident_id: uuid.UUID,
    payload: SetPasswordRequest,
    request: Request,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Sets a resident's password without sending any email — the owner shares it with the resident directly.

    This is the no-email path for both initial credentials and lost-password recovery. It fully
    replaces the resident's credential with no resident-side confirmation, so it's rate-limited
    and its audit entry carries the acting admin's IP/user-agent for investigating a compromised
    admin account.
    """
    from app.core.rate_limit import clear_account_failures, hit
    from app.services.auth_service import revoke_all_sessions

    wait = hit(f"set-password:{current_user.id}", 10, 3600)
    if wait:
        raise BadRequestError(f"Too many password resets. Try again in {wait // 60 + 1} minutes.")

    resident = db.get(Resident, resident_id)
    if not resident:
        raise NotFoundError("Resident not found.")
    verify_property_access(resident.property_id, current_user, db)
    user = _login_account(resident, current_user, db)
    if not user:
        raise BadRequestError("This resident has no linked login account.")
    user.password_hash = get_password_hash(payload.password)
    revoke_all_sessions(db, user.id)  # whoever was signed in with the old password is signed out
    clear_account_failures(f"login:{user.id}")  # the new password works at once, after any number of wrong guesses
    record_audit_log(
        db=db, action="RESIDENT_PASSWORD_SET", resource_type="residents",
        user_id=current_user.id, user_email=current_user.email, user_role=current_user.role.name if current_user.role else None,
        property_id=resident.property_id, resource_id=str(resident.id), details={},
        ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"),
    )
    db.commit()
    return APIResponse(success=True, message=f"Password set for {resident.full_name}.", data={"phone": resident.phone})


@router.post("/{resident_id}/send-invite", status_code=status.HTTP_200_OK, summary="Email the resident a code to set their password")
def send_login_invite(
    resident_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """(Re)sends the welcome email with a one-time code so the resident can set their own password."""
    from app.core.rate_limit import hit

    resident = db.get(Resident, resident_id)
    if not resident:
        raise NotFoundError("Resident not found.")
    verify_property_access(resident.property_id, current_user, db)
    user = _login_account(resident, current_user, db)
    if not user or not user.email:
        raise BadRequestError("Add the resident's email address first.")
    if not user.is_active or resident.status not in ("ACTIVE", "NOTICE_PERIOD"):
        raise BadRequestError("This resident has moved out or is not active.")
    wait = hit(f"invite:{resident_id}", 3, 3600)
    if wait:
        raise BadRequestError(f"Invite already sent several times. Try again in {wait // 60 + 1} minutes.")
    if not _send_invite(db, user, resident):
        raise BadRequestError("The email could not be sent right now. Please try again in a few minutes.")
    return APIResponse(success=True, message=f"Login invite sent to {user.email}.", data={"email": user.email})


@router.get("", response_model=APIResponse[PaginatedData[ResidentSummary]], status_code=status.HTTP_200_OK, summary="List Residents")
def list_residents(
    property_id: Optional[uuid.UUID] = Query(None, description="Property ID filter"),
    status: Optional[str] = Query(None, description="Resident status filter (ACTIVE, NOTICE_PERIOD, CHECKED_OUT)"),
    kyc_status: Optional[str] = Query(None, description="KYC status filter (PENDING, VERIFIED, REJECTED)"),
    search: Optional[str] = Query(None, description="Search by resident name or phone"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF")),
    db: Session = Depends(get_db),
):
    """Lists residents across one or all accessible properties with pagination and filtering."""
    query = sa.select(Resident)
    if property_id:
        verify_property_access(property_id, current_user, db)
        query = query.where(Resident.property_id == property_id)
    else:
        accessible_props = PropertyService(db).get_accessible_properties(current_user)
        accessible_ids = [p.id for p in accessible_props]
        query = query.where(Resident.property_id.in_(accessible_ids))

    if status:
        query = query.where(Resident.status == status.upper())
    if kyc_status:
        query = query.where(Resident.kyc_status == kyc_status.upper())
    if search:
        s_clean = f"%{search.strip()}%"
        query = query.join(User, Resident.user_id == User.id).where(
            sa.or_(
                User.full_name.ilike(s_clean),
                User.phone.ilike(s_clean),
            )
        )

    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    offset = (page - 1) * page_size
    residents = db.scalars(
        query.order_by(Resident.created_at.desc()).offset(offset).limit(page_size)
    ).all()

    summaries = []
    for r in residents:
        user = db.get(User, r.user_id) if r.user_id else None
        room = db.get(Room, r.room_id) if r.room_id else None
        bed = db.get(Bed, r.bed_id) if r.bed_id else None
        summaries.append(
            ResidentSummary(
                id=r.id,
                user_id=r.user_id,
                property_id=r.property_id,
                full_name=r.full_name or (user.full_name if user else None),
                phone=r.phone or (user.phone if user else None),
                room_number=room.room_number if room else None,
                bed_number=bed.bed_number if bed else None,
                check_in_date=r.check_in_date,
                kyc_status=r.kyc_status or "PENDING",
                status=r.status,
                approval_status=user.approval_status if user else "APPROVED",
                portal_enabled=r.portal_enabled,
                kyc_days_left=_days_left(r),
            )
        )

    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return APIResponse(
        success=True,
        message=f"Retrieved {len(summaries)} residents.",
        data=PaginatedData(
            items=summaries,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/pending-approvals",
    response_model=APIResponse[PaginatedData[PendingResidentApprovalItem]],
    status_code=status.HTTP_200_OK,
)
def list_pending_resident_approvals(
    property_id: Optional[uuid.UUID] = Query(None, description="Filter by property ID"),
    search: Optional[str] = Query(None, description="Search by resident name, phone or email"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Lists resident registrations waiting for administrator approval.
    Enforces property access control for property managers and company boundary for owners.
    """
    query = (
        sa.select(Resident, User, Property)
        .join(User, Resident.user_id == User.id)
        .join(Property, Resident.property_id == Property.id)
        .where(
            Resident.status.in_(("PENDING_APPROVAL", "PENDING")),
            User.approval_status.in_(("PENDING_APPROVAL", "PENDING")),
        )
    )

    query = query.where(Resident.property_id.in_(accessible_property_ids(current_user, db)))

    if property_id:
        verify_property_access(property_id, current_user, db)
        query = query.where(Resident.property_id == property_id)

    if search and search.strip():
        s = f"%{search.strip().lower()}%"
        query = query.where(
            sa.or_(
                sa.func.lower(User.full_name).ilike(s),
                sa.func.lower(User.email).ilike(s),
                User.phone.ilike(s),
            )
        )

    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    offset = (page - 1) * page_size
    records = db.execute(
        query.order_by(Resident.created_at.desc()).offset(offset).limit(page_size)
    ).all()

    items = [
        PendingResidentApprovalItem(
            resident_id=r.id,
            user_id=u.id,
            full_name=u.full_name,
            phone=u.phone,
            email=u.email,
            property_id=p.id,
            property_name=p.name,
            status=r.status,
            approval_status=u.approval_status,
            registered_at=r.created_at,
            date_of_birth=r.date_of_birth,
            gender=r.gender,
            occupation=r.occupation,
            emergency_contact=r.emergency_contact,
            house_flat_no=r.house_flat_no,
            street=r.street,
            landmark=r.landmark,
            city=r.city,
            state=r.state,
            pincode=r.pincode,
            verification_method=r.verification_method,
            aadhaar_front_path=f"/api/v1/residents/{r.id}/kyc-document/aadhaar_front" if r.aadhaar_front_path else None,
            aadhaar_back_path=f"/api/v1/residents/{r.id}/kyc-document/aadhaar_back" if r.aadhaar_back_path else None,
            pan_card_path=f"/api/v1/residents/{r.id}/kyc-document/pan_card" if r.pan_card_path else None,
            passport_path=f"/api/v1/residents/{r.id}/kyc-document/passport" if r.passport_path else None,
            resident_selfie_path=f"/api/v1/residents/{r.id}/kyc-document/resident_selfie" if r.resident_selfie_path else None,
        )
        for r, u, p in records
    ]
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return APIResponse(
        success=True,
        message=f"Retrieved {len(items)} pending resident approvals.",
        data=PaginatedData(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        ),
    )


@router.post(
    "/{resident_id}/approve",
    response_model=APIResponse[ResidentRead],
    status_code=status.HTTP_200_OK,
)
def approve_resident_registration(
    resident_id: uuid.UUID,
    payload: ResidentApprovalActionRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Approves a pending resident registration, activating both User and Resident accounts.
    Enforces admin authorization, property access boundaries, self-approval prevention,
    and optional room/bed assignment.
    """
    from app.services.audit_service import record_audit_log

    resident = db.scalar(
        sa.select(Resident).where(Resident.id == resident_id).with_for_update()
    )
    if not resident:
        raise NotFoundError("Resident record not found.")

    # Property authorization check
    verify_property_access(resident.property_id, current_user, db)

    # Self-approval check
    if resident.user_id == current_user.id:
        raise PermissionDeniedError("Administrators cannot approve their own resident registrations.")

    # State validation
    if resident.status not in ("PENDING_APPROVAL", "PENDING"):
        raise BadRequestError(
            f"Resident is not pending approval (current status: '{resident.status}')."
        )

    user = _login_account(resident, current_user, db)
    if not user:
        raise NotFoundError("User record linked to resident not found.")

    # Handle optional room/bed allocation
    if payload.bed_id:
        bed = claim_bed(
            db, payload.bed_id, resident.property_id, room_id=payload.room_id, resident_id=resident.id
        )
        resident.room_id = bed.room_id
        resident.bed_id = bed.id
        if payload.monthly_rent is None and not resident.monthly_rent:
            resident.monthly_rent = bed.monthly_rent or 0  # same as a resident the owner adds
    elif payload.room_id:
        resident.room_id = usable_room(db, payload.room_id, resident.property_id).id

    if payload.monthly_rent is not None:
        resident.monthly_rent = payload.monthly_rent
    if payload.rent_due_day is not None:
        resident.rent_due_day = payload.rent_due_day
    if payload.security_deposit is not None:
        DepositService(db).set_agreed(resident, payload.security_deposit)
    if payload.check_in_date is not None:
        resident.check_in_date = payload.check_in_date

    # Transition states atomically
    resident.status = "ACTIVE"
    from app.services import portal_service

    if portal_service.kyc_submitted(resident):
        resident.kyc_status = "VERIFIED"
        resident.verified_by_id = current_user.id
        resident.verified_at = datetime.now(timezone.utc)
        resident.kyc_due_at = None
    else:  # signed up with "add ID photos later": same KYC window as residents the owner adds
        resident.kyc_status = "PENDING"
        portal_service.start_deadline(db, resident)
    user.approval_status = "APPROVED"
    user.is_active = True
    user.is_verified = True

    try:
        db.commit()
    except sa.exc.IntegrityError as exc:
        db.rollback()
        err_msg = str(exc.orig if hasattr(exc, "orig") else exc).lower()
        if "ix_residents_bed_id" in err_msg or "uq_active_resident_bed" in err_msg or "bed_id" in err_msg:
            raise ConflictError("The selected bed is already occupied by another active resident.") from exc
        if "ix_residents_user_id" in err_msg or "user_id" in err_msg:
            raise ConflictError("This resident user account is already active or assigned.") from exc
        raise
    db.refresh(resident)
    db.refresh(user)

    # Audit log
    record_audit_log(
        db=db,
        action="RESIDENT_REGISTRATION_APPROVED",
        resource_type="resident",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name,
        company_id=current_user.company_id,
        property_id=resident.property_id,
        resource_id=str(resident.id),
        details={
            "resident_user_id": str(resident.user_id),
            "resident_phone": user.phone,
            "room_id": str(resident.room_id) if resident.room_id else None,
            "bed_id": str(resident.bed_id) if resident.bed_id else None,
            "acting_admin": current_user.email,
        },
    )

    # Notifications (in-app and email) - fail-safe
    from app.services.notification_service import NotificationService
    from app.services.email_service import EmailService
    from app.core.logging import logger

    prop = db.get(Property, resident.property_id)
    prop_name = prop.name if prop else "PG Property"

    room_name = None
    if resident.room_id:
        r_obj = db.get(Room, resident.room_id)
        if r_obj:
            room_name = r_obj.room_number

    bed_name = None
    if resident.bed_id:
        b_obj = db.get(Bed, resident.bed_id)
        if b_obj:
            bed_name = b_obj.bed_number

    try:
        NotificationService(db).dispatch(
            user_id=user.id,
            title="Registration Approved",
            body=f"Your registration for {prop_name} has been approved. You can now log in using your registered phone number and email OTP.",
            channel="IN_APP",
        )
    except Exception as err:
        logger.warning(f"Failed to queue in-app approval notification for user {user.id}: {err}")

    if user.email:
        try:
            EmailService().send_resident_approval_notification(
                to_email=user.email,
                resident_name=user.full_name,
                property_name=prop_name,
                room_number=room_name,
                bed_number=bed_name,
            )
        except Exception as err:
            logger.warning(f"Failed to send approval email to {user.email}: {err}")

    return APIResponse(
        success=True,
        message="Resident registration approved successfully.",
        data=ResidentRead.model_validate(resident),
    )


@router.post(
    "/{resident_id}/reject",
    response_model=APIResponse[dict],
    status_code=status.HTTP_200_OK,
)
def reject_resident_registration(
    resident_id: uuid.UUID,
    payload: ResidentRejectionActionRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Rejects a pending resident registration. Deactivates user account and logs reason.
    """
    from app.services.audit_service import record_audit_log

    if not payload.reason or not payload.reason.strip():
        raise BadRequestError("A non-empty rejection reason is required.")

    resident = db.scalar(
        sa.select(Resident).where(Resident.id == resident_id).with_for_update().execution_options(populate_existing=True)
    )
    if not resident:
        raise NotFoundError("Resident record not found.")

    verify_property_access(resident.property_id, current_user, db)

    if resident.user_id == current_user.id:
        raise PermissionDeniedError("Administrators cannot reject their own accounts.")

    if resident.status not in ("PENDING_APPROVAL", "PENDING"):
        raise BadRequestError(
            f"Resident is not pending approval (current status: '{resident.status}')."
        )

    user = _login_account(resident, current_user, db)
    if not user:
        raise NotFoundError("User record linked to resident not found.")

    resident.status = "REJECTED"
    resident.kyc_status = "REJECTED"
    resident.kyc_notes = payload.reason.strip()
    resident.verified_by_id = current_user.id
    resident.verified_at = datetime.now(timezone.utc)
    user.approval_status = "REJECTED"
    user.is_active = False

    db.commit()
    db.refresh(resident)
    db.refresh(user)

    # Audit log with safe rejection reason
    record_audit_log(
        db=db,
        action="RESIDENT_REGISTRATION_REJECTED",
        resource_type="resident",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name,
        company_id=current_user.company_id,
        property_id=resident.property_id,
        resource_id=str(resident.id),
        details={
            "resident_user_id": str(resident.user_id),
            "reason": payload.reason.strip(),
            "acting_admin": current_user.email,
        },
    )

    # Notifications (in-app and email) - fail-safe
    from app.services.notification_service import NotificationService
    from app.services.email_service import EmailService
    from app.core.logging import logger

    prop = db.get(Property, resident.property_id)
    prop_name = prop.name if prop else "PG Property"

    try:
        NotificationService(db).dispatch(
            user_id=user.id,
            title="Registration Update",
            body=f"Your registration for {prop_name} was rejected: {payload.reason.strip()}",
            channel="IN_APP",
        )
    except Exception as err:
        logger.warning(f"Failed to queue in-app rejection notification for user {user.id}: {err}")

    if user.email:
        try:
            EmailService().send_resident_rejection_notification(
                to_email=user.email,
                resident_name=user.full_name,
                property_name=prop_name,
                reason=payload.reason.strip(),
            )
        except Exception as err:
            logger.warning(f"Failed to send rejection email to {user.email}: {err}")

    return APIResponse(
        success=True,
        message="Resident registration rejected successfully.",
        data={
            "resident_id": str(resident.id),
            "status": "REJECTED",
            "approval_status": "REJECTED",
            "kyc_status": "REJECTED",
            "reason": payload.reason.strip(),
        },
    )


def _pay_bills_from_deposit(db: Session, bills: List[Invoice], covered: Decimal) -> None:
    """Records the part of the deposit kept for unpaid bills as payments on those bills, oldest first.

    Without this they would stay unpaid in full and the owner would collect the same money twice."""
    now = datetime.now(timezone.utc)
    for bill in bills:
        amount = min(covered, Decimal(str(bill.amount)) - Decimal(str(bill.paid_amount)))
        if amount <= 0:
            continue
        covered -= amount
        payment = Payment(
            property_id=bill.property_id, invoice_id=bill.id, resident_id=bill.resident_id,
            payment_number=f"PAY-DEP-{uuid.uuid4().hex[:14].upper()}", amount=amount, payment_mode="DEPOSIT",
            status="PAID", paid_at=now, notes="Taken from the security deposit on move-out",
        )
        db.add(payment)
        db.flush()
        db.add(Receipt(
            payment_id=payment.id, invoice_id=bill.id, amount=amount, issued_at=now,
            receipt_number=f"RCT-DEP-{uuid.uuid4().hex[:14].upper()}",
        ))
        bill.paid_amount = Decimal(str(bill.paid_amount)) + amount
        bill.status = "PAID" if bill.paid_amount >= Decimal(str(bill.amount)) else "PARTIALLY_PAID"


@router.post(
    "/{resident_id}/checkout",
    response_model=APIResponse[ResidentCheckoutResponse],
    status_code=status.HTTP_200_OK,
)
def checkout_resident(
    resident_id: uuid.UUID,
    payload: ResidentCheckoutRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Settles and checks out an active resident.
    Reconciles outstanding invoices against security deposit, releases allocated bed,
    and transitions resident status to CHECKED_OUT.
    """
    resident = db.scalar(
        sa.select(Resident).where(Resident.id == resident_id).with_for_update().execution_options(populate_existing=True)
    )
    if not resident:
        raise NotFoundError("Resident record not found.")

    verify_property_access(resident.property_id, current_user, db)

    if resident.status == "CHECKED_OUT":
        raise BadRequestError("Resident has already been checked out.")
    if resident.status not in LIVING:
        raise BadRequestError("Only a current resident can be checked out.")

    # 1. Sum unpaid invoice balances
    unpaid_invoices = db.scalars(
        sa.select(Invoice).where(
            Invoice.resident_id == resident.id,
            Invoice.status.in_(OPEN),
        )
        .order_by(Invoice.due_date, Invoice.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    claimed = db.scalar(sa.select(sa.func.sum(Payment.amount)).where(
        Payment.resident_id == resident.id, Payment.status == "PENDING_VERIFICATION", Payment.utr_number.is_not(None)))
    if claimed:  # taking it from the deposit as well would charge them twice
        raise ConflictError(f"INR {claimed:,.2f} paid by UPI is waiting for you to check. "
                            "Confirm or reject it in Payments first, then check them out.")
    unpaid_dues = sum((Decimal(str(inv.amount)) - Decimal(str(inv.paid_amount)) for inv in unpaid_invoices), Decimal("0.00"))
    damage_charges = payload.damage_charges or Decimal("0.00")

    # Owner policy: a fixed share (default 50%) of the deposit is refundable regardless of stay length;
    # unpaid dues and damages come out of that refundable share.
    deposit_service = DepositService(db)
    held = deposit_service.held(resident)
    preview = compute_exit_settlement(held, unpaid_dues, damage_charges)
    if preview.net_payable_by_resident > 0 and not payload.force_checkout:
        raise ConflictError(
            f"Resident has outstanding balance of INR {float(preview.net_payable_by_resident):,.2f} exceeding the "
            f"refundable deposit. Please collect outstanding dues or enable force_checkout=true."
        )
    settlement = deposit_service.settle_exit(resident, current_user.company_id, unpaid_dues, damage_charges, current_user.id)
    _pay_bills_from_deposit(db, unpaid_invoices, min(settlement.deducted_from_deposit, unpaid_dues))
    deposit = settlement.deposit_held
    total_deductions = settlement.deductions
    refund_amount = settlement.refund
    net_payable_by_resident = settlement.net_payable_by_resident

    # 2. Release allocated bed
    bed_released = False
    bed_number = None
    old_bed_id = resident.bed_id
    if resident.bed_id:
        bed = release_bed(db, resident.bed_id)
        if bed:
            bed_number = bed.bed_number
            bed_released = True
        resident.bed_id = None

    # 3. Transition resident and user state
    checkout_dt = payload.check_out_date or payload.expected_check_out_date or today()
    resident.status = "CHECKED_OUT"
    resident.biometric_id = None  # the machine can give this fingerprint number to the next person
    resident.expected_check_out_date = checkout_dt
    resident.actual_check_out_date = checkout_dt

    user = db.get(User, resident.user_id)
    # A badly linked record must not be able to switch off an owner's or another company's login.
    if user and user.company_id == current_user.company_id and user.role.name == "RESIDENT":
        user.is_active = False

    db.commit()
    db.refresh(resident)

    summary_msg = (
        f"Resident checked out successfully. Bed {bed_number or 'N/A'} released. "
        f"Deposit: INR {float(deposit):,.2f}, Deductions: INR {float(total_deductions):,.2f}, "
        f"Refund: INR {float(refund_amount):,.2f}."
    )

    record_audit_log(
        db=db,
        action="RESIDENT_CHECKOUT",
        resource_type="resident",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name,
        property_id=resident.property_id,
        resource_id=str(resident.id),
        details={
            "check_out_date": str(checkout_dt),
            "bed_released": bed_released,
            "bed_id": str(old_bed_id) if old_bed_id else None,
            "security_deposit": float(deposit),
            "damage_charges": float(damage_charges),
            "unpaid_dues": float(unpaid_dues),
            "refund_amount": float(refund_amount),
            "forfeited_by_policy": float(settlement.forfeited),
            "net_payable_by_resident": float(net_payable_by_resident),
        },
    )

    return APIResponse(
        success=True,
        message="Resident checked out and bed released successfully.",
        data=ResidentCheckoutResponse(
            resident_id=resident.id,
            status=resident.status,
            check_out_date=checkout_dt,
            actual_check_out_date=checkout_dt,
            bed_released=bed_released,
            bed_id=old_bed_id,
            bed_number=bed_number,
            vacated_bed_id=old_bed_id,
            security_deposit=float(deposit),
            damage_charges=float(damage_charges),
            unpaid_invoices_total=float(unpaid_dues),
            outstanding_dues=float(unpaid_dues),
            deposit_refund_amount=float(refund_amount),
            net_payable_by_resident=float(net_payable_by_resident),
            summary=summary_msg,
            message=summary_msg,
        ),
    )


@router.get("/announcements", status_code=status.HTTP_200_OK)
def list_resident_announcements(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns active announcements for the resident's assigned property and company-wide."""
    from app.models.announcement import Announcement
    from app.schemas.announcement import AnnouncementRead

    query = db.query(Announcement).filter(
        Announcement.company_id == current_user.company_id,
        Announcement.is_active == True,
    )
    if current_user.role and current_user.role.name == "RESIDENT":
        res_profile = current_user.resident_profile
        if not res_profile or not res_profile.property_id:
            return {"success": True, "message": "No property assigned.", "data": []}
        query = query.filter(
            sa.or_(
                Announcement.property_id == res_profile.property_id,
                Announcement.property_id.is_(None),
            )
        )

    announcements = query.order_by(Announcement.created_at.desc()).all()
    items = []
    for a in announcements:
        prop_name = "All Properties"
        if a.property_id:
            p = db.get(Property, a.property_id)
            if p:
                prop_name = p.name
        created_by_name = None
        if a.created_by_user_id:
            u = db.get(User, a.created_by_user_id)
            if u:
                created_by_name = u.full_name or u.email

        items.append(
            AnnouncementRead(
                id=a.id,
                company_id=a.company_id,
                property_id=a.property_id,
                property_name=prop_name,
                created_by_user_id=a.created_by_user_id,
                created_by_name=created_by_name,
                title=a.title,
                content=a.content,
                is_active=a.is_active,
                created_at=a.created_at,
                updated_at=a.updated_at,
            )
        )

    return {
        "success": True,
        "message": f"Retrieved {len(items)} active announcements.",
        "data": [item.model_dump() for item in items],
    }


@router.get("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK, summary="Get Resident Details")
def get_resident_detail(
    resident_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieves full resident profile, allocation details, and masked KYC status."""
    resident = db.scalar(sa.select(Resident).where(Resident.id == resident_id))
    if not resident:
        raise NotFoundError("Resident record not found.")
    verify_property_access(resident.property_id, current_user, db)

    # Resident accounts can only view their own resident profile details
    if current_user.role.name == "RESIDENT" and resident.user_id != current_user.id:
        raise PermissionDeniedError("Resident accounts may only access their own profile details.")

    return APIResponse(
        success=True,
        message="Resident details retrieved.",
        data=_build_resident_detail(resident, db),
    )


def _move_back_in(db: Session, resident: Resident, login: Optional[User]) -> None:
    """Undoes a move-out, so the person can sign in again and counts as living here."""
    from app.services import portal_service

    if login and login.phone.startswith("released-"):
        raise ConflictError("This person has been added again since they moved out. Use their newer record.")
    if login:
        login.is_active = True
    resident.actual_check_out_date = resident.expected_check_out_date = None
    portal_service.start_deadline(db, resident)


@router.patch("/{resident_id}", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK, summary="Update Resident Details")
def update_resident_details(
    resident_id: uuid.UUID,
    payload: ResidentUpdateRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Updates resident profile, contacts, rent, or handles room/bed reallocation."""
    resident = db.scalar(
        sa.select(Resident).where(Resident.id == resident_id).with_for_update().execution_options(populate_existing=True)
    )
    if not resident:
        raise NotFoundError("Resident record not found.")
    verify_property_access(resident.property_id, current_user, db)

    update_dict = sent_changes(payload, Resident)
    changed_fields = sorted(update_dict)
    old_status = resident.status

    # Name, phone and email live on the login account, so it has to be this company's resident account.
    edits_login = any(update_dict.get(f) for f in ("full_name", "name", "phone", "email"))
    user = _login_account(resident, current_user, db) if edits_login else None

    new_status = (update_dict.pop("status", None) or resident.status).strip().upper()
    if new_status != resident.status:
        if new_status == "CHECKED_OUT":
            raise BadRequestError("Use check-out to move a resident out, so their dues and deposit are settled.")
        if new_status not in LIVING or resident.status not in (*LIVING, "CHECKED_OUT"):
            raise BadRequestError(f"A resident cannot be changed from '{resident.status}' to '{new_status}' here.")
        if resident.status == "CHECKED_OUT":
            _move_back_in(db, resident, _login_account(resident, current_user, db))
        resident.status = new_status

    # Reallocation logic
    new_room_id = update_dict.pop("room_id", None)
    if "bed_id" in update_dict:
        new_bed_id = update_dict.pop("bed_id")
        if new_bed_id != resident.bed_id:
            old_bed_id = resident.bed_id
            if new_bed_id is not None:
                if resident.status in ("CHECKED_OUT", "REJECTED"):
                    raise BadRequestError("This resident is not living here, so they cannot be given a bed.")
                new_bed = claim_bed(
                    db, new_bed_id, resident.property_id, room_id=new_room_id, resident_id=resident.id
                )
                resident.room_id = new_bed.room_id
            elif new_room_id:
                resident.room_id = usable_room(db, new_room_id, resident.property_id).id
            resident.bed_id = new_bed_id
            if old_bed_id:
                release_bed(db, old_bed_id)
    elif new_room_id and new_room_id != resident.room_id:
        if resident.bed_id:
            raise BadRequestError("Choose a bed in the new room to move this resident.")
        resident.room_id = usable_room(db, new_room_id, resident.property_id).id
    elif "room_id" in payload.model_fields_set and new_room_id is None and not resident.bed_id:
        resident.room_id = None

    full_name_val = update_dict.pop("full_name", None) or update_dict.pop("name", None)
    if full_name_val and str(full_name_val).strip():
        clean_name = str(full_name_val).strip()
        resident.full_name = clean_name
        if user:
            user.full_name = clean_name

    phone_val = update_dict.pop("phone", None)
    if phone_val and str(phone_val).strip():
        clean_p = normalize_phone(str(phone_val))
        from app.services.phone_claim_service import release

        release(db, clean_p, None, by_owner=True, keep=resident.user_id)
        if user and db.scalar(sa.select(User.id).where(User.phone == clean_p, User.id != user.id)):
            raise ConflictError("Another account already uses this mobile number.")
        resident.phone = clean_p
        if user:
            user.phone = clean_p

    email_val = update_dict.pop("email", None)
    if email_val is not None and str(email_val).strip():
        import re as _re

        clean_e = str(email_val).strip().lower()
        if not _re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+", clean_e):
            raise BadRequestError("Check the email address.")
        if user and db.scalar(sa.select(User.id).where(sa.func.lower(User.email) == clean_e, User.id != user.id)):
            raise ConflictError("Another account already uses this email address.")
        resident.email = clean_e
        if user:
            user.email = clean_e

    id_proof_type_val = update_dict.pop("id_proof_type", None) if "id_proof_type" in update_dict else ...
    if id_proof_type_val is not ...:
        clean_type = str(id_proof_type_val).strip().upper() if id_proof_type_val is not None else ""
        if clean_type:
            if clean_type not in {"AADHAAR", "PAN", "PASSPORT", "DRIVING_LICENSE", "VOTER_ID"}:
                raise BadRequestError("Invalid ID proof type.")
            resident.id_proof_type = clean_type
        else:
            resident.id_proof_type = None

    id_proof_number_val = update_dict.pop("id_proof_number", None)
    if id_proof_number_val is not None and str(id_proof_number_val).strip():
        resident.id_proof_number_masked = mask_kyc_number(str(id_proof_number_val).strip())

    if "pincode" in update_dict:
        import re as _re

        pin_val = update_dict.pop("pincode")
        clean_pin = str(pin_val).strip() if pin_val is not None else ""
        if clean_pin:
            if not _re.fullmatch(r"\d{6}", clean_pin):
                raise BadRequestError("PIN code must be 6 digits.")
            resident.pincode = clean_pin
        else:
            resident.pincode = None

    if "emergency_contact_phone" in update_dict:
        ecp_val = update_dict.pop("emergency_contact_phone")
        clean_ecp = str(ecp_val).strip() if ecp_val is not None else ""
        resident.emergency_contact_phone = normalize_phone(clean_ecp) if clean_ecp else None

    if "date_of_birth" in update_dict:
        dob_date = update_dict.pop("date_of_birth")
        if dob_date is not None and not (date(1900, 1, 1) <= dob_date <= today()):
            raise BadRequestError("Please check the date of birth.")
        resident.date_of_birth = dob_date

    if "check_in_date" in update_dict:
        cid_val = update_dict.pop("check_in_date")
        if cid_val is not None:
            resident.check_in_date = cid_val

    address_val = update_dict.pop("address", None)
    if address_val and str(address_val).strip():
        resident.street = str(address_val).strip()

    em_val = update_dict.pop("emergency_contact", None)
    if em_val and str(em_val).strip():
        clean_em = str(em_val).strip()
        resident.emergency_contact = clean_em
        resident.emergency_contact_phone = clean_em

    rent_val = update_dict.pop("rent", None)
    if rent_val is not None:
        resident.monthly_rent = float(rent_val)

    deposit_val = update_dict.pop("deposit", None)
    if deposit_val is None:
        deposit_val = update_dict.get("security_deposit")
    update_dict.pop("security_deposit", None)
    if deposit_val is not None:
        DepositService(db).set_agreed(resident, deposit_val)

    dob_val = update_dict.pop("dob", None)
    if dob_val and isinstance(dob_val, str) and dob_val.strip():
        try:
            if "/" in dob_val:
                p = dob_val.split("/")
                if len(p) == 3:
                    resident.date_of_birth = date(int(p[2]), int(p[1]), int(p[0]))
            elif "-" in dob_val:
                p = dob_val.split("-")
                if len(p) == 3:
                    resident.date_of_birth = date(int(p[0]), int(p[1]), int(p[2]))
        except Exception:
            pass

    for f, v in update_dict.items():
        if hasattr(resident, f):
            if isinstance(v, str):
                v = v.strip() or None
            setattr(resident, f, v)

    record_audit_log(
        db=db, action="RESIDENT_UPDATED", resource_type="residents",
        user_id=current_user.id, user_email=current_user.email, user_role=current_user.role.name if current_user.role else None,
        company_id=current_user.company_id, property_id=resident.property_id, resource_id=str(resident.id),
        details={"updated_fields": changed_fields, "old_status": old_status, "new_status": resident.status}, commit=False,
    )
    db.commit()
    db.refresh(resident)

    return APIResponse(
        success=True,
        message="Resident profile updated successfully.",
        data=_build_resident_detail(resident, db),
    )


@router.post("/{resident_id}/kyc/verify", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK, summary="Verify Resident KYC")
def verify_resident_kyc(
    resident_id: uuid.UUID,
    payload: KYCActionRequest = KYCActionRequest(),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Marks resident KYC documentation as verified."""
    resident = db.scalar(sa.select(Resident).where(Resident.id == resident_id))
    if not resident:
        raise NotFoundError("Resident record not found.")
    verify_property_access(resident.property_id, current_user, db)

    resident.kyc_status = "VERIFIED"
    resident.verified_at = datetime.now(timezone.utc)
    resident.verified_by_id = current_user.id
    from app.services import portal_service

    portal_service.on_kyc_verified(resident)
    if payload.notes:
        resident.kyc_notes = payload.notes.strip()

    record_audit_log(
        db=db, action="RESIDENT_KYC_VERIFIED", resource_type="residents",
        user_id=current_user.id, user_email=current_user.email, user_role=current_user.role.name if current_user.role else None,
        property_id=resident.property_id, resource_id=str(resident.id), details={"notes": payload.notes} if payload.notes else {},
    )
    db.commit()
    db.refresh(resident)

    return APIResponse(
        success=True,
        message=f"KYC for resident '{resident.full_name}' verified successfully.",
        data=_build_resident_detail(resident, db),
    )


@router.post("/{resident_id}/kyc/reject", response_model=APIResponse[ResidentDetailRead], status_code=status.HTTP_200_OK, summary="Reject Resident KYC")
def reject_resident_kyc(
    resident_id: uuid.UUID,
    payload: KYCActionRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Rejects resident KYC with required rejection notes."""
    resident = db.scalar(sa.select(Resident).where(Resident.id == resident_id))
    if not resident:
        raise NotFoundError("Resident record not found.")
    verify_property_access(resident.property_id, current_user, db)

    prior_verified_by = resident.verified_by_id
    prior_verified_at = resident.verified_at
    resident.kyc_status = "REJECTED"
    resident.kyc_notes = payload.notes.strip() if payload.notes else "KYC rejected by administrator."
    resident.verified_at = None
    resident.verified_by_id = None

    record_audit_log(
        db=db, action="RESIDENT_KYC_REJECTED", resource_type="residents",
        user_id=current_user.id, user_email=current_user.email, user_role=current_user.role.name if current_user.role else None,
        property_id=resident.property_id, resource_id=str(resident.id),
        details={
            "notes": resident.kyc_notes,
            "prior_verified_by_id": str(prior_verified_by) if prior_verified_by else None,
            "prior_verified_at": prior_verified_at.isoformat() if prior_verified_at else None,
        },
    )
    db.commit()
    db.refresh(resident)

    return APIResponse(
        success=True,
        message=f"KYC for resident '{resident.full_name}' rejected.",
        data=_build_resident_detail(resident, db),
    )


@router.post(
    "/{resident_id}/verify-kyc",
    response_model=APIResponse[ResidentDetailRead],
    status_code=status.HTTP_200_OK,
    summary="Verify Resident KYC (Alias)",
    include_in_schema=False,
)
def verify_resident_kyc_alias(
    resident_id: uuid.UUID,
    payload: KYCActionRequest = KYCActionRequest(),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Direct alias for verify KYC."""
    return verify_resident_kyc(resident_id=resident_id, payload=payload, current_user=current_user, db=db)


@router.post(
    "/{resident_id}/reject-kyc",
    response_model=APIResponse[ResidentDetailRead],
    status_code=status.HTTP_200_OK,
    summary="Reject Resident KYC (Alias)",
    include_in_schema=False,
)
def reject_resident_kyc_alias(
    resident_id: uuid.UUID,
    payload: KYCActionRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Direct alias for reject KYC."""
    return reject_resident_kyc(resident_id=resident_id, payload=payload, current_user=current_user, db=db)


@router.post(
    "/onboard",
    response_model=APIResponse[ResidentDetailRead],
    status_code=status.HTTP_201_CREATED,
    summary="Manually Onboard Resident (Alias)",
    include_in_schema=False,
)
def onboard_resident_alias(
    payload: AdminResidentOnboardRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Direct alias for manual resident onboarding."""
    return onboard_resident(payload=payload, current_user=current_user, db=db)


@router.get(
    "/{resident_id}/kyc-document/{doc_type}",
    summary="Download or Preview Resident KYC Document",
    response_class=Response,
)
@router.get(
    "/{resident_id}/kyc-documents/{doc_type}",
    summary="Download or Preview Resident KYC Document (Alias)",
    response_class=Response,
    include_in_schema=False,
)
def get_resident_kyc_document(
    resident_id: uuid.UUID,
    doc_type: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Authenticated and scoped KYC document retrieval.
    Strictly restricted to SUPER_ADMIN and PROPERTY_MANAGER belonging to the resident's company/property.
    STAFF and RESIDENT accounts are forbidden.
    Directory traversal attacks and raw path exposures are strictly prevented.
    """
    # 1. RBAC Check: Only SUPER_ADMIN and PROPERTY_MANAGER allowed
    if current_user.role.name not in ("SUPER_ADMIN", "PROPERTY_MANAGER"):
        raise PermissionDeniedError("STAFF and RESIDENT users are not permitted to access KYC documents.")

    # 2. Resident lookup
    resident = db.get(Resident, resident_id)
    if not resident:
        raise NotFoundError(f"Resident '{resident_id}' not found.")

    # 3. Company and Property scope check
    prop = db.get(Property, resident.property_id)
    if not prop or prop.company_id != current_user.company_id:
        raise PermissionDeniedError("Access to this property and its resident KYC documents is not permitted.")

    if current_user.role.name == "PROPERTY_MANAGER":
        verify_property_access(resident.property_id, current_user, db)

    # 4. Normalize and map doc_type to resident model attribute
    normalized_type = doc_type.strip().lower().replace("-", "_")
    type_attr_map = {
        "aadhaar_front": "aadhaar_front_path",
        "aadhaar_front_file": "aadhaar_front_path",
        "aadhaar_back": "aadhaar_back_path",
        "aadhaar_back_file": "aadhaar_back_path",
        "pan_card": "pan_card_path",
        "pan_card_file": "pan_card_path",
        "pan": "pan_card_path",
        "passport": "passport_path",
        "passport_file": "passport_path",
        "resident_selfie": "resident_selfie_path",
        "resident_selfie_file": "resident_selfie_path",
        "selfie": "resident_selfie_path",
        "id_proof": "id_proof_document_path",
    }

    if normalized_type not in type_attr_map:
        allowed = ["aadhaar_front", "aadhaar_back", "pan_card", "passport", "resident_selfie"]
        raise BadRequestError(f"Invalid KYC document type '{doc_type}'. Allowed types: {', '.join(allowed)}.")

    attr_name = type_attr_map[normalized_type]
    rel_path = getattr(resident, attr_name, None)

    # Fallback to resident.kyc_documents dict if stored there
    if not rel_path and resident.kyc_documents and isinstance(resident.kyc_documents, dict):
        rel_path = resident.kyc_documents.get(attr_name) or resident.kyc_documents.get(normalized_type)

    if not rel_path:
        raise NotFoundError(f"KYC document '{doc_type}' is not on record for this resident.")

    # 5. Load by stored key (validated format, local disk or cloud bucket), decrypt in memory
    try:
        content, mime_type = FileService.load(rel_path)
    except NotFoundError:
        raise NotFoundError(f"KYC document '{doc_type}' not found on server storage.")

    return Response(
        content=content,
        media_type=mime_type,
        headers={
            "Content-Disposition": f'inline; filename="{normalized_type}"',
            "Cache-Control": "private, no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
            "X-Content-Type-Options": "nosniff",
        },
    )

