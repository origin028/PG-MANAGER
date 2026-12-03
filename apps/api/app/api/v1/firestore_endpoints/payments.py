"""DATA_BACKEND=firestore: the owner's "pending to settle" list and "mark as paid" action.
UPI auto-detection, Razorpay, receipts/CSV export and the resident-side pay screen are out of
scope for the demo path (see CHANGES_SUMMARY follow-up) — the owner can still record and settle
payments directly, which is what "mark the payment as done" needs."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse, PaginatedData

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


class SettleRequest(BaseModel):
    bank_reference: str = Field(min_length=1)
    notes: Optional[str] = None


class ManualPaymentRequest(BaseModel):
    resident_id: str
    amount: float = Field(gt=0)
    notes: Optional[str] = None


def _out(p: dict) -> dict:
    return {
        "id": p["id"], "payment_number": p["id"][:8].upper(), "amount": p["amount"], "status": p["status"],
        "payment_mode": p.get("method"), "resident_name": p.get("resident_name"), "invoice_number": None,
        "transaction_ref": p.get("bank_reference"), "created_at": p.get("created_at"),
        "is_settled": p["status"] == "SUCCESS", "paid_at": p.get("paid_at"), "billing_month": p.get("billing_month"),
        "receipt_id": None, "receipt_number": p.get("bank_reference"),
    }


def _own_property(property_id: str, current_user: FSUser) -> dict:
    prop = repo.get_property(property_id)
    if not prop or prop.get("company_id") != current_user.company_id:
        raise NotFoundError("Property not found.")
    return prop


def _own_payment(payment_id: str, current_user: FSUser) -> dict:
    p = repo.get_payment(payment_id)
    if not p or p.get("company_id") != current_user.company_id:
        raise NotFoundError("Payment not found.")
    return p


@router.get("", response_model=APIResponse[PaginatedData[dict]], status_code=status.HTTP_200_OK)
def list_payments(property_id: str = Query(...), page_size: int = Query(100),
                   current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(property_id, current_user)
    items = [_out(p) for p in repo.list_payments(property_id, status="PENDING_VERIFICATION", limit=page_size)]
    return APIResponse(success=True, message=f"{len(items)} payments.",
                        data=PaginatedData(items=items, total=len(items), page=1, page_size=page_size, total_pages=1))


@router.get("/history", response_model=APIResponse[list], status_code=status.HTTP_200_OK)
def get_payment_history(property_id: Optional[str] = Query(None), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    if not property_id:
        return APIResponse(success=True, message="0 payments.", data=[])
    _own_property(property_id, current_user)
    items = repo.list_payments(property_id, status="SUCCESS")
    return APIResponse(success=True, message=f"{len(items)} payments.", data=[_out(p) for p in items])


@router.get("/{payment_id}/status", status_code=status.HTTP_200_OK)
def get_payment_status(payment_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    p = _own_payment(payment_id, current_user)
    return APIResponse(success=True, message="Payment status.", data=_out(p))


@router.post("/manual", status_code=status.HTTP_201_CREATED)
def record_manual_payment(payload: ManualPaymentRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    resident = repo.get_resident(payload.resident_id)
    if not resident or resident.get("company_id") != current_user.company_id:
        raise NotFoundError("Resident not found.")
    p = repo.record_manual_payment(
        company_id=current_user.company_id, property_id=resident["property_id"], resident_id=resident["id"],
        resident_name=resident.get("full_name"), room_number=resident.get("room_number"),
        amount=payload.amount, notes=payload.notes,
    )
    return APIResponse(success=True, message="Payment recorded as paid.", data=_out(p))


@router.post("/upi/{payment_id}/admin-settle", status_code=status.HTTP_200_OK)
def admin_settle_upi_payment(payment_id: str, payload: SettleRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_payment(payment_id, current_user)
    p = repo.admin_settle_payment(payment_id, bank_reference=payload.bank_reference, notes=payload.notes)
    return APIResponse(success=True, message="Payment marked as paid.", data=_out(p))
