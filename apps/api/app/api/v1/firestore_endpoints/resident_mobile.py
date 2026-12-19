"""DATA_BACKEND=firestore: the resident app's own home/pay screens, so a resident who logs in
(owner-onboarded, or self-registered and approved) sees a working dashboard, not a broken one.
The rotating meal-pass QR is out of scope for the demo path (see CHANGES_SUMMARY follow-up) --
meal-pass only reports whether the kitchen module is on."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field

from app.core.exceptions import BadRequestError, NotFoundError
from app.firestore_db import ops, repo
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
    bills = ops.resident_open_bills(r, repo.list_payments_for_resident(r["id"]))
    due = round(sum(float(b["amount"]) - float(b.get("paid_amount") or 0) for b in bills if b["status"] != "PAID"), 2)
    rent = next((b for b in bills if b["invoice_type"] == "RENT"), None)
    return APIResponse(success=True, message="Dashboard.", data={
        "resident_info": {"full_name": r.get("full_name")},
        "stay_details": {"property_name": r.get("property_name"), "room_number": r.get("room_number"),
                          "bed_number": r.get("bed_number"), "monthly_rent": r.get("monthly_rent", 0)},
        "rent_summary": {"outstanding_dues": due, "rent_due_date": rent["due_date"] if rent and rent["status"] != "PAID" else None, "current_rent_amount": r.get("monthly_rent", 0)},
    })


@router.get("/food-menu", status_code=status.HTTP_200_OK)
def get_food_menu(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    by_day: dict[str, list[dict]] = {}
    for item in repo.list_food_menu(r["property_id"]):
        if not item.get("is_active", True):
            continue
        by_day.setdefault(item["day_of_week"], []).append({
            "id": item["id"], "has_image": bool(item.get("has_image")),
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
        "kyc_status": r.get("kyc_status", "PENDING"), "kyc_submitted": bool(r.get("kyc_submitted", False)),
        "days_left": r.get("kyc_days_left"), "kyc_notes": r.get("kyc_notes"),
        "enabled": r.get("portal_enabled", True), "reason": r.get("portal_reason"),
    })


@router.get("/invoices", status_code=status.HTTP_200_OK)
def get_my_invoices(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    """Synthesizes this month's rent invoice from the resident's monthly_rent -- there's no
    separate invoices collection in this demo path, so the "invoice" is just this month's rent,
    identified as "{resident_id}:{billing_month}" so /payments/upi/initiate can parse it back
    without a lookup table. Matches pay.tsx's Invoice shape and its "INV-YYYYMM..." regex."""
    r = _my_resident(current_user)
    payments = repo.list_payments_for_resident(r["id"])
    waiting = {(p.get("charge_id") or p.get("billing_month")) for p in payments if p.get("status") == "PENDING_VERIFICATION"}
    out = []
    for bill in ops.resident_open_bills(r, payments):
        outstanding = max(0.0, round(float(bill["amount"]) - float(bill.get("paid_amount") or 0), 2))
        key = bill["id"] if bill["id"].startswith("chg_") else bill["billing_month"]
        pending = key in waiting
        label = "PAID" if outstanding <= 0 else "PENDING_VERIFICATION" if pending else "UNPAID"
        out.append({
            "id": bill["id"], "invoice_number": bill["invoice_number"], "invoice_type": bill["invoice_type"],
            "billing_month": bill["billing_month"], "amount": bill["amount"], "outstanding_balance": outstanding,
            "due_date": bill["due_date"], "status": label, "can_pay": outstanding > 0 and not pending,
        })
    return APIResponse(success=True, message="Invoices.", data=out)


