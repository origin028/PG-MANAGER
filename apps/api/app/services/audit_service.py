import uuid
from typing import Any, Dict, Optional
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.logging import logger
from app.models.audit_log import AuditLog
from app.models.property import Property
from app.models.user import User


def describe_changes(before: Dict[str, Any], record: Any) -> Dict[str, Dict[str, Optional[str]]]:
    """Old and new value of every field in ``before`` that differs on ``record``."""
    def text(value: Any) -> Optional[str]:
        return None if value is None else str(value)

    return {
        field: {"old": text(old), "new": text(getattr(record, field))}
        for field, old in before.items()
        if old != getattr(record, field)
    }


def _owning_company(
    db: Session, property_id: Optional[uuid.UUID], user_id: Optional[uuid.UUID]
) -> Optional[uuid.UUID]:
    """The company an entry belongs to: that of the property acted on, else of the acting user."""
    company_id = None
    if property_id:
        company_id = db.scalar(sa.select(Property.company_id).where(Property.id == property_id))
    if not company_id and user_id:
        company_id = db.scalar(sa.select(User.company_id).where(User.id == user_id))
    return company_id


def record_audit_log(
    db: Session,
    action: str,
    resource_type: str,
    user_id: Optional[uuid.UUID] = None,
    user_email: Optional[str] = None,
    user_role: Optional[str] = None,
    company_id: Optional[uuid.UUID] = None,
    property_id: Optional[uuid.UUID] = None,
    resource_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    commit: bool = True,
) -> AuditLog:
    """Records an audit log entry within the active transaction.

    Owners only see entries that carry their company, so it is worked out here when not given.
    """
    try:
        if company_id is None:
            company_id = _owning_company(db, property_id, user_id)
            if company_id is None:
                logger.warning("Audit entry %s has no company and is not visible to any owner.", action)
        log_entry = AuditLog(
            company_id=company_id,
            property_id=property_id,
            user_id=user_id,
            user_email=user_email,
            user_role=user_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details or {},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(log_entry)
        if commit:
            db.commit()
            db.refresh(log_entry)
        else:
            db.flush()
        return log_entry
    except Exception as e:
        logger.error(f"Failed to record audit log: {e}", exc_info=True)
        if commit:
            db.rollback()
        raise
