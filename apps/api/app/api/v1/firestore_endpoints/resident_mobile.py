"""DATA_BACKEND=firestore: the resident app's own home/pay screens, so a resident who logs in
(owner-onboarded, or self-registered and approved) sees a working dashboard, not a broken one.
"""
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, TooManyRequestsError
from app.core.rate_limit import hit
from app.firestore_db import meals, ops, repo
from app.firestore_db.auth_deps import FSUser, require_active_resident
from app.schemas.common import APIResponse

router = APIRouter()

# The five documents the KYC form asks for; stored under these names, so a resident has at most five.
KYC_DOC_TYPES = ("aadhaar_front", "aadhaar_back", "pan_card", "passport", "resident_selfie")
KYC_FILE_TYPES = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"%PDF-", "application/pdf"))
KYC_TEXT_FIELDS = {"date_of_birth": 10, "gender": 30, "occupation": 100, "emergency_contact_name": 150, "emergency_contact_phone": 20,
                   "house_flat_no": 100, "street": 200, "landmark": 200, "city": 100, "state": 100, "pincode": 10}
MAX_KYC_REQUEST_BYTES = 20 * 1024 * 1024


class ComplaintCreateRequest(BaseModel):
    category: str = Field(default="OTHER", max_length=50, pattern=r"^[A-Za-z0-9 _/&-]+$")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(max_length=2000)
    photo_path: Optional[str] = Field(default=None, max_length=300)


def _my_resident(user: FSUser) -> dict:
    r = repo.get_resident_by_user_id(user.id)
    if not r:
        raise NotFoundError("Resident profile not found for this account.")
    return r


@router.get("/dashboard", status_code=status.HTTP_200_OK)
def get_dashboard(current_user: FSUser = Depends(require_active_resident)):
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
def get_food_menu(current_user: FSUser = Depends(require_active_resident)):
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
def get_meal_pass(current_user: FSUser = Depends(require_active_resident)):
    """Short-lived signed QR for the meal being served now. The app fetches a new one before it expires."""
    r = _my_resident(current_user)
    if not repo.get_kitchen_settings(r["property_id"]).get("enabled", False):
        return APIResponse(success=True, message="Meal passes are not in use.", data={"enabled": False, "meal": None})
    now = datetime.now(timezone.utc)
    current, upcoming = meals.current_meal(r["property_id"], now)
    nxt = {"meal": upcoming.meal, "starts_at": upcoming.start.isoformat()} if upcoming else None
    if current is None:
        return APIResponse(success=True, message="No meal is being served right now.", data={"enabled": True, "meal": None, "next": nxt})
    day = meals.local(now).date()
    token, ttl = meals.issue_pass(r, current.meal, day, now)
    return APIResponse(success=True, message="Meal pass issued.", data={
        "enabled": True, "meal": current.meal, "token": token, "expires_in": ttl, "served_at": meals.served_at(r["id"], day, current.meal),
        "window_ends_at": current.end.isoformat(), "next": nxt,
    })


@router.get("/portal", status_code=status.HTTP_200_OK)
def get_portal_status(current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="Portal status.", data={
        "kyc_status": r.get("kyc_status", "PENDING"), "kyc_submitted": bool(r.get("kyc_submitted", False)),
        "days_left": r.get("kyc_days_left"), "kyc_notes": r.get("kyc_notes"),
        "enabled": r.get("portal_enabled", True), "reason": r.get("portal_reason"),
    })


@router.get("/invoices", status_code=status.HTTP_200_OK)
def get_my_invoices(current_user: FSUser = Depends(require_active_resident)):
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
def get_my_payments(current_user: FSUser = Depends(require_active_resident)):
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
def list_my_complaints(current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="Complaints.", data=repo.list_complaints_for_resident(r["id"]))


