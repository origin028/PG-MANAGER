import secrets
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, Query, status
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.clock import today
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.security import get_password_hash
from app.dependencies import accessible_property_ids, get_current_user, get_db, require_roles, verify_property_access
from app.models.bed import Bed
from app.models.lead import Lead
from app.models.property import Property
from app.models.resident import Resident
from app.models.role import Role
from app.models.room import Room
from app.models.user import User
from app.schemas.common import APIResponse, sent_changes
from app.schemas.lead import LeadConvertRequest, LeadConvertResponse, LeadCreate, LeadRead, LeadUpdate
from app.services import phone_claim_service
from app.services.audit_service import record_audit_log
from app.services.bed_allocation_service import claim_bed, usable_room
from app.services.deposit_service import DepositService
from app.services.otp_service import normalize_phone

router = APIRouter()


@router.post("", response_model=APIResponse[LeadRead], status_code=status.HTTP_201_CREATED)
def create_lead(
    payload: LeadCreate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Creates a new prospective tenant lead."""
    verify_property_access(payload.property_id, current_user, db)

    property_record = db.get(Property, payload.property_id)
    if not property_record:
        raise NotFoundError("Property not found.")

    lead = Lead(
        property_id=payload.property_id,
        name=payload.name.strip(),
        phone=payload.phone.strip(),
        email=payload.email.strip().lower() if payload.email else None,
        source=payload.source,
        requirement=payload.requirement,
        visit_date=payload.visit_date,
        follow_up_date=payload.follow_up_date,
        notes=payload.notes,
        status="NEW",
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)

    record_audit_log(
        db=db,
        action="CREATE_LEAD",
        resource_type="leads",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=lead.property_id,
        resource_id=str(lead.id),
        details={"name": lead.name, "phone": lead.phone, "property": property_record.name},
    )

    read_data = LeadRead(
        id=lead.id,
        property_id=lead.property_id,
        name=lead.name,
        phone=lead.phone,
        email=lead.email,
        status=lead.status,
        source=lead.source,
        requirement=lead.requirement,
        visit_date=lead.visit_date,
        follow_up_date=lead.follow_up_date,
        notes=lead.notes,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
        property_name=property_record.name,
    )
    return APIResponse(
        success=True,
        message=f"Lead '{lead.name}' created successfully.",
        data=read_data,
    )


@router.get("", response_model=APIResponse[List[LeadRead]], status_code=status.HTTP_200_OK)
def list_leads(
    property_id: Optional[uuid.UUID] = Query(None, description="Property ID filter"),
    status: Optional[str] = Query(None, description="Filter by status (NEW, CONTACTED, VISIT_SCHEDULED, BOOKED, LOST)"),
    search: Optional[str] = Query(None, description="Search name or phone"),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Lists prospective resident leads with pipeline filters."""
    query = sa.select(Lead)

    if property_id:
        verify_property_access(property_id, current_user, db)
        query = query.where(Lead.property_id == property_id)
    else:
        query = query.where(Lead.property_id.in_(accessible_property_ids(current_user, db)))

    if status:
        query = query.where(Lead.status == status.strip().upper())

    if search:
        s = f"%{search.strip()}%"
        query = query.where(sa.or_(Lead.name.ilike(s), Lead.phone.ilike(s)))

    query = query.order_by(Lead.created_at.desc())
    leads = db.scalars(query).all()

    items = [
        LeadRead(
            id=l.id,
            property_id=l.property_id,
            name=l.name,
            phone=l.phone,
            email=l.email,
            status=l.status,
            source=l.source,
            requirement=l.requirement,
            visit_date=l.visit_date,
            follow_up_date=l.follow_up_date,
            notes=l.notes,
            created_at=l.created_at,
            updated_at=l.updated_at,
            property_name=l.property.name if l.property else None,
        )
        for l in leads
    ]
    return APIResponse(
        success=True,
        message=f"Retrieved {len(items)} leads.",
        data=items,
    )


@router.get("/{lead_id}", response_model=APIResponse[LeadRead], status_code=status.HTTP_200_OK)
def get_lead(
    lead_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Retrieves single lead details."""
    lead = db.get(Lead, lead_id)
    if not lead:
        raise NotFoundError("Lead not found.")

    verify_property_access(lead.property_id, current_user, db)

    read_data = LeadRead(
        id=lead.id,
        property_id=lead.property_id,
        name=lead.name,
        phone=lead.phone,
        email=lead.email,
        status=lead.status,
        source=lead.source,
        requirement=lead.requirement,
        visit_date=lead.visit_date,
        follow_up_date=lead.follow_up_date,
        notes=lead.notes,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
        property_name=lead.property.name if lead.property else None,
    )
    return APIResponse(
        success=True,
        message="Lead details retrieved successfully.",
        data=read_data,
    )


@router.patch("/{lead_id}", response_model=APIResponse[LeadRead], status_code=status.HTTP_200_OK)
def update_lead(
    lead_id: uuid.UUID,
    payload: LeadUpdate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Updates lead pipeline status or information."""
    lead = db.get(Lead, lead_id)
    if not lead:
        raise NotFoundError("Lead not found.")

    verify_property_access(lead.property_id, current_user, db)

    update_data = sent_changes(payload, Lead)
    if not update_data:
        read_data = LeadRead(
            id=lead.id,
            property_id=lead.property_id,
            name=lead.name,
            phone=lead.phone,
            email=lead.email,
            status=lead.status,
            source=lead.source,
            requirement=lead.requirement,
            visit_date=lead.visit_date,
            follow_up_date=lead.follow_up_date,
            notes=lead.notes,
            created_at=lead.created_at,
            updated_at=lead.updated_at,
            property_name=lead.property.name if lead.property else None,
        )
        return APIResponse(success=True, message="No changes requested.", data=read_data)

    if "name" in update_data and update_data["name"]:
        lead.name = update_data["name"].strip()
    if "phone" in update_data and update_data["phone"]:
        lead.phone = update_data["phone"].strip()
    if "email" in update_data:
        lead.email = update_data["email"].strip().lower() if update_data["email"] else None
    if "status" in update_data and update_data["status"]:
        new_status = update_data["status"].strip().upper()
        if new_status != lead.status and "CONVERTED" in (new_status, lead.status):
            raise ConflictError("A lead becomes a resident with Convert, and stays converted.")
        lead.status = new_status
    if "source" in update_data:
        lead.source = update_data["source"]
    if "requirement" in update_data:
        lead.requirement = update_data["requirement"]
    if "visit_date" in update_data:
        lead.visit_date = update_data["visit_date"]
    if "follow_up_date" in update_data:
        lead.follow_up_date = update_data["follow_up_date"]
    if "notes" in update_data:
        lead.notes = update_data["notes"]
    if "property_id" in update_data and update_data["property_id"]:
        verify_property_access(update_data["property_id"], current_user, db)
        lead.property_id = update_data["property_id"]

    record_audit_log(
        db=db,
        action="UPDATE_LEAD",
        resource_type="leads",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=lead.property_id,
        resource_id=str(lead.id),
        details={"updated_fields": list(update_data.keys()), "status": lead.status},
    )

    db.commit()
    db.refresh(lead)

    read_data = LeadRead(
        id=lead.id,
        property_id=lead.property_id,
        name=lead.name,
        phone=lead.phone,
        email=lead.email,
        status=lead.status,
        source=lead.source,
        requirement=lead.requirement,
        visit_date=lead.visit_date,
        follow_up_date=lead.follow_up_date,
        notes=lead.notes,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
        property_name=lead.property.name if lead.property else None,
    )
    return APIResponse(
        success=True,
        message="Lead updated successfully.",
        data=read_data,
    )


@router.delete("/{lead_id}", status_code=status.HTTP_200_OK)
def delete_lead(
    lead_id: uuid.UUID,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER")),
    db: Session = Depends(get_db),
):
    """Deletes a lead record."""
    lead = db.get(Lead, lead_id)
    if not lead:
        raise NotFoundError("Lead not found.")

    verify_property_access(lead.property_id, current_user, db)

    record_audit_log(
        db=db,
        action="DELETE_LEAD",
        resource_type="leads",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=lead.property_id,
        resource_id=str(lead.id),
        details={"name": lead.name, "phone": lead.phone},
    )

    db.delete(lead)
    db.commit()

    return APIResponse(
        success=True,
        message=f"Lead '{lead.name}' deleted successfully.",
        data={"deleted_id": str(lead_id)},
    )


ACCOUNT_IN_USE = (
    "This phone number or email already belongs to another account, so this lead cannot be converted with it. "
    "Check the lead's phone and email, or find the person under Residents."
)


def _account_for_lead(db: Session, phone: str, email: Optional[str], company_id: uuid.UUID) -> Optional[User]:
    """The account a converted lead should use, or None to create one.

    A lead's phone and email are typed in by staff and prove nothing, so an existing account is used only when it is
    clearly this person's own unused login: a live resident account of this company, with no resident record yet.
    """
    match = User.phone == phone
    if email:
        match = sa.or_(match, sa.func.lower(User.email) == email)
    users = db.scalars(sa.select(User).where(match)).all()
    if not users:
        return None
    user = users[0]
    if (
        len(users) > 1
        or user.phone != phone
        or user.company_id != company_id
        or not user.role
        or user.role.name != "RESIDENT"
        or not user.is_active
        or user.approval_status != "APPROVED"
        or db.scalar(sa.select(Resident.id).where(Resident.user_id == user.id))
    ):
        raise ConflictError(ACCOUNT_IN_USE)
    return user


@router.post("/{lead_id}/convert", response_model=APIResponse[LeadConvertResponse], status_code=status.HTTP_200_OK)
def convert_lead(
    lead_id: uuid.UUID,
    payload: Optional[LeadConvertRequest] = None,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Converts a sales lead into an onboarded resident.
    Creates user and resident records, optionally assigns room/bed, and marks lead as CONVERTED.
    """
    lead = db.scalar(
        sa.select(Lead).where(Lead.id == lead_id).with_for_update().execution_options(populate_existing=True)
    )
    if not lead:
        raise NotFoundError("Lead not found.")

    verify_property_access(lead.property_id, current_user, db)

    if lead.status == "CONVERTED":
        raise ConflictError("This lead has already been converted to a resident.")

    clean_phone = normalize_phone(lead.phone)
    clean_email = lead.email.strip().lower() if lead.email else None

    phone_claim_service.release(db, clean_phone, clean_email, by_owner=True)
    user = _account_for_lead(db, clean_phone, clean_email, current_user.company_id)
    if not user:
        resident_role = db.scalar(sa.select(Role).where(Role.name == "RESIDENT"))
        if not resident_role:
            resident_role = Role(name="RESIDENT", display_name="Resident")
            db.add(resident_role)
            db.flush()

        init_password = secrets.token_urlsafe(16)
        user = User(
            company_id=current_user.company_id,
            role_id=resident_role.id,
            full_name=lead.name.strip(),
            phone=clean_phone,
            email=clean_email,
            password_hash=get_password_hash(init_password),
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        db.add(user)
        try:
            db.flush()
        except sa.exc.IntegrityError as exc:  # someone registered the same phone or email a moment ago
            db.rollback()
            raise ConflictError(ACCOUNT_IN_USE) from exc

    check_in = payload.check_in_date.date() if payload and payload.check_in_date else today()

    room_id = payload.room_id if payload else None
    bed_id = payload.bed_id if payload else None
    if bed_id:
        bed = claim_bed(db, bed_id, lead.property_id, room_id=room_id)
        room_id = bed.room_id
    elif room_id:
        usable_room(db, room_id, lead.property_id)

    req_rent = payload.monthly_rent if payload else None
    if req_rent is None:
        req_rent = float(bed.monthly_rent or 0) if bed_id else 0.0

    resident = Resident(
        property_id=lead.property_id,
        room_id=room_id,
        bed_id=bed_id,
        user_id=user.id,
        check_in_date=check_in,
        monthly_rent=req_rent,
        kyc_status="PENDING",
        status="ACTIVE",
    )
    DepositService(db).set_agreed(resident, (payload.security_deposit if payload else None) or 0)
    db.add(resident)
    db.flush()

    # Update lead status
    lead.status = "CONVERTED"
    if payload and payload.notes:
        lead.notes = f"{(lead.notes or '')}\nConversion Note: {payload.notes}".strip()

    record_audit_log(
        db=db,
        action="CONVERT_LEAD",
        resource_type="leads",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=lead.property_id,
        resource_id=str(lead.id),
        details={"lead_name": lead.name, "resident_id": str(resident.id), "user_id": str(user.id)},
    )

    from app.services import portal_service

    portal_service.start_deadline(db, resident)
    db.commit()

    from app.services.otp_service import OTPService

    prop = db.get(Property, lead.property_id)
    invite_sent = OTPService(db).send_account_invite(user, prop.name if prop else "your PG")
    return APIResponse(
        success=True,
        message=f"Lead '{lead.name}' successfully converted to resident.",
        data=LeadConvertResponse(
            lead_id=lead.id,
            resident_id=resident.id,
            user_id=user.id,
            status="CONVERTED",
            message=f"Lead '{lead.name}' converted successfully.",
            invite_sent=invite_sent,
        ),
    )
