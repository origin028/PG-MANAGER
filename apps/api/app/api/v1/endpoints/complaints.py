import uuid
from datetime import datetime, timezone
from typing import List, Literal, Optional
from fastapi import APIRouter, Depends, Query, Response, status
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError, PermissionDeniedError
from app.dependencies import accessible_property_ids, get_current_user, get_db, require_roles, verify_property_access
from app.models.complaint import Complaint
from app.models.property import Property
from app.models.resident import Resident
from app.models.staff import Staff
from app.models.stored_upload import StoredUpload
from app.models.user import User
from app.schemas.common import APIResponse, sent_changes
from app.schemas.complaint import (
    ComplaintAssignRequest,
    ComplaintCreate,
    ComplaintRead,
    ComplaintResolveRequest,
    ComplaintUpdate,
)
from app.services.audit_service import record_audit_log
from app.services.file_service import FileService
from app.services.notification_service import NotificationService
from app.services.upload_service import COMPLAINT_PHOTO

router = APIRouter()
OPEN_STATUSES = ("OPEN", "PENDING", "ASSIGNED", "IN_PROGRESS")


def _enrich_complaints(complaints: List[Complaint], db: Session) -> List[ComplaintRead]:
    """Adds names in three queries however many complaints there are."""
    residents = {
        r.id: r for r in db.execute(
            sa.select(Resident.id, User.full_name, User.phone)
            .join(User, User.id == Resident.user_id)
            .where(Resident.id.in_({c.resident_id for c in complaints}))
        )
    }
    properties = {
        p.id: p for p in db.execute(
            sa.select(Property.id, Property.name, Property.company_id)
            .where(Property.id.in_({c.property_id for c in complaints}))
        )
    }
    staff = {
        s.id: s for s in db.execute(
            sa.select(Staff.id, Staff.name, Staff.company_id)
            .where(Staff.id.in_({c.assigned_staff_id for c in complaints if c.assigned_staff_id}))
        )
    }

    def _staff_name(c: Complaint) -> Optional[str]:
        # Assignments made before the tenant check may still point at another company's staff.
        member, prop = staff.get(c.assigned_staff_id), properties.get(c.property_id)
        return member.name if member and prop and member.company_id == prop.company_id else None

    return [
        ComplaintRead(
            id=c.id,
            property_id=c.property_id,
            resident_id=c.resident_id,
            assigned_staff_id=c.assigned_staff_id,
            category=c.category,
            title=c.title,
            description=c.description,
            priority=c.priority,
            status=c.status,
            resolution_notes=c.resolution_notes,
            photo_path=c.photo_path,
            resolved_at=c.resolved_at if hasattr(c, "resolved_at") else None,
            created_at=c.created_at,
            updated_at=c.updated_at,
            assigned_staff_name=_staff_name(c),
            resident_name=residents[c.resident_id].full_name if c.resident_id in residents else None,
            resident_phone=residents[c.resident_id].phone if c.resident_id in residents else None,
            property_name=properties[c.property_id].name if c.property_id in properties else None,
        )
        for c in complaints
    ]


def _enrich_complaint(c: Complaint, db: Session) -> ComplaintRead:
    return _enrich_complaints([c], db)[0]


def _get_assignable_staff(staff_id: uuid.UUID, complaint: Complaint, user: User, db: Session) -> Staff:
    """Staff of the complaint's own company whose home (if they have one) the caller also manages."""
    staff = db.get(Staff, staff_id)
    if not staff or staff.company_id != user.company_id:
        raise NotFoundError("Staff member not found.")
    if staff.property_id and staff.property_id != complaint.property_id:
        verify_property_access(staff.property_id, user, db)
    return staff