@router.get("/payments", status_code=status.HTTP_200_OK)
def get_my_payments(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    items = [{
        "id": p["id"], "payment_number": p["id"][:8].upper(), "amount": p["amount"], "status": p["status"],
        "payment_mode": p.get("method"), "created_at": p.get("created_at"), "paid_at": p.get("paid_at"),
        "billing_month": p.get("billing_month"),
        "invoice_number": f"INV-{(p.get('billing_month') or '').replace('-', '')}-{r['id'][:6].upper()}" if p.get("billing_month") else None,
        "transaction_reference": p.get("bank_reference"),
        "receipt_id": p["id"] if p["status"] == "SUCCESS" else None,
        "receipt_number": f"RCPT-{p['id'][:8].upper()}" if p["status"] == "SUCCESS" else None,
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
    ops.notify_owners(c["company_id"], title=f"New complaint: {payload.title}",
                      body=f"{r.get('full_name')} (Room {r.get('room_number') or '-'}) reported: {payload.title}.",
                      kind="COMPLAINT", link="/manage/complaints")
    return APIResponse(success=True, message="Complaint sent.", data=c)


@router.post("/complaints/upload-photo", status_code=status.HTTP_200_OK)
async def upload_complaint_photo(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    """No object storage is configured in this deployment (same disclosed gap as food-menu
    images) -- accepts the upload so the complaint flow doesn't 404, but the photo itself isn't
    persisted anywhere yet; only an empty path is returned."""
    _my_resident(current_user)
    return APIResponse(success=True, message="Received.", data={"photo_path": ""})


@router.get("/profile", status_code=status.HTTP_200_OK)
def get_my_profile(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    prop = repo.get_property(r["property_id"]) or {}
    return APIResponse(success=True, message="Profile.", data={
        "full_name": r.get("full_name", ""), "phone": r.get("phone", ""), "email": r.get("email"),
        "avatar_url": None, "status": r.get("status", "ACTIVE"), "occupation": r.get("occupation"),
        "emergency_contact_name": r.get("emergency_contact_name"), "emergency_contact_phone": r.get("emergency_contact_phone"),
        "stay_details": {
            "property_name": r.get("property_name", ""), "property_address": prop.get("address_line1"),
            "room_number": r.get("room_number"), "bed_number": r.get("bed_number"),
            "check_in_date": r.get("check_in_date"), "monthly_rent": r.get("monthly_rent", 0),
        },
    })


@router.get("/deposit", status_code=status.HTTP_200_OK)
def get_my_deposit(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    held = float(r.get("security_deposit") or 0)
    return APIResponse(success=True, message="Deposit.", data={
        "deposit_held": held, "refund_percent": 50, "refund_on_exit": held / 2,
    })


@router.post("/exit-request", status_code=status.HTTP_200_OK)
def request_exit(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    repo.update_resident(r["id"], {"status": "NOTICE_PERIOD"})
    return APIResponse(success=True, message="Exit requested.", data={"status": "NOTICE_PERIOD"})


@router.get("/settings", status_code=status.HTTP_200_OK)
def get_my_settings(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="Settings.", data={"dark_mode": bool(r.get("dark_mode", False))})


class SettingsUpdateRequest(BaseModel):
    dark_mode: bool


@router.patch("/settings", status_code=status.HTTP_200_OK)
def update_my_settings(payload: SettingsUpdateRequest, current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    repo.update_resident(r["id"], {"dark_mode": payload.dark_mode})
    return APIResponse(success=True, message="Settings updated.", data={"dark_mode": payload.dark_mode})


@router.get("/kyc", status_code=status.HTTP_200_OK)
def get_my_kyc(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="KYC.", data={
        "full_name": r.get("full_name", ""), "phone": r.get("phone", ""), "email": r.get("email"),
        "date_of_birth": r.get("date_of_birth") or "", "gender": r.get("gender") or "",
        "occupation": r.get("occupation") or "", "emergency_contact_name": r.get("emergency_contact_name") or "",
        "emergency_contact_phone": r.get("emergency_contact_phone") or "",
        "house_flat_no": r.get("house_flat_no") or "", "street": r.get("street") or "",
        "landmark": r.get("landmark") or "", "city": r.get("city") or "", "state": r.get("state") or "",
        "pincode": r.get("pincode") or "", "kyc_status": r.get("kyc_status", "PENDING"),
        "kyc_submitted": bool(r.get("kyc_submitted", False)), "kyc_notes": r.get("kyc_notes"),
        "days_left": r.get("kyc_days_left"), "enabled": r.get("portal_enabled", True),
    })


@router.post("/kyc", status_code=status.HTTP_200_OK)
async def submit_my_kyc(request: Request, current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    """Multipart form (matches complete-kyc.tsx's FormData). ID photos are stored as base64 on
    their own Firestore doc (see repo.save_kyc_document) -- no object storage bucket is available
    for this deployment, so this is the zero-infrastructure fallback."""
    r = _my_resident(current_user)
    form = await request.form()
    fields = {k: v for k, v in form.items() if isinstance(v, str)}
    allowed = ("date_of_birth", "gender", "occupation", "emergency_contact_name", "emergency_contact_phone",
               "house_flat_no", "street", "landmark", "city", "state", "pincode")
    patch = {k: fields[k] for k in allowed if k in fields}
    patch["kyc_submitted"] = True
    patch["kyc_status"] = "SUBMITTED"

    photos: list[tuple[str, str, bytes]] = []
    for key, value in form.items():
        if key.endswith("_file") and hasattr(value, "read"):
            doc_type = key[: -len("_file")]
            content = await value.read()
            if not content:
                continue
            if len(content) > repo.MAX_KYC_DOC_BYTES:
                raise BadRequestError(
                    f"{doc_type.replace('_', ' ').title()} photo is too large "
                    f"({len(content) // 1024} KB). Please retake it at a lower resolution and try again."
                )
            photos.append((doc_type, value.content_type or "image/jpeg", content))

    repo.update_resident(r["id"], patch)
    for doc_type, content_type, content in photos:
        repo.save_kyc_document(r["id"], doc_type, content_type, content)
    ops.notify_owners(r["company_id"], title=f"KYC to check: {r.get('full_name')}",
                      body=f"{r.get('full_name')} uploaded their ID documents. Review and verify them.",
                      kind="KYC_SUBMITTED", link=f"/manage/resident/{r['id']}")

    return APIResponse(success=True, message="Submitted for review.", data={})


@router.get("/property-contacts", status_code=status.HTTP_200_OK)
def get_property_contacts(current_user: FSUser = Depends(require_fs_roles("RESIDENT"))):
    r = _my_resident(current_user)
    prop = repo.get_property(r["property_id"]) or {}
    staff = [s for s in repo.list_staff(current_user.company_id) if s.get("property_id") == r["property_id"]]

    def _contact(s: dict) -> dict:
        role = (s.get("role") or "").upper()
        return {"id": s["id"], "name": s.get("name", ""), "role": s.get("role", ""), "phone": s.get("phone", ""),
                "availability_hours": None, "is_emergency": role in ("SECURITY", "CARETAKER", "NIGHT_CARETAKER")}

    manager = next((s for s in staff if (s.get("role") or "").upper() in ("MANAGER", "PROPERTY_MANAGER")), None)
    caretaker = next((s for s in staff if (s.get("role") or "").upper() in ("SECURITY", "CARETAKER", "NIGHT_CARETAKER")), None)
    others = [s for s in staff if s is not manager and s is not caretaker]
    return APIResponse(success=True, message="Contacts.", data={
        "property_name": prop.get("name", ""), "property_phone": prop.get("contact_phone"),
        "property_manager": _contact(manager) if manager else None,
        "night_caretaker_security": _contact(caretaker) if caretaker else None,
        "staff_contacts": [_contact(s) for s in others],
    })
