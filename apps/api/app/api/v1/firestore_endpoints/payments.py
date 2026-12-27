"""DATA_BACKEND=firestore: the owner's "pending to settle" list and "mark as paid" action, plus
the resident app's UPI pay flow (initiate a payment, come back from the UPI app, owner settles).
Bank-side auto-verification, Razorpay and receipts/CSV export are out of scope for the demo path
(see CHANGES_SUMMARY follow-up) — the owner confirms receipt by eye and settles manually, which
is what "mark the payment as done" needs."""
import hashlib
import hmac
import json
import re
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AfterValidator, BaseModel, Field, field_validator

from app.core.config import settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.firestore_db import ops, repo, screens, summaries
from app.firestore_db.auth_deps import FSUser, own_property, owns_record, require_active_resident, require_fs_roles
from app.schemas.common import APIResponse, PaginatedData

router = APIRouter()
OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")


# One per opened form in the app, so the same form sent twice is recorded once. Older apps do not send it.
RepeatKey = Annotated[Optional[str], Field(max_length=100)]
def whole_paise(v: float) -> float:
    """Rupees with at most 2 decimals: 10.5 and 750 pass, 10.009 is refused rather than silently rounded."""
    if abs(v * 100 - round(v * 100)) > 1e-6:
        raise ValueError("amount must be in whole paise (at most 2 decimals)")
    return round(v, 2)


Money = Annotated[float, Field(ge=0.01, le=99_999_999, allow_inf_nan=False), AfterValidator(whole_paise)]


class SettleRequest(BaseModel):
    bank_reference: str = Field(min_length=1, max_length=150)
    notes: Optional[str] = Field(default=None, max_length=1000)


class ManualPaymentRequest(BaseModel):
    resident_id: str
    amount: Money
    notes: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: RepeatKey = None


class UpiInitiateRequest(BaseModel):
    invoice_id: str = Field(max_length=100)
    # Accepted for older apps. Repeat taps are already safe: one waiting payment per bill.
    idempotency_key: Optional[str] = None


def _parse_invoice_id(invoice_id: str) -> tuple[str, str]:
    """Reverses the "{resident_id}:{billing_month}" id /resident/invoices hands out."""
    resident_id, _, billing_month = invoice_id.partition(":")
    if not resident_id or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", billing_month):
        raise BadRequestError("Invalid invoice.")
    return resident_id, billing_month


def _out(p: dict) -> dict:
    return {
        "id": p["id"], "payment_number": p["id"][:8].upper(), "amount": p["amount"], "status": p["status"],
        "payment_mode": p.get("method"), "resident_name": p.get("resident_name"), "invoice_number": p.get("invoice_number"),
        "transaction_ref": p.get("bank_reference") or p.get("txn_ref"),
        "bank_reference": p.get("bank_reference"),
        "utr_number": p.get("bank_reference"),
        "notes": p.get("notes"),
        "rejection_reason": p.get("reconcile_notes"),
        "created_at": p.get("created_at"),
        "is_settled": p["status"] == "SUCCESS", "paid_at": p.get("paid_at"), "billing_month": p.get("billing_month"),
        "receipt_id": p["id"] if p["status"] == "SUCCESS" else None,
        "receipt_number": f"RCPT-{p['id'][:8].upper()}" if p["status"] == "SUCCESS" else None,
        # The resident said they paid (cash requests count as said). An open UPI attempt nobody reported is
        # just someone who opened their UPI app.
        "reported_paid": bool(p.get("alerted")) or (p.get("method") or "").upper() == "CASH",
        "resident_reference": p.get("upi_txn_id") or p.get("upi_approval_ref"),
        "room_number": p.get("room_number"),
    }


def _audit(action: str, p: dict, current_user: FSUser, **details) -> None:
    repo.write_audit(action, company_id=current_user.company_id, resource_id=p["id"],
                     actor={"id": current_user.id, "name": current_user.full_name},
                     details={"resident_id": p.get("resident_id"), "amount": p.get("amount"), "method": p.get("method"),
                              "billing_month": p.get("billing_month"), **details})


def _own_property(property_id: str, current_user: FSUser) -> dict:
    return own_property(property_id, current_user)


