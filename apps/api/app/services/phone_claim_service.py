"""Who may hold a phone number.

A phone number is the platform-wide login key, but sign-up only proves the applicant's EMAIL: no SMS
gateway is connected, so anybody can type somebody else's number. Until an owner approves the
sign-up, its hold on the number is therefore only provisional:

- rejected sign-ups never hold a number;
- a waiting sign-up holds it against other sign-ups for ``HOLD`` only;
- an owner adding a resident themselves takes the number from any waiting sign-up at once;
- someone who has moved out no longer holds it, so they can come back or join another PG.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.audit_service import record_audit_log

HOLD = timedelta(days=3)
_WAITING = ("PENDING_APPROVAL", "PENDING")


def holders(db: Session, phone: Optional[str], email: Optional[str]) -> List[User]:
    """Accounts already using this phone or email."""
    clauses = ([User.phone == phone] if phone else []) + ([sa.func.lower(User.email) == email] if email else [])
    return list(db.scalars(sa.select(User).where(sa.or_(*clauses))).all()) if clauses else []


def is_provisional(user: User, by_owner: bool = False) -> bool:
    """True when this account is an unapproved sign-up, or a moved-out resident, that must give way."""
    resident = user.resident_profile
    if not user.role or user.role.name != "RESIDENT" or not resident:
        return False
    if user.approval_status == "REJECTED" and resident.status == "REJECTED":
        return True
    if resident.status == "CHECKED_OUT" and not user.is_active:
        return True
    if user.approval_status not in _WAITING or resident.status not in _WAITING:
        return False
    created = user.created_at if user.created_at.tzinfo else user.created_at.replace(tzinfo=timezone.utc)
    return by_owner or datetime.now(timezone.utc) - created > HOLD


def release(db: Session, phone: Optional[str], email: Optional[str], by_owner: bool = False,
            keep: Optional[uuid.UUID] = None) -> None:
    """Frees the phone/email from accounts that must give way (never from account ``keep``). Does not commit."""
    for user in holders(db, phone, email):
        if user.id == keep or not is_provisional(user, by_owner):
            continue
        resident = user.resident_profile
        details = {"released_phone": user.phone if user.phone == phone else None,
                   "released_email": user.email if (user.email or "").lower() == email else None,
                   "previous_status": user.approval_status}
        if resident.status == "CHECKED_OUT":  # the owner may still need to reach them about money owed
            resident.kyc_documents = {
                **(resident.kyc_documents or {}), "former_phone": resident.phone, "former_email": resident.email}
        if details["released_phone"]:
            user.phone = f"released-{uuid.uuid4().hex[:12]}"  # the column is required and unique
        if details["released_email"]:
            user.email = None
        if resident.status in _WAITING:
            note = "This phone number or email was registered again, so this unconfirmed sign-up was closed."
            resident.status = resident.kyc_status = user.approval_status = "REJECTED"
            resident.kyc_documents = {**(resident.kyc_documents or {}), "rejection_reason": note, "notes": note}
            user.is_active = False
        db.flush()
        record_audit_log(
            db=db, action="MOVED_OUT_LOGIN_RELEASED" if resident.status == "CHECKED_OUT" else "UNAPPROVED_SIGNUP_RELEASED", resource_type="resident", company_id=user.company_id,
            property_id=resident.property_id, resource_id=str(resident.id), details=details, commit=False,
        )
