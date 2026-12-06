"""DATA_BACKEND=firestore: the owner's Settings screen -- company profile (name/email/phone/GSTIN/
KYC deadline). Subscription plan and license-key sections in that screen are informational only
and need no backend call."""
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class CompanyUpdateRequest(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    tax_id: Optional[str] = None
    kyc_deadline_days: Optional[int] = None


def _company_out(c: dict) -> dict:
    return {
        "id": c["id"], "name": c.get("name"), "code": c.get("code"), "email": c.get("email"),
        "phone": c.get("phone"), "address": c.get("address"), "tax_id": c.get("tax_id"),
        "is_active": c.get("is_active", True), "kyc_deadline_days": c.get("kyc_deadline_days", 7),
    }


@router.get("/company", status_code=status.HTTP_200_OK)
def get_company_settings(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    c = repo.get_company(current_user.company_id)
    return APIResponse(success=True, message="Company.", data=_company_out(c) if c else {})


@router.patch("/company", status_code=status.HTTP_200_OK)
def update_company_settings(payload: CompanyUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    patch = payload.model_dump(exclude_none=True)
    if "email" in patch and patch["email"]:
        patch["email"] = patch["email"].strip().lower()
    c = repo.update_company(current_user.company_id, patch)
    return APIResponse(success=True, message="Company updated.", data=_company_out(c))