def _own_payment(payment_id: str, current_user: FSUser) -> dict:
    p = repo.get_payment(payment_id)
    if not owns_record(p, current_user):
        raise NotFoundError("Payment not found.")
    return p


CURSOR = r"^[A-Za-z0-9_=-]{1,300}$"


@router.get("", response_model=APIResponse[PaginatedData[dict]], status_code=status.HTTP_200_OK)
def list_payments(property_id: str = Query(...), page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500),
                  after: Optional[str] = Query(None, pattern=CURSOR), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """UPI payments waiting for the owner: "I have paid" first, then newest first. Page with `after` or `page`."""
    _own_property(property_id, current_user)
    waiting = summaries.newest_first(repo.list_payments(property_id, status="PENDING_VERIFICATION"))
    waiting.sort(key=lambda p: not p.get("alerted"))  # stable, so newest first within each group
    if after and (at := summaries.decode_cursor(after)) and at[-1] in (ids := [p["id"] for p in waiting]):
        rows = waiting[ids.index(at[-1]) + 1:]
        items = rows[:page_size]
        more = len(rows) > page_size
    else:
        items = waiting[(page - 1) * page_size:page * page_size]
        more = len(waiting) > page * page_size
    nxt = summaries.encode_cursor(items[-1]["id"]) if more and items else None
    return APIResponse(success=True, message=f"{len(waiting)} payments.",
                        data=PaginatedData(items=[_out(p) for p in items], total=len(waiting), page=page, page_size=page_size,
                                           total_pages=max(1, -(-len(waiting) // page_size)), next_cursor=nxt))


@router.get("/history", status_code=status.HTTP_200_OK)
def get_payment_history(property_id: Optional[str] = Query(None), paged: bool = Query(False),
                        page_size: int = Query(50, ge=1, le=200), after: Optional[str] = Query(None, pattern=CURSOR),
                        current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Confirmed payments, newest first. With paged=true: {items, total, next_cursor} one page at a time
    (pass next_cursor back as `after`); else all of them (older apps)."""
    if not property_id:
        empty = {"items": [], "total": 0, "page_size": page_size, "next_cursor": None}
        return APIResponse(success=True, message="0 payments.", data=empty if paged else [])
    prop = _own_property(property_id, current_user)
    got = screens.history_page(prop, after, page_size) if paged else None
    if got is None:
        items = repo.list_payments(property_id, status="SUCCESS")
        if not paged:
            return APIResponse(success=True, message=f"{len(items)} payments.", data=[_out(p) for p in items])
        rows, nxt = summaries.page_of(summaries.newest_first(items), page_size, after=after)
        got = rows, len(items), nxt
    rows, total, nxt = got
    return APIResponse(success=True, message=f"{total} payments.",
                        data={"items": [_out(p) for p in rows], "total": total, "page_size": page_size, "next_cursor": nxt})


@router.get("/{payment_id}/status", status_code=status.HTTP_200_OK)
def get_payment_status(payment_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    p = _own_payment(payment_id, current_user)
    return APIResponse(success=True, message="Payment status.", data=_out(p))


@router.post("/manual", status_code=status.HTTP_201_CREATED)
def record_manual_payment(payload: ManualPaymentRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    resident = repo.get_resident(payload.resident_id)
    if not owns_record(resident, current_user):
        raise NotFoundError("Resident not found.")
    bill = ops.resolve_bill(f"{resident['id']}:{ops.this_month()}")
    if not bill:
        raise BadRequestError("No rent is due from this resident.")
    p, _ = ops.collect_on_bill(bill, resident, amount=payload.amount, method="MANUAL", bank_reference=None,
                               notes=payload.notes, key=payload.idempotency_key)
    _audit("PAYMENT_RECORDED", p, current_user)
    return APIResponse(success=True, message="Payment recorded as paid.", data=_out(p))


@router.post("/upi/initiate", status_code=status.HTTP_201_CREATED)
def initiate_upi_rent_payment(payload: UpiInitiateRequest, current_user: FSUser = Depends(require_active_resident)):
    resident = repo.get_resident_by_user_id(current_user.id)
    if not resident:
        raise NotFoundError("Resident profile not found for this account.")
    _payee()  # fail before creating anything if the PG's UPI ID is not set up
    if payload.invoice_id.startswith("chg_"):
        bill = ops.get_charge(payload.invoice_id)
        if not bill or bill.get("resident_id") != resident["id"]:
            raise NotFoundError("Invoice not found.")
        note = f"{bill['invoice_type'].title()} {bill['billing_month']}"
    else:
        resident_id, billing_month = _parse_invoice_id(payload.invoice_id)
        if resident_id != resident["id"]:
            raise NotFoundError("Invoice not found.")
        if billing_month not in ops.payable_months():
            raise BadRequestError("This month's rent cannot be paid here. Refresh your bills and try again.")
        bill = ops.resolve_bill(payload.invoice_id)
        if not bill:
            raise BadRequestError("No rent is due.")
        note = f"Rent {billing_month}"
    return _upi_response(ops.open_upi_payment(resident, bill), note, resident)


def _alert_owner_once(p: dict, resident: dict) -> None:
    """Tell the owner to check their bank -- once the resident says they paid, not when they
    merely open the UPI app (they may cancel there)."""
    if p.get("alerted") or not ops.claim_payment_alert(p["id"]):
        return
    ops.notify_owners(resident["company_id"], title=f"UPI payment to confirm: {resident.get('full_name')}",
                      body=f"{resident.get('full_name')} says they paid ₹{float(p['amount']):,.0f}. Check your bank and confirm.",
                      kind="PAYMENT", link="/owner/money?tab=confirm",
                      dedupe_key=f"PAYMENT:{resident['id']}:{p.get('charge_id') or p.get('billing_month')}",
                      property_id=p.get("property_id") or resident.get("property_id"))


def _payee(company_id: Optional[str] = None) -> tuple[str, str]:
    """The business's one UPI account, from the server's settings only (production will not start without it).
    Outside production the payee name may be left empty: the business's own name is shown instead."""
    vpa, name = settings.upi_payee
    if not vpa:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="PG business UPI ID (UPI_PAYEE_VPA) is not configured. Please contact the PG management.")
    if not name and company_id:
        name = ((repo.get_company(company_id) or {}).get("name") or "").strip()
    return vpa, name or vpa


def _statement_note(note: str, resident: dict) -> str:
    """The UPI note, which is what the owner sees on the bank statement: what it is for, plus the room and
    first name, so 180 lines of "Rent 2026-12" can be told apart. Plain letters and digits only (some UPI
    apps drop the note otherwise) and short (apps cut it at about 50 characters)."""
    first = re.sub(r"[^A-Za-z0-9]", "", ((resident.get("full_name") or "").split() or [""])[0])[:12]
    room = re.sub(r"[^A-Za-z0-9-]", "", str(resident.get("room_number") or ""))[:8]
    return " ".join(x for x in (note, f"Room {room}" if room else "", first) if x)[:50]


def _upi_response(p: dict, note: str, resident: dict):
    vpa, name = _payee(resident.get("company_id"))
    note = _statement_note(note, resident)
    txn_ref = p.get("txn_ref") or f"TXN{p['id'].replace('-', '')[:12].upper()}"
    if not p.get("txn_ref"):
        repo.update_payment(p["id"], {"txn_ref": txn_ref})
    upi_uri = (f"upi://pay?pa={quote(vpa)}&pn={quote(name)}&am={float(p['amount']):.2f}&cu=INR"
               f"&tr={quote(txn_ref)}&tn={quote(note)}")
    return APIResponse(success=True, message="UPI payment initiated.", data={
        "payment_id": p["id"], "payment_number": f"PAY-UPI-{p['id'][:8].upper()}", "transaction_ref": txn_ref,
        "amount": p["amount"], "currency": "INR", "payee_vpa": vpa, "payee_name": name, "upi_uri": upi_uri,
        "status": p.get("status"), "note": note,
    })


SUPPORTED_UPI_APPS = [
    {"id": "google_pay", "name": "Google Pay", "package_name": "com.google.android.apps.nbu.paisa.user"},
    {"id": "phonepe", "name": "PhonePe", "package_name": "com.phonepe.app"},
    {"id": "navi", "name": "Navi", "package_name": "com.naviapp"},
    {"id": "paytm", "name": "Paytm", "package_name": "net.one97.paytm"},
    {"id": "bhim", "name": "BHIM", "package_name": "in.org.npci.upiapp"},
]


@router.get("/upi/config", status_code=status.HTTP_200_OK)
def upi_config(current_user: FSUser = Depends(require_fs_roles("RESIDENT", *OWNER_ROLES))):
    vpa, name = _payee(current_user.company_id)
    return APIResponse(success=True, message="UPI payee configuration fetched successfully.", data={
        "payee_vpa": vpa, "payee_name": name, "merchant_code": (settings.UPI_MERCHANT_CODE or "").strip() or None,
        "bank_name": (getattr(settings, "UPI_BANK_NAME", None) or "").strip() or None, "currency": "INR",
        "supported_apps": SUPPORTED_UPI_APPS,
    })


class UpiAppResponse(BaseModel):
    payment_id: str
    status: str = Field(min_length=1, max_length=30)
    txn_ref: Optional[str] = Field(None, max_length=120)
    upi_txn_id: Optional[str] = Field(None, max_length=150)
    approval_ref_no: Optional[str] = Field(None, max_length=150)
    response_code: Optional[str] = Field(None, max_length=50)
    raw_response: Optional[str] = Field(None, max_length=2000)
    app_package: Optional[str] = Field(None, max_length=120)


def _resident_payment(payment_id: str, current_user: FSUser) -> tuple[dict, dict]:
    resident = repo.get_resident_by_user_id(current_user.id)
    p = repo.get_payment(payment_id)
    if not p or not resident or p.get("resident_id") != resident["id"]:
        raise NotFoundError("Payment not found.")
    return p, resident


@router.post("/upi/response", status_code=status.HTTP_200_OK)
def record_upi_app_response(payload: UpiAppResponse, current_user: FSUser = Depends(require_active_resident)):
    """What the resident's UPI app reported. Never marks a payment PAID: success-like results only
    move it to PENDING_VERIFICATION until the owner sees the money in their bank."""
    p, resident = _resident_payment(payload.payment_id, current_user)
    if p.get("status") == "SUCCESS":
        return APIResponse(success=True, message="Payment already confirmed.", data=_out(p))
    st = payload.status.strip().upper()
    patch = {k: v for k, v in {
        "upi_txn_id": payload.upi_txn_id, "upi_approval_ref": payload.approval_ref_no,
        "upi_response_code": payload.response_code, "upi_app": payload.app_package,
        "upi_raw_response": payload.raw_response,
    }.items() if v}
    if st in ("CANCELLED", "CANCELED"):
        new_status = "CANCELLED"
    elif st in ("FAILURE", "FAILED", "NETWORK_ERROR"):
        new_status = "FAILED"
    else:
        new_status = "PENDING_VERIFICATION"
    p = ops.resident_payment_update(p["id"], resident["id"], new_status, patch)
    if p["status"] == "PENDING_VERIFICATION":
        _alert_owner_once(p, resident)
        msg = "UPI response recorded. Payment is awaiting bank/admin verification."
    else:
        msg = f"UPI response recorded with status '{p['status']}'."
    return APIResponse(success=True, message=msg, data=_out(p))


@router.post("/upi/{payment_id}/cancel", status_code=status.HTTP_200_OK)
def cancel_upi_payment(payment_id: str, current_user: FSUser = Depends(require_active_resident)):
    _, resident = _resident_payment(payment_id, current_user)
    p = ops.resident_payment_update(payment_id, resident["id"], "CANCELLED")
    return APIResponse(success=True, message="Payment cancelled.", data=_out(p))


class ReconcileRequest(BaseModel):
    action: str = Field(pattern="^(APPROVE|REJECT)$")
    bank_reference: Optional[str] = Field(default=None, max_length=150)
    notes: Optional[str] = Field(default=None, max_length=1000)


@router.post("/upi/{payment_id}/reconcile", status_code=status.HTTP_200_OK)
def reconcile_upi_payment(payment_id: str, payload: ReconcileRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    p_cur = _own_payment(payment_id, current_user)
    if (p_cur.get("method") or "UPI").upper() == "CASH":
        raise BadRequestError("Cash payments must be confirmed or rejected through the cash confirmation workflow.")
    if payload.action == "APPROVE":
        ops.check_bank_reference(payload.bank_reference)
        p, newly_settled = ops.settle_payment(payment_id, bank_reference=payload.bank_reference, notes=payload.notes)
        if not newly_settled:
            raise BadRequestError("This payment is already confirmed.")
        _audit("PAYMENT_CONFIRMED", p, current_user)
        return APIResponse(success=True, message="Payment marked as paid.", data=_out(p))
    p = ops.reject_payment(payment_id, payload.notes)
    _audit("PAYMENT_REJECTED", p, current_user)
    return APIResponse(success=True, message="Payment rejected.", data=_out(p))


@router.post("/upi/{payment_id}/return", status_code=status.HTTP_200_OK)
def return_from_upi_app(payment_id: str, current_user: FSUser = Depends(require_active_resident)):
    resident = repo.get_resident_by_user_id(current_user.id)
    p = repo.get_payment(payment_id)
    if not p or not resident or p.get("resident_id") != resident["id"]:
        raise NotFoundError("Payment not found.")
    if p.get("status") == "PENDING_VERIFICATION":
        _alert_owner_once(p, resident)
    return APIResponse(success=True, message="Recorded.", data=_out(p))


@router.post("/upi/{payment_id}/admin-settle", status_code=status.HTTP_200_OK)
def admin_settle_upi_payment(payment_id: str, payload: SettleRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    p_cur = _own_payment(payment_id, current_user)
    if (p_cur.get("method") or "UPI").upper() == "CASH":
        raise BadRequestError("Cash payments must be confirmed through the cash confirmation workflow.")
    ops.check_bank_reference(payload.bank_reference)
    p, newly_settled = ops.settle_payment(payment_id, bank_reference=payload.bank_reference, notes=payload.notes)
    if newly_settled:
        _audit("PAYMENT_CONFIRMED", p, current_user)
    return APIResponse(success=True, message="Payment marked as paid." if newly_settled else "This payment was already confirmed.", data=_out(p))


@router.post("/upi/webhook/bank", status_code=status.HTTP_200_OK)
async def bank_direct_upi_webhook(request: Request):
    """Signed bank UPI credit notification webhook (same HMAC contract as the Postgres backend)."""
    if not settings.UPI_BANK_WEBHOOK_SECRET:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Bank webhook secret is not configured.")
    sig = request.headers.get("X-Bank-Signature")
    if not sig:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-Bank-Signature header.")
    raw_body = await request.body()
    expected = hmac.new(settings.UPI_BANK_WEBHOOK_SECRET.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig.removeprefix("sha256=").strip().encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bank webhook signature.")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
    txn_ref = str(payload.get("transaction_ref") or payload.get("tr") or "").strip()
    bank_utr = str(payload.get("bank_reference") or payload.get("utr") or payload.get("rrn") or "").strip()
    event_id = str(payload.get("event_id") or f"upi_bank_{txn_ref}_{bank_utr}").strip()
    st_val = str(payload.get("status") or payload.get("txnStatus") or payload.get("transactionStatus") or "").strip().upper()
    event_val = str(payload.get("event") or payload.get("eventType") or payload.get("type") or "").strip().upper()
    non_credit = ("REVERS", "REFUND", "DEBIT", "CHARGEBACK", "FAIL", "DECLIN", "PENDING", "EXPIR", "CANCEL")
    if st_val not in ("SUCCESS", "SUCCESSFUL", "CREDITED", "COMPLETED", "PAID") or any(w in event_val for w in non_credit):
        return {"status": "recorded_for_review", "message": f"Notification is not a completed credit (status '{st_val[:40]}')."}
    currency = str(payload.get("currency") or payload.get("cu") or "INR").strip().upper()
    if currency != "INR":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unsupported currency '{currency[:10]}'.")
    if not txn_ref or not bank_utr:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Missing transaction_ref or bank_reference.")
    raw_amount = payload.get("amount", payload.get("am"))
    try:
        import math
        amount = float(str(raw_amount).strip())
        if not math.isfinite(amount) or amount <= 0:
            raise ValueError("non-positive")
    except Exception:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid amount format.")
    p, newly_settled = ops.settle_upi_webhook_payment(txn_ref=txn_ref, bank_reference=bank_utr, event_id=event_id, confirmed_amount=amount)
    return {
        "status": "ok",
        "message": "UPI payment settled via direct bank webhook." if newly_settled else "Payment already settled.",
        "payment_number": p["id"][:8].upper(),
    }


class CashInitiateRequest(BaseModel):
    invoice_id: str = Field(max_length=100)
    notes: Optional[str] = Field(default=None, max_length=500)


class CashActionRequest(BaseModel):
    notes: Optional[str] = Field(default=None, max_length=500)


class CashAdminRequest(BaseModel):
    property_id: str
    resident_id: str
    amount: Money
    due_date: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
    invoice_type: str = Field(default="RENT", max_length=50)
    payment_mode: str = Field(default="CASH", max_length=20)
    notes: Optional[str] = Field(default=None, max_length=500)
    idempotency_key: RepeatKey = None


@router.post("/cash/request", status_code=status.HTTP_201_CREATED)
def admin_request_cash_payment(payload: CashAdminRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    from datetime import date as _date

    _own_property(payload.property_id, current_user)
    if (payload.invoice_type or "").strip().upper() != "RENT":
        raise BadRequestError("Collect Cash only supports Rent.")
    if (payload.payment_mode or "").strip().upper() != "CASH":
        raise BadRequestError("Collect Cash only supports CASH payments.")
    try:
        parsed_due = _date.fromisoformat(payload.due_date)
    except ValueError:
        raise BadRequestError("Enter a valid date (YYYY-MM-DD).")
    resident = repo.get_resident(payload.resident_id)
    if not resident or resident.get("property_id") != payload.property_id:
        raise NotFoundError("Resident not found in this PG.")
    billing_month = parsed_due.isoformat()[:7]
    if billing_month > ops.this_month():
        raise BadRequestError("Rent for a future month can't be recorded yet. Record it once that month's bill is out.")
    bill = ops.resolve_bill(f"{resident['id']}:{billing_month}")
    if not bill:
        raise BadRequestError(f"There is no rent bill for {billing_month} for this resident.")
    # Cash the owner or manager has in hand is final straight away, like Record payment on a bill:
    # there is nobody else to confirm it.
    p, still_due = ops.collect_on_bill(bill, resident, amount=payload.amount, method="CASH", bank_reference=None,
                                       notes=(payload.notes or "").strip() or None, key=payload.idempotency_key)
    _audit("PAYMENT_RECORDED", p, current_user, invoice_type="RENT", bill_id=bill["id"])
    left = f" {ops._inr(still_due)} is still due." if still_due > 0 else ""
    return APIResponse(success=True, message=f"Cash recorded.{left}",
                       data={**_out(p), "remaining_balance": still_due})


@router.post("/cash/initiate", status_code=status.HTTP_201_CREATED)
def initiate_cash_payment(payload: CashInitiateRequest, current_user: FSUser = Depends(require_active_resident)):
    resident = repo.get_resident_by_user_id(current_user.id)
    if not resident:
        raise NotFoundError("Resident profile not found for this account.")
    if payload.invoice_id.startswith("chg_"):
        bill = ops.get_charge(payload.invoice_id)
        if not bill or bill.get("resident_id") != resident["id"]:
            raise NotFoundError("Invoice not found.")
    else:
        resident_id, billing_month = _parse_invoice_id(payload.invoice_id)
        if resident_id != resident["id"]:
            raise NotFoundError("Invoice not found.")
        if billing_month not in ops.payable_months():
            raise BadRequestError("This month's rent cannot be paid here. Refresh your bills and try again.")
        bill = ops.resolve_bill(payload.invoice_id)
        if not bill:
            raise BadRequestError("No rent is due.")
    p, created = ops.open_cash_payment(resident, bill, notes=payload.notes)
    if created:
        ops.notify_owners(
            resident["company_id"],
            title=f"Cash payment to confirm: {resident.get('full_name')}",
            body=f"{resident.get('full_name')} reported paying ₹{float(p['amount']):,.0f} in cash. Confirm or reject in Payments.",
            kind="PAYMENT",
            link="/manage/confirm-payments",
            dedupe_key=f"CASH_PAYMENT:{resident['id']}:{p.get('charge_id') or p.get('billing_month')}",
            property_id=p.get("property_id") or resident.get("property_id"),
        )
    return APIResponse(
        success=True,
        message="Cash payment submitted and awaiting admin confirmation." if created else "Cash payment is already pending admin confirmation.",
        data=_out(p),
    )


@router.post("/cash/{payment_id}/confirm", status_code=status.HTTP_200_OK)
def confirm_cash_payment(payment_id: str, payload: CashActionRequest = CashActionRequest(),
                         current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    p_cur = _own_payment(payment_id, current_user)
    if (p_cur.get("method") or "").upper() != "CASH":
        raise BadRequestError("Only cash payments can be confirmed manually here.")
    p, newly_settled = ops.settle_cash_payment(payment_id, notes=payload.notes)
    if newly_settled:
        _audit("CASH_PAYMENT_CONFIRMED", p, current_user)
    return APIResponse(
        success=True,
        message="Cash payment confirmed." if newly_settled else "This cash payment was already confirmed.",
        data=_out(p),
    )


@router.post("/cash/{payment_id}/reject", status_code=status.HTTP_200_OK)
def reject_cash_payment(payment_id: str, payload: CashActionRequest = CashActionRequest(),
                        current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    p_cur = _own_payment(payment_id, current_user)
    if (p_cur.get("method") or "").upper() != "CASH":
        raise BadRequestError("Only cash payments can be rejected here.")
    p = ops.reject_payment(payment_id, payload.notes or "Cash payment rejected by admin.")
    _audit("CASH_PAYMENT_REJECTED", p, current_user)
    return APIResponse(success=True, message="Cash payment rejected.", data=_out(p))


class UndoRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


@router.post("/{payment_id}/undo", status_code=status.HTTP_200_OK)
def undo_payment(payment_id: str, payload: UndoRequest, current_user: FSUser = Depends(require_fs_roles("SUPER_ADMIN"))):
    """Owner only: a payment confirmed by mistake goes back to owed. Kept in the records as REVERSED."""
    _own_payment(payment_id, current_user)
    reason = " ".join(payload.reason.split())
    p = ops.undo_payment(payment_id, reason=reason, actor={"id": current_user.id, "name": current_user.full_name})
    _audit("PAYMENT_UNDONE", p, current_user, reason=reason)
    return APIResponse(success=True, message="Payment undone. The bill is owed again.", data=_out(p))


class CollectRequest(BaseModel):
    resident_id: str
    invoice_id: str
    property_id: str
    collect_amount: Money
    payment_mode: str = Field(default="CASH", max_length=30)
    transaction_reference: Optional[str] = Field(default=None, max_length=150)
    idempotency_key: RepeatKey = None

    _mode = field_validator("payment_mode")(ops.one_of(ops.COLLECT_MODES))


@router.post("/collect", status_code=status.HTTP_201_CREATED)
def collect_payment(payload: CollectRequest, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Owner's "Record payment" on a bill in Who owes: cash, bank transfer or UPI received directly."""
    _own_property(payload.property_id, current_user)
    bill = ops.resolve_bill(payload.invoice_id)
    if not bill or bill.get("resident_id") != payload.resident_id or bill.get("property_id") != payload.property_id:
        raise NotFoundError("Bill not found.")
    resident = repo.get_resident(payload.resident_id)
    if not resident:
        raise NotFoundError("Resident not found.")
    if not bill["id"].startswith("chg_") and bill["billing_month"] > ops.this_month():
        raise BadRequestError("Rent for a future month can't be recorded yet. Record it once that month's bill is out.")
    mode = (payload.payment_mode or "CASH").upper()
    if mode != "CASH":
        ops.check_bank_reference(payload.transaction_reference)
    p, still_due = ops.collect_on_bill(
        bill, resident, amount=payload.collect_amount, method=(payload.payment_mode or "CASH").upper(),
        bank_reference=(payload.transaction_reference or "").strip() or None, key=payload.idempotency_key,
    )
    _audit("PAYMENT_RECORDED", p, current_user, bill_id=payload.invoice_id)
    return APIResponse(success=True, message="Payment recorded.", data={
        "payment_id": p["id"], "receipt_id": p["id"], "receipt_number": f"RCPT-{p['id'][:8].upper()}",
        "remaining_balance": still_due,
    })
