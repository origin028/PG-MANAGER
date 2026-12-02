"""DATA_BACKEND=firestore: the resident app's own home/pay screens, so a resident who logs in
(owner-onboarded, or self-registered and approved) sees a working dashboard, not a broken one.
The rotating meal-pass QR and the food menu editor are out of scope for the demo path (see
CHANGES_SUMMARY follow-up) — meal-pass only reports whether the kitchen module is on."""
from fastapi import APIRouter, Depends, status

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()


def _my_resident(user: FSUser) -> dict:
    r = repo.get_resident_by_user_id(user.id)
    if not r:
        raise NotFoundError("Resident profile not found for this account.")
    return r


@router.get("/dashboard", status_code=status.HTTP_200_OK)
def get_dashboard(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    due = sum(p["amount"] for p in repo.list_payments_for_resident(r["id"]) if p.get("status") == "PENDING_VERIFICATION")
    return APIResponse(success=True, message="Dashboard.", data={
        "resident_info": {"full_name": r.get("full_name")},
        "stay_details": {"property_name": r.get("property_name"), "room_number": r.get("room_number"),
                          "bed_number": r.get("bed_number"), "monthly_rent": r.get("monthly_rent", 0)},
        "rent_summary": {"outstanding_dues": due, "rent_due_date": None, "current_rent_amount": r.get("monthly_rent", 0)},
    })


@router.get("/food-menu", status_code=status.HTTP_200_OK)
def get_food_menu(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    return APIResponse(success=True, message="Menu.", data={"menu_by_day": {}})


@router.get("/meal-pass", status_code=status.HTTP_200_OK)
def get_meal_pass(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    s = repo.get_kitchen_settings(r["property_id"])
    return APIResponse(success=True, message="Meal pass.", data={"enabled": s.get("enabled", False), "token": r["id"]})


@router.get("/portal", status_code=status.HTTP_200_OK)
def get_portal_status(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="Portal status.", data={
        "kyc_status": r.get("kyc_status", "PENDING"), "kyc_submitted": False, "days_left": None, "kyc_notes": None,
    })


@router.get("/invoices", status_code=status.HTTP_200_OK)
def get_my_invoices(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    return APIResponse(success=True, message="Invoices.", data=[])


@router.get("/payments", status_code=status.HTTP_200_OK)
def get_my_payments(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    items = [{
        "id": p["id"], "amount": p["amount"], "status": p["status"], "method": p.get("method"),
        "created_at": p.get("created_at"), "paid_at": p.get("paid_at"), "billing_month": p.get("billing_month"),
    } for p in repo.list_payments_for_resident(r["id"])]
    return APIResponse(success=True, message="Payments.", data=items)
