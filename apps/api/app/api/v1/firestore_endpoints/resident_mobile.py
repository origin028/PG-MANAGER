"""DATA_BACKEND=firestore: the resident app's own home/pay screens, so a resident who logs in
(owner-onboarded, or self-registered and approved) sees a working dashboard, not a broken one.
The rotating meal-pass QR is out of scope for the demo path (see CHANGES_SUMMARY follow-up) --
meal-pass only reports whether the kitchen module is on."""
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.core.exceptions import NotFoundError
from app.firestore_db import repo
from app.firestore_db.auth_deps import FSUser, require_fs_roles
from app.schemas.common import APIResponse

router = APIRouter()


class ComplaintCreateRequest(BaseModel):
    category: str = "OTHER"
    title: str = Field(min_length=1, max_length=200)
    description: str
    photo_path: Optional[str] = None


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
    r = _my_resident(current_user)
    by_day: dict[str, list[dict]] = {}
    for item in repo.list_food_menu(r["property_id"]):
        if not item.get("is_active", True):
            continue
        by_day.setdefault(item["day_of_week"], []).append({
            "meal_type": item["meal_type"], "dishes": item.get("dishes", []),
            "start_time": item.get("start_time"), "end_time": item.get("end_time"),
        })
    return APIResponse(success=True, message="Menu.", data={"menu_by_day": by_day})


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


@router.get("/complaints", status_code=status.HTTP_200_OK)
def list_my_complaints(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="Complaints.", data=repo.list_complaints_for_resident(r["id"]))


@router.post("/complaints", status_code=status.HTTP_201_CREATED)
def create_my_complaint(payload: ComplaintCreateRequest, current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    prop = repo.get_property(r["property_id"])
    c = repo.create_complaint(
        company_id=prop["company_id"] if prop else current_user.company_id, property_id=r["property_id"],
        resident_id=r["id"], resident_name=r.get("full_name", ""), room_number=r.get("room_number", ""),
        category=payload.category, title=payload.title, description=payload.description, photo_path=payload.photo_path,
    )
    return APIResponse(success=True, message="Complaint sent.", data=c)