@router.get("", response_model=APIResponse[List[ComplaintRead]], status_code=status.HTTP_200_OK)
def list_complaints(
    response: Response,
    property_id: Optional[uuid.UUID] = Query(None, description="Property ID filter"),
    status: Optional[str] = Query(None, description="Status filter (PENDING, ASSIGNED, IN_PROGRESS, RESOLVED, CLOSED)"),
    category: Optional[str] = Query(None, description="Category filter"),
    priority: Optional[str] = Query(None, description="Priority filter"),
    state: Optional[Literal["open", "done"]] = Query(None, description="open: every unresolved complaint, ignoring limit; done: the rest"),
    limit: int = Query(500, ge=1, le=500, description="Most complaints to return, newest first"),
    offset: int = Query(0, ge=0, description="How many to skip, for reading older pages"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Lists maintenance complaints with optional filters."""
    query = sa.select(Complaint)
    if current_user.role.name == "RESIDENT":
        # Residents only ever see their own complaints.
        own = current_user.resident_profile
        query = query.where(Complaint.resident_id == (own.id if own else None))

    if property_id:
        verify_property_access(property_id, current_user, db)
        query = query.where(Complaint.property_id == property_id)
    else:
        query = query.where(Complaint.property_id.in_(accessible_property_ids(current_user, db)))

    if status:
        query = query.where(Complaint.status == status.strip().upper())
    if state:
        is_open = sa.func.upper(Complaint.status).in_(OPEN_STATUSES)
        query = query.where(is_open if state == "open" else ~is_open)
    if category:
        query = query.where(Complaint.category == category.strip().upper())
    if priority:
        query = query.where(Complaint.priority == priority.strip().upper())

    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    query = query.order_by(Complaint.created_at.desc(), Complaint.id.desc())
    if state != "open":
        query = query.limit(limit).offset(offset)
    items = _enrich_complaints(db.scalars(query).all(), db)
    response.headers["X-Total-Count"] = str(total)

    return APIResponse(
        success=True,
        message=f"Retrieved {len(items)} complaints.",
        data=items,
    )


@router.get("/{complaint_id}", response_model=APIResponse[ComplaintRead], status_code=status.HTTP_200_OK)
def get_complaint(
    complaint_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieves full details of a single complaint."""
    complaint = db.get(Complaint, complaint_id)
    if not complaint:
        raise NotFoundError("Complaint not found.")

    if current_user.role.name == "RESIDENT":
        res = db.get(Resident, complaint.resident_id)
        if not res or res.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
    else:
        verify_property_access(complaint.property_id, current_user, db)

    read_data = _enrich_complaint(complaint, db)
    return APIResponse(
        success=True,
        message="Complaint details retrieved successfully.",
        data=read_data,
    )


@router.get("/{complaint_id}/photo", status_code=status.HTTP_200_OK, summary="Complaint Photo")
def get_complaint_photo(complaint_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Only for the resident who sent it and those who manage that home."""
    complaint = db.get(Complaint, complaint_id)
    sender = db.get(Resident, complaint.resident_id) if complaint else None
    if not complaint or not complaint.photo_path or not sender:
        raise NotFoundError("No photo for this complaint.")
    if current_user.role.name == "RESIDENT":
        if sender.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
    else:
        verify_property_access(complaint.property_id, current_user, db)
    # Complaints saved before uploads were recorded could name any stored file, so only the sender's own photo counts.
    if not db.scalar(sa.select(StoredUpload.id).where(
            StoredUpload.storage_key == complaint.photo_path, StoredUpload.owner_user_id == sender.user_id,
            StoredUpload.purpose == COMPLAINT_PHOTO, StoredUpload.deleted_at.is_(None))):
        raise NotFoundError("No photo for this complaint.")
    content, mime = FileService.load(complaint.photo_path)
    return Response(content=content, media_type=mime, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.patch("/{complaint_id}", response_model=APIResponse[ComplaintRead], status_code=status.HTTP_200_OK)
def update_complaint(
    complaint_id: uuid.UUID,
    payload: ComplaintUpdate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Updates complaint attributes such as priority, status, or staff assignment."""
    complaint = db.get(Complaint, complaint_id)
    if not complaint:
        raise NotFoundError("Complaint not found.")

    verify_property_access(complaint.property_id, current_user, db)

    update_data = sent_changes(payload, Complaint)
    if not update_data:
        return APIResponse(success=True, message="No changes requested.", data=_enrich_complaint(complaint, db))

    if "category" in update_data and update_data["category"]:
        complaint.category = update_data["category"].strip().upper()
    if "title" in update_data and update_data["title"]:
        complaint.title = update_data["title"].strip()
    if "description" in update_data and update_data["description"]:
        complaint.description = update_data["description"].strip()
    if "priority" in update_data and update_data["priority"]:
        complaint.priority = update_data["priority"].strip().upper()
    if "status" in update_data and update_data["status"]:
        complaint.status = update_data["status"].strip().upper()
    if "resolution_notes" in update_data:
        complaint.resolution_notes = update_data["resolution_notes"]
    if "assigned_staff_id" in update_data:
        if update_data["assigned_staff_id"]:
            staff = _get_assignable_staff(update_data["assigned_staff_id"], complaint, current_user, db)
            complaint.assigned_staff_id = staff.id
            if complaint.status == "PENDING":
                complaint.status = "ASSIGNED"
        else:
            complaint.assigned_staff_id = None

    record_audit_log(
        db=db,
        action="UPDATE_COMPLAINT",
        resource_type="complaints",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=complaint.property_id,
        resource_id=str(complaint.id),
        details={"updated_fields": list(update_data.keys())},
    )

    db.commit()
    db.refresh(complaint)

    return APIResponse(
        success=True,
        message="Complaint updated successfully.",
        data=_enrich_complaint(complaint, db),
    )


@router.post("/{complaint_id}/assign", response_model=APIResponse[ComplaintRead], status_code=status.HTTP_200_OK)
def assign_complaint(
    complaint_id: uuid.UUID,
    payload: ComplaintAssignRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Assigns a complaint to a specific staff member."""
    complaint = db.get(Complaint, complaint_id)
    if not complaint:
        raise NotFoundError("Complaint not found.")

    verify_property_access(complaint.property_id, current_user, db)

    staff = _get_assignable_staff(payload.assigned_staff_id, complaint, current_user, db)

    complaint.assigned_staff_id = staff.id
    if complaint.status == "PENDING":
        complaint.status = "ASSIGNED"

    record_audit_log(
        db=db,
        action="ASSIGN_COMPLAINT",
        resource_type="complaints",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=complaint.property_id,
        resource_id=str(complaint.id),
        details={"staff_id": str(staff.id), "staff_name": staff.name},
    )

    db.commit()
    db.refresh(complaint)

    # In-app notification to resident
    res = db.get(Resident, complaint.resident_id)
    if res and res.user_id:
        NotificationService(db).dispatch(
            user_id=res.user_id,
            title="Complaint Assigned",
            body=f"Your complaint '{complaint.title}' has been assigned to {staff.name}.",
            channel="PUSH",
        )

    return APIResponse(
        success=True,
        message=f"Complaint assigned to staff '{staff.name}'.",
        data=_enrich_complaint(complaint, db),
    )


@router.post("/{complaint_id}/resolve", response_model=APIResponse[ComplaintRead], status_code=status.HTTP_200_OK)
def resolve_complaint(
    complaint_id: uuid.UUID,
    payload: ComplaintResolveRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Marks a complaint as RESOLVED or CLOSED and dispatches notification."""
    complaint = db.get(Complaint, complaint_id)
    if not complaint:
        raise NotFoundError("Complaint not found.")

    verify_property_access(complaint.property_id, current_user, db)

    complaint.status = payload.status.upper()
    complaint.resolution_notes = payload.resolution_notes.strip()
    complaint.resolved_at = datetime.now(timezone.utc)

    record_audit_log(
        db=db,
        action="RESOLVE_COMPLAINT",
        resource_type="complaints",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=complaint.property_id,
        resource_id=str(complaint.id),
        details={"resolution_notes": complaint.resolution_notes, "status": complaint.status},
    )

    db.commit()
    db.refresh(complaint)

    # In-app notification to resident
    res = db.get(Resident, complaint.resident_id)
    if res and res.user_id:
        NotificationService(db).dispatch(
            user_id=res.user_id,
            title="Complaint Resolved",
            body=f"Your complaint '{complaint.title}' has been marked as resolved: {complaint.resolution_notes}",
            channel="PUSH",
        )

    return APIResponse(
        success=True,
        message=f"Complaint marked as {complaint.status}.",
        data=_enrich_complaint(complaint, db),
    )
