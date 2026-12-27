"""DATA_BACKEND=firestore: the owner's Settings screen -- company profile (name/email/phone/GSTIN/
KYC deadline, automatic rent reminders on/off). Subscription plan and license-key sections in that screen are informational only
and need no backend call."""
import re
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_company_wide, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class CompanyUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    email: Optional[str] = Field(default=None, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=30)
    address: Optional[str] = Field(default=None, max_length=500)
    tax_id: Optional[str] = Field(default=None, max_length=50)
    kyc_deadline_days: Optional[int] = Field(default=None, ge=1, le=60)
    rent_reminders_enabled: Optional[bool] = None


def _company_out(c: dict) -> dict:
    return {
        "id": c["id"], "name": c.get("name"), "code": c.get("code"), "email": c.get("email"),
        "phone": c.get("phone"), "address": c.get("address"), "tax_id": c.get("tax_id"),
        "is_active": c.get("is_active", True), "kyc_deadline_days": c.get("kyc_deadline_days", 7),
        "rent_reminders_enabled": c.get("rent_reminders_enabled", True) is not False,
        # Read-only here (a server setting): the add-resident and approve screens show the refund from it.
        "deposit_refund_percent": settings.DEPOSIT_REFUND_PERCENT,
    }


@router.get("/company", status_code=status.HTTP_200_OK)
def get_company_settings(current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    c = repo.get_company(current_user.company_id)
    return APIResponse(success=True, message="Company.", data=_company_out(c) if c else {})


@router.patch("/company", status_code=status.HTTP_200_OK)
def update_company_settings(payload: CompanyUpdateRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    require_company_wide(current_user)
    # The screen sends every field back; an emptied contact detail arrives as null and is cleared.
    patch = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k not in ("name", "kyc_deadline_days", "rent_reminders_enabled")}
    if patch.get("email"):
        patch["email"] = patch["email"].lower()
        if not re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+", patch["email"]) \
                and patch["email"] != (repo.get_company(current_user.company_id) or {}).get("email"):
            raise BadRequestError("Enter a valid email address. Alerts about sign-ups are sent to it.")
    c = repo.update_company(current_user.company_id, patch) if patch else repo.get_company(current_user.company_id)
    return APIResponse(success=True, message="Company updated.", data=_company_out(c))
