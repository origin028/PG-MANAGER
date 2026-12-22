"""DATA_BACKEND=firestore: the owner's audit trail (repo.write_audit), newest first, in the same
response shape as the Postgres /audit-logs route."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, status

from app.firestore_db.auth_deps import FSUser, require_company_wide, require_fs_roles
from app.firestore_db.client import db
from app.firestore_db.fsutil import newest
from app.schemas.common import APIResponse, PaginatedData

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")

# What kind of record each action is about, from the start of its name.
_RESOURCE_TYPES = (("PAYMENT", "PAYMENT"), ("BILL", "INVOICE"), ("DEPOSIT", "DEPOSIT"), ("KYC", "RESIDENT"),
                   ("RESIDENT", "RESIDENT"), ("SIGNUP", "RESIDENT"), ("KITCHEN_LOGIN", "USER"), ("KITCHEN", "PROPERTY"),
                   ("PASSWORD", "USER"), ("OWNER", "USER"))


def _resource_type(action: str) -> Optional[str]:
    return next((kind for prefix, kind in _RESOURCE_TYPES if action.startswith(prefix)), None)


def _out(d: dict) -> dict:
    return {
        "id": d["id"], "action": d.get("action"), "resource_type": _resource_type(d.get("action") or ""),
        "resource_id": d.get("resource_id"), "user_id": d.get("actor_id"), "user_name": d.get("actor_name"),
        "user_email": None, "user_role": None, "property_id": (d.get("details") or {}).get("property_id"),
        "details": d.get("details") or {}, "created_at": d.get("created_at"),
    }


@router.get("", response_model=APIResponse[PaginatedData[dict]], status_code=status.HTTP_200_OK)
def get_audit_logs(action: Optional[str] = Query(None, max_length=60), page: int = Query(1, ge=1, le=50),
                   page_size: int = Query(50, ge=1, le=100), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Owner only: managers limited to some homes would otherwise see the whole company's trail."""
    require_company_wide(current_user)
    q = db().collection("audit_logs").where("company_id", "==", current_user.company_id)
    if action:
        q = q.where("action", "==", action.strip().upper())
    try:
        total = int(q.count().get()[0][0].value)
    except Exception:  # noqa: BLE001 -- older emulators without aggregation support
        total = sum(1 for _ in q.select([]).stream())
    items = [_out(d) for d in newest(q, page * page_size)[(page - 1) * page_size:]]
    return APIResponse(success=True, message=f"Retrieved {len(items)} audit logs.", data=PaginatedData(
        items=items, total=total, page=page, page_size=page_size, total_pages=max(1, -(-total // page_size))))