@router.post("/complaints", status_code=status.HTTP_201_CREATED)
def create_my_complaint(payload: ComplaintCreateRequest, current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    prop = repo.get_property(r["property_id"])
    c = repo.create_complaint(
        company_id=prop["company_id"] if prop else current_user.company_id, property_id=r["property_id"],
        resident_id=r["id"], resident_name=r.get("full_name", ""), room_number=r.get("room_number", ""),
        category=payload.category, title=payload.title, description=payload.description, photo_path=payload.photo_path,
    )
    ops.notify_owners(c["company_id"], title=f"New complaint: {payload.title}",
                      body=f"{r.get('full_name')} (Room {r.get('room_number') or '-'}) reported: {payload.title}.",
                      kind="COMPLAINT", link="/manage/complaints", dedupe_key=f"COMPLAINT:{r['id']}")
    return APIResponse(success=True, message="Complaint sent.", data=c)


@router.post("/complaints/upload-photo", status_code=status.HTTP_200_OK)
async def upload_complaint_photo(current_user: FSUser = Depends(require_active_resident)):
    """No object storage is configured in this deployment (same disclosed gap as food-menu
    images) -- accepts the upload so the complaint flow doesn't 404, but the photo itself isn't
    persisted anywhere yet; only an empty path is returned."""
    _my_resident(current_user)
    return APIResponse(success=True, message="Received.", data={"photo_path": ""})


@router.get("/profile", status_code=status.HTTP_200_OK)
def get_my_profile(current_user: FSUser = Depends(require_active_resident)):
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
def get_my_deposit(current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    held = float(r.get("security_deposit") or 0)
    return APIResponse(success=True, message="Deposit.", data={
        "deposit_held": held, "refund_percent": 50, "refund_on_exit": held / 2,
    })


@router.post("/exit-request", status_code=status.HTTP_200_OK)
def request_exit(current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    repo.update_resident(r["id"], {"status": "NOTICE_PERIOD"})
    return APIResponse(success=True, message="Exit requested.", data={"status": "NOTICE_PERIOD"})


@router.get("/settings", status_code=status.HTTP_200_OK)
def get_my_settings(current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    return APIResponse(success=True, message="Settings.", data={"dark_mode": bool(r.get("dark_mode", False))})


class SettingsUpdateRequest(BaseModel):
    dark_mode: bool


@router.patch("/settings", status_code=status.HTTP_200_OK)
def update_my_settings(payload: SettingsUpdateRequest, current_user: FSUser = Depends(require_active_resident)):
    r = _my_resident(current_user)
    repo.update_resident(r["id"], {"dark_mode": payload.dark_mode})
    return APIResponse(success=True, message="Settings updated.", data={"dark_mode": payload.dark_mode})


@router.get("/kyc", status_code=status.HTTP_200_OK)
def get_my_kyc(current_user: FSUser = Depends(require_active_resident)):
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
async def submit_my_kyc(request: Request, current_user: FSUser = Depends(require_active_resident)):
    """Multipart form (matches complete-kyc.tsx's FormData). ID photos are stored as base64 on
    their own Firestore doc (see ops.submit_kyc) -- no object storage bucket is available
    for this deployment, so this is the zero-infrastructure fallback."""
    r = _my_resident(current_user)
    if r.get("kyc_status") == "VERIFIED":
        raise ConflictError("Your KYC is already verified.")
    if settings.RATE_LIMIT_ENABLED and (wait := hit(f"fs-kyc:{r['id']}", 10, 3600)):
        raise TooManyRequestsError(f"You have sent this several times already. Try again in {wait // 60 + 1} minutes.")
    if int(request.headers.get("content-length") or 0) > MAX_KYC_REQUEST_BYTES:
        raise BadRequestError("Those photos are too large. Please retake them at a lower resolution and try again.")
    form = await request.form(max_files=10, max_fields=40)
    patch: dict = {}
    for key, longest in KYC_TEXT_FIELDS.items():
        value = form.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        if len(value.strip()) > longest:
            raise BadRequestError(f"{key.replace('_', ' ').capitalize()} is too long.")
        patch[key] = value.strip()
    if "date_of_birth" in patch:
        try:
            date.fromisoformat(patch["date_of_birth"])
        except ValueError:
            raise BadRequestError("Date of birth must look like 1999-08-14.")

    photos: dict[str, tuple[str, bytes]] = {}
    for key, value in form.items():
        if not (key.endswith("_file") and hasattr(value, "read")):
            continue
        doc_type = key[: -len("_file")]
        if doc_type not in KYC_DOC_TYPES:
            raise BadRequestError("Unknown document type.")
        content = await value.read()
        if not content:
            continue
        label = doc_type.replace("_", " ").title()
        if len(content) > repo.MAX_KYC_DOC_BYTES:
            raise BadRequestError(f"{label} photo is too large ({len(content) // 1024} KB). Please retake it at a lower resolution and try again.")
        # The type comes from the file itself, never from the sender: the owner's app opens these.
        kind = next((mime for magic, mime in KYC_FILE_TYPES if content.startswith(magic)), None)
        if not kind:
            raise BadRequestError(f"{label} must be a JPG, PNG or PDF file.")
        photos[doc_type] = (kind, content)

    ops.submit_kyc(r["id"], patch, photos)
    ops.notify_owners(r["company_id"], title=f"KYC to check: {r.get('full_name')}",
                      body=f"{r.get('full_name')} uploaded their ID documents. Review and verify them.",
                      kind="KYC_SUBMITTED", link=f"/manage/resident/{r['id']}", dedupe_key=f"KYC_SUBMITTED:{r['id']}")

    return APIResponse(success=True, message="Submitted for review.", data={})


@router.get("/property-contacts", status_code=status.HTTP_200_OK)
def get_property_contacts(current_user: FSUser = Depends(require_active_resident)):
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
