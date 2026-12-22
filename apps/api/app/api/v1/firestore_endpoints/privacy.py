"""Account deletion requests: from the resident's app and from the public website form.

Both only ask. The owner sees the request in their alerts and decides what to remove, because
payment records may have to be kept."""
import re
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field, field_validator

from app.core.rate_limit import rate_limit
from app.firestore_db import privacy, repo
from app.firestore_db.auth_deps import FSUser, require_active_resident
from app.schemas.common import APIResponse

resident_router = APIRouter()  # mounted under /resident
public_router = APIRouter()  # mounted under /public

WEBSITE_ANSWER = "Thanks. If this number belongs to one of our residents, the PG office will contact you about it."


class DeletionRequestIn(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


@resident_router.post("/deletion-request", status_code=status.HTTP_200_OK)
def request_my_account_deletion(payload: DeletionRequestIn = DeletionRequestIn(),
                                current_user: FSUser = Depends(require_active_resident)):
    r = repo.get_resident_by_user_id(current_user.id) or current_user.resident
    privacy.request_deletion(r, source="APP", reason=payload.reason)
    return APIResponse(success=True, message="Request sent. The PG office will contact you before anything is deleted.",
                       data={"requested": True})


class WebsiteDeletionRequestIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=10, max_length=15)
    reason: Optional[str] = Field(default=None, max_length=500)
    website: Optional[str] = Field(default=None, max_length=200)  # honeypot: humans leave it empty

    @field_validator("phone")
    @classmethod
    def indian_mobile(cls, v: str) -> str:
        digits = re.sub(r"\D", "", v)[-10:]
        if not re.fullmatch(r"[6-9]\d{9}", digits):
            raise ValueError("Enter a valid 10-digit mobile number.")
        return digits


@public_router.post("/deletion-requests", status_code=status.HTTP_200_OK,
                    dependencies=[Depends(rate_limit("public-deletion-request", 5, 3600))])
def request_account_deletion_from_website(payload: WebsiteDeletionRequestIn):
    """Same answer whether or not the number is a resident's, so the form can't be used to find out who lives here."""
    if not payload.website:
        for r in privacy.residents_with_phone(payload.phone):
            if r.get("company_id"):
                privacy.request_deletion(r, source="WEBSITE", reason=f"(name given: {payload.name.strip()[:80]}) {payload.reason or ''}")
    return APIResponse(success=True, message=WEBSITE_ANSWER, data=None)
