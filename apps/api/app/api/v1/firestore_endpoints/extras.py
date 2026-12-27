"""DATA_BACKEND=firestore: the routes that used to 404 (or run Postgres code and 500) in this mode --
owner billing ("Who owes", New bill), the Finance screen, the Alerts inbox and push-token
registration, Leads, the website's "Book a visit" form and receipt PDFs. Data lives in
app/firestore_db/ops.py."""
import re
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field, field_validator

from app.api.v1.firestore_endpoints.payments import Money

from app.core.csv_safe import csv_safe
from app.core.exceptions import BadRequestError, NotFoundError, PermissionDeniedError
from app.core.rate_limit import rate_limit
from app.firestore_db import meals, ops, repo
from app.firestore_db.auth_deps import FSUser, get_current_fs_user, homes_of, only_my_homes, own_property, owns_record, require_company_wide, require_fs_roles
from app.firestore_db.fsutil import now_local, this_month, to_local
from app.firestore_db.notifications import send_resident_welcome_email
from app.schemas.common import APIResponse

OWNER_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER")
ID_PATTERN = r"^[A-Za-z0-9-]{1,64}$"  # `after` cursors: the last id of the page before
MONTH_PATTERN = r"^20\d{2}-(0[1-9]|1[0-2])$"
invoices_router = APIRouter()
leads_router = APIRouter()
public_router = APIRouter()
receipts_router = APIRouter()


def _own_property(property_id: str, current_user: FSUser) -> dict:
    return own_property(property_id, current_user)


# ---------------------------------------------------------------------------
# billing
# ---------------------------------------------------------------------------

class BillCreate(BaseModel):
    property_id: str
    resident_id: str
    invoice_type: str = Field(default="RENT", max_length=50)
    amount: Money
    due_date: date
    billing_month: Optional[str] = Field(default=None, pattern=MONTH_PATTERN)
    notes: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=100)  # see payments.RepeatKey

    _type = field_validator("invoice_type")(ops.one_of(ops.BILL_TYPES))


@invoices_router.get("", status_code=status.HTTP_200_OK)
def list_invoices(property_id: str = Query(...), include_paid: bool = Query(False),
                  current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Who owes: this month's rent of everyone living here and every unpaid bill. Bills already paid only
    with include_paid=true (that reads all of them)."""
    prop = _own_property(property_id, current_user)
    items = ops.property_invoices(prop, include_paid)
    return APIResponse(success=True, message=f"{len(items)} bills.", data=items)


@invoices_router.post("", status_code=status.HTTP_201_CREATED)
def create_invoice(payload: BillCreate, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_property(payload.property_id, current_user)
    resident = repo.get_resident(payload.resident_id)
    if not resident or resident.get("property_id") != payload.property_id:
        raise NotFoundError("Resident not found in this PG.")
    kind = (payload.invoice_type or "RENT").strip().upper()
    month = payload.billing_month or payload.due_date.isoformat()[:7]
    if kind == "RENT" and month >= ops.this_month():
        raise BadRequestError("Rent is billed automatically every month from their monthly rent. "
                              "Pick another type (e.g. Electricity) for an extra charge.")
    bill = ops.create_charge(company_id=current_user.company_id, resident=resident, invoice_type=kind,
                             amount=payload.amount, due_date=payload.due_date.isoformat(), billing_month=month,
                             notes=(payload.notes or "").strip() or None, repeat_key=payload.idempotency_key, once=True)
    repo.write_audit("BILL_CREATED", company_id=current_user.company_id, resource_id=bill.get("id") or resident["id"],
                     actor={"id": current_user.id, "name": current_user.full_name},
                     details={"resident_id": resident["id"], "type": kind, "amount": payload.amount, "billing_month": month})
    return APIResponse(success=True, message="Bill created.", data=bill)


# ---------------------------------------------------------------------------
# finance
# ---------------------------------------------------------------------------

def finance(month: Optional[str] = Query(None, pattern=MONTH_PATTERN), property_id: Optional[str] = Query(None),
            months: int = Query(6, ge=3, le=12), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    if property_id:
        _own_property(property_id, current_user)
    else:  # the whole company's money
        require_company_wide(current_user)
    data = ops.finance_report(current_user.company_id, property_id, month or ops.this_month(), months)
    return APIResponse(success=True, message="Monthly finance.", data=data)


# ---------------------------------------------------------------------------
# alerts + push tokens
# ---------------------------------------------------------------------------

def _is_owner(u: FSUser) -> bool:
    """Owner alerts go to the owner and managers; a manager limited to some homes gets only theirs (homes_of)."""
    return u.role_name in OWNER_ROLES


class DeviceTokenIn(BaseModel):
    device_token: str = Field(min_length=1, max_length=255)
    platform: str = Field(default="android", min_length=1, max_length=50)
    device_name: Optional[str] = Field(default=None, max_length=100)


def register_device_token(payload: DeviceTokenIn, current_user: FSUser = Depends(get_current_fs_user)):
    data = ops.save_device_token(current_user.id, payload.device_token, payload.platform, payload.device_name)
    return APIResponse(success=True, message="Device registered.", data=data)


def list_notifications(unread_only: bool = Query(False), limit: int = Query(50, ge=1, le=100),
                       after: Optional[str] = Query(None, pattern=ID_PATTERN),
                       current_user: FSUser = Depends(get_current_fs_user)):
    items = ops.list_notifications(current_user.company_id, current_user.id, _is_owner(current_user), limit, unread_only, after, homes=homes_of(current_user))
    return APIResponse(success=True, message=f"{len(items)} notifications.", data=items)


def unread_count(current_user: FSUser = Depends(get_current_fs_user)):
    n = ops.unread_count(current_user.company_id, current_user.id, _is_owner(current_user), homes=homes_of(current_user))
    return APIResponse(success=True, message="Unread count.", data={"unread_count": n})


def read_all(current_user: FSUser = Depends(get_current_fs_user)):
    n = ops.mark_all_read(current_user.company_id, current_user.id, _is_owner(current_user), homes=homes_of(current_user))
    return APIResponse(success=True, message=f"Marked {n} as read.", data={"updated": n})


def read_one(notification_id: str, current_user: FSUser = Depends(get_current_fs_user)):
    if not ops.mark_read(notification_id, current_user.company_id, current_user.id, _is_owner(current_user), homes=homes_of(current_user)):
        raise NotFoundError("Notification not found.")
    return APIResponse(success=True, message="Marked as read.", data={"id": notification_id})


def install_notifications(router: APIRouter) -> None:
    """Replaces the placeholder unread-count on the shared notifications router."""
    router.routes[:] = [r for r in router.routes if getattr(r, "path", "") != "/unread-count"]
    router.add_api_route("/device-token", register_device_token, methods=["POST"])
    router.add_api_route("", list_notifications, methods=["GET"])
    router.add_api_route("/unread-count", unread_count, methods=["GET"])
    router.add_api_route("/read-all", read_all, methods=["POST"])
    router.add_api_route("/{notification_id}/read", read_one, methods=["PATCH"])


# ---------------------------------------------------------------------------
# leads
# ---------------------------------------------------------------------------

LEAD_STATUSES = {"NEW", "CONTACTED", "VISIT_SCHEDULED", "BOOKED", "LOST", "CONVERTED"}


class LeadIn(BaseModel):
    property_id: str
    name: str = Field(min_length=1, max_length=150)
    phone: str = Field(min_length=5, max_length=30)
    email: Optional[str] = Field(default=None, max_length=255)
    source: Optional[str] = Field(default="WALK_IN", max_length=50)
    requirement: Optional[str] = Field(default=None, max_length=1000)
    notes: Optional[str] = Field(default=None, max_length=2000)


class LeadPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    phone: Optional[str] = Field(default=None, min_length=5, max_length=30)
    email: Optional[str] = Field(default=None, max_length=255)
    status: Optional[str] = Field(default=None, max_length=30)
    requirement: Optional[str] = Field(default=None, max_length=1000)
    notes: Optional[str] = Field(default=None, max_length=2000)
    visit_date: Optional[str] = Field(default=None, max_length=40)
    follow_up_date: Optional[str] = Field(default=None, max_length=40)


class LeadConvertIn(BaseModel):
    room_id: Optional[str] = None
    bed_id: Optional[str] = None
    monthly_rent: Optional[float] = Field(default=None, ge=0, le=99_999_999, allow_inf_nan=False)
    security_deposit: Optional[float] = Field(default=None, ge=0, le=99_999_999, allow_inf_nan=False)


def _own_lead(lead_id: str, current_user: FSUser) -> dict:
    lead = ops.get_lead(lead_id)
    if not owns_record(lead, current_user):
        raise NotFoundError("Lead not found.")
    return lead


@leads_router.get("", status_code=status.HTTP_200_OK)
def list_leads(property_id: Optional[str] = Query(None), limit: int = Query(200, ge=1, le=500),
               after: Optional[str] = Query(None, pattern=ID_PATTERN), paged: bool = Query(False),
               current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """Newest first. For older ones, pass the last id received as `after`. With paged=true the reply is
    {items, total, next_cursor}."""
    if property_id:
        _own_property(property_id, current_user)
    got = ops.list_leads(current_user.company_id, property_id, limit + 1 if paged else limit, after)
    nxt = got[limit - 1]["id"] if len(got) > limit else None
    items = only_my_homes(got[:limit], current_user)
    if not paged:
        return APIResponse(success=True, message=f"{len(items)} leads.", data=items)
    return APIResponse(success=True, message=f"{len(items)} leads.", data={
        "items": items, "total": ops.count_leads(current_user.company_id, property_id, homes_of(current_user)),
        "page_size": limit, "next_cursor": nxt})


@leads_router.post("", status_code=status.HTTP_201_CREATED)
def create_lead(payload: LeadIn, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = _own_property(payload.property_id, current_user)
    lead = ops.create_lead(company_id=current_user.company_id, property_id=prop["id"], property_name=prop.get("name"),
                           name=payload.name.strip(), phone=payload.phone.strip(), email=payload.email,
                           source=(payload.source or "WALK_IN").upper(), requirement=payload.requirement, notes=payload.notes)
    return APIResponse(success=True, message="Lead added.", data=lead)


@leads_router.get("/{lead_id}", status_code=status.HTTP_200_OK)
def get_lead(lead_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    return APIResponse(success=True, message="Lead.", data=_own_lead(lead_id, current_user))


@leads_router.patch("/{lead_id}", status_code=status.HTTP_200_OK)
def update_lead(lead_id: str, payload: LeadPatch, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_lead(lead_id, current_user)
    patch = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None or k not in ("name", "phone", "status")}
    if "status" in patch:
        patch["status"] = patch["status"].upper()
        if patch["status"] not in LEAD_STATUSES:
            raise BadRequestError("Unknown lead status.")
    return APIResponse(success=True, message="Lead updated.", data=ops.update_lead(lead_id, patch))


@leads_router.delete("/{lead_id}", status_code=status.HTTP_200_OK)
def delete_lead(lead_id: str, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    _own_lead(lead_id, current_user)
    ops.delete_lead(lead_id)
    return APIResponse(success=True, message="Lead deleted.", data={"id": lead_id})


@leads_router.post("/{lead_id}/convert", status_code=status.HTTP_200_OK)
def convert_lead(lead_id: str, payload: LeadConvertIn, current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    lead = _own_lead(lead_id, current_user)
    if lead.get("status") in ("BOOKED", "CONVERTED") and lead.get("resident_id"):
        raise BadRequestError("This lead is already a resident.")
    prop = _own_property(lead["property_id"], current_user)
    if payload.bed_id:
        bed = repo.get_bed(payload.bed_id)
        if not bed or bed.get("property_id") != prop["id"] or bed.get("status") != "AVAILABLE":
            raise BadRequestError("That bed is no longer free. Pick another.")
        payload.room_id = bed["room_id"]
    doc = repo.onboard_resident(
        company_id=current_user.company_id, property_id=prop["id"], property_name=prop.get("name", ""),
        full_name=lead["name"], phone=re.sub(r"\D", "", lead["phone"])[-10:], email=lead.get("email"),
        extra={"monthly_rent": payload.monthly_rent or 0, "security_deposit": payload.security_deposit or 0,
               "check_in_date": meals.local().date().isoformat(), "room_id": payload.room_id, "bed_id": payload.bed_id},
    )
    invite = send_resident_welcome_email(doc) if doc.get("email") else False
    ops.update_lead(lead_id, {"status": "BOOKED", "resident_id": doc["id"]})
    fresh = repo.get_resident(doc["id"]) or doc
    return APIResponse(success=True, message="Resident created.", data={
        "lead_id": lead_id, "resident_id": doc["id"], "user_id": fresh.get("user_id"), "status": "BOOKED",
        "message": f"{lead['name']} is now a resident.", "invite_sent": invite,
    })


# ---------------------------------------------------------------------------
# website "Book a visit"
# ---------------------------------------------------------------------------

class EnquiryIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    phone: str = Field(min_length=10, max_length=15)
    property_id: str
    message: Optional[str] = Field(default=None, max_length=500)
    website: Optional[str] = Field(default=None, max_length=200)  # honeypot: humans leave it empty

    @field_validator("phone")
    @classmethod
    def indian_mobile(cls, v: str) -> str:
        digits = re.sub(r"\D", "", v)[-10:]
        if not re.fullmatch(r"[6-9]\d{9}", digits):
            raise ValueError("Enter a valid 10-digit mobile number.")
        return digits

    @field_validator("name", "message")
    @classmethod
    def strip(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() if v else v


@public_router.post("/enquiries", status_code=status.HTTP_201_CREATED,
                    dependencies=[Depends(rate_limit("public-enquiry", 5, 3600))])
def create_enquiry(payload: EnquiryIn):
    if payload.website:
        return APIResponse(success=True, message="Thanks. We will call you shortly.", data=None)
    prop = repo.get_property(payload.property_id)
    if not prop or prop.get("is_active") is False:
        raise NotFoundError("Home not found.")
    if ops.claim_enquiry(prop["id"], payload.phone):  # the same person asking again today is already in Leads
        ops.create_lead(company_id=prop["company_id"], property_id=prop["id"], property_name=prop.get("name"),
                        name=payload.name, phone=payload.phone, source="WEBSITE", requirement=payload.message or None)
        ops.notify_owners(prop["company_id"], title=f"New visit request: {payload.name}",
                          body=f"{payload.name} ({payload.phone}) wants to visit {prop.get('name')}.",
                          kind="LEAD", link="/manage/leads", dedupe_key=f"LEAD:{prop['id']}", property_id=prop["id"])
    return APIResponse(success=True, message="Thanks. We will call you shortly.", data=None)


# ---------------------------------------------------------------------------
# receipts (one per settled payment; the receipt id is the payment id)
# ---------------------------------------------------------------------------

@receipts_router.get("/{receipt_id}/pdf", status_code=status.HTTP_200_OK)
def receipt_pdf(receipt_id: str, current_user: FSUser = Depends(get_current_fs_user)):
    from app.services.pdf_service import build_receipt_pdf

    p = repo.get_payment(receipt_id)
    if not p or p.get("status") != "SUCCESS" or not owns_record(p, current_user):
        raise NotFoundError("Receipt not found.")
    if current_user.role_name == "RESIDENT":
        me = repo.get_resident_by_user_id(current_user.id)
        if not me or me["id"] != p.get("resident_id"):
            raise PermissionDeniedError("You can only download your own receipts.")
    elif current_user.role_name not in OWNER_ROLES:
        raise PermissionDeniedError("Not allowed.")
    prop = repo.get_property(p["property_id"]) or {}
    number = f"RCPT-{receipt_id[:8].upper()}"
    pdf = build_receipt_pdf(
        receipt_number=number, amount=float(p["amount"]), payment_mode=p.get("method") or "OTHER",
        payment_number=receipt_id[:8].upper(),
        invoice_number=p.get("invoice_number") or f"INV-{(p.get('billing_month') or '').replace('-', '')}-{(p.get('resident_id') or '')[:6].upper()}",
        resident_name=p.get("resident_name") or "Resident", property_name=prop.get("name") or "PG",
        issued_at=f"{to_local(p.get('paid_at') or p.get('created_at')).replace('T', ' ')} {now_local().tzname()}",
        transaction_ref=p.get("bank_reference"), billing_month=p.get("billing_month"),
        property_address=", ".join(x for x in (prop.get("address_line1"), prop.get("city"), prop.get("state"), prop.get("pincode")) if x) or None,
    )
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="receipt_{number}.pdf"'})


# ---------------------------------------------------------------------------
# CSV exports (Reports screen)
# ---------------------------------------------------------------------------

def _csv(rows: list[list], filename: str) -> Response:
    import csv
    import io

    out = io.StringIO()
    csv.writer(out).writerows([csv_safe(cell) for cell in row] for row in rows)
    return Response(content=out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def export_payments(property_id: Optional[str] = Query(None), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    props = [_own_property(property_id, current_user)] if property_id \
        else only_my_homes(repo.list_properties(current_user.company_id), current_user, "id")
    rows = [["Payment Number", "Property", "Resident Name", "Room", "Amount (INR)", "Payment Mode", "Status",
             "Month", "Paid Date", "Receipt Number", "Reference"]]
    for prop in props:
        for p in repo.list_payments(prop["id"]):
            ok = p.get("status") == "SUCCESS"
            rows.append([p["id"][:8].upper(), prop.get("name", ""), p.get("resident_name") or "", p.get("room_number") or "",
                         f"{float(p['amount']):.2f}", p.get("method") or "", p.get("status") or "", p.get("billing_month") or "",
                         to_local(p.get("paid_at")).replace("T", " "), f"RCPT-{p['id'][:8].upper()}" if ok else "",
                         p.get("bank_reference") or ""])
    return _csv(rows, "payments_report.csv")


DEPOSIT_LABELS = {"DEPOSIT_OPENING": "Balance carried over", "DEPOSIT_RECEIVED": "Received", "DEPOSIT_INCREASED": "Increased",
                  "DEPOSIT_REDUCED": "Reduced", "DEPOSIT_DEDUCTED": "Deducted", "DEPOSIT_REFUNDED": "Refunded",
                  "DEPOSIT_FORFEITED": "Forfeited"}


def _dmy(value: Optional[str]) -> str:
    d = to_local(value)[:10]
    return f"{d[8:10]}-{d[5:7]}-{d[:4]}" if len(d) == 10 else d


def _inr(value) -> Decimal:
    """Rupees with 2 decimals. A Decimal, not text, so csv_safe never puts an apostrophe before a minus sign."""
    return Decimal(str(round(float(value or 0), 2))).quantize(Decimal("0.01"))


def _section(title: str, head: list, body: list[list], total_at: list[int]) -> list[list]:
    """A titled block with a Total row that adds up the columns at `total_at`."""
    total = [""] * len(head)
    total[0] = "Total"
    for i in total_at:
        total[i] = _inr(sum((r[i] for r in body), Decimal(0)))
    return [[title], head, *body, total, []]


def export_accounts(month: str = Query(..., pattern=MONTH_PATTERN), property_id: Optional[str] = Query(None),
                    current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    """For the accountant: one month's payments received, bills raised, deposit movements and expenses,
    for one PG or every PG the user manages. Payments and deposits count by the day they happened,
    bills by their billing month, expenses by their date."""
    from app.firestore_db import expenses

    props = [_own_property(property_id, current_user)] if property_id \
        else only_my_homes(repo.list_properties(current_user.company_id), current_user, "id")
    current = this_month()
    paid_rows, bill_rows, dep_rows = [], [], []
    for prop in props:
        pg = prop.get("name", "")
        people = {r["id"]: r for r in repo.residents_for_report(prop["id"])}
        ops.carry_unpaid_rent(prop["id"], [r for r in people.values() if r.get("status") in ops.LIVE_STATUSES])
        charges = ops.list_charges(property_id=prop["id"])
        kind_of = {c["id"]: c["invoice_type"] for c in charges}
        payments = repo.list_payments(prop["id"], status="SUCCESS")
        for p in sorted(payments, key=lambda p: p.get("paid_at") or p.get("created_at") or ""):
            if to_local(p.get("paid_at") or p.get("created_at"))[:7] == month:
                paid_rows.append([_dmy(p.get("paid_at") or p.get("created_at")), pg, p.get("resident_name") or "",
                                  p.get("room_number") or "", kind_of.get(p.get("charge_id"), "RENT"), p.get("billing_month") or "",
                                  p.get("method") or "", p.get("bank_reference") or "", _inr(p["amount"])])
        # Bills: stored bills of the month (a move-out balance only repeats bills already listed), plus rent
        # that has no stored bill: this month's as it stands, an earlier month's as what was paid for it.
        bills = [c for c in charges if c["billing_month"] == month and c["invoice_type"] != ops.MOVE_OUT_BALANCE]
        stored_rent = {c["resident_id"] for c in bills if c["invoice_type"] == "RENT"}
        rent_paid: dict[str, float] = {}
        for p in payments:
            if p.get("billing_month") == month and not p.get("charge_id"):
                rent_paid[p["resident_id"]] = rent_paid.get(p["resident_id"], 0) + float(p["amount"])
        for r in people.values():
            if r["id"] in stored_rent:
                continue
            if month == current and (inv := ops.rent_invoice(r, payments, month)):
                bills.append(inv)
            elif month < current and rent_paid.get(r["id"]):
                bills.append({"invoice_type": "RENT", "resident_name": r.get("full_name"), "room_number": r.get("room_number"),
                              "amount": rent_paid[r["id"]], "paid_amount": rent_paid[r["id"]], "status": "PAID"})
        for b in sorted(bills, key=lambda b: (str(b.get("room_number") or ""), b.get("resident_name") or "")):
            paid = _inr(b.get("paid_amount"))
            due = _inr(0) if b.get("status") == "PAID" else max(_inr(b["amount"]) - paid, _inr(0))
            bill_rows.append([b["invoice_type"], month, pg, b.get("resident_name") or "", b.get("room_number") or "",
                              _inr(b["amount"]), paid, due])
        for e in repo.list_deposit_entries_for_property(prop["id"]):
            if to_local(e.get("created_at"))[:7] != month:
                continue
            r = people.get(e.get("resident_id"), {})
            dep_rows.append([_dmy(e["created_at"]), pg, r.get("full_name") or "", r.get("room_number") or "",
                             DEPOSIT_LABELS.get(e.get("type"), e.get("type") or ""), e.get("note") or "",
                             _inr(e["amount"]) * repo.DEPOSIT_SIGN.get(e.get("type"), 1), e.get("created_at") or ""])
    dep_rows = [r[:-1] for r in sorted(dep_rows, key=lambda r: r[-1])]
    names = {p["id"]: p.get("name", "") for p in props}
    spent = expenses.list_for(list(names), date_from=f"{month}-01", date_to=f"{month}-31")
    exp_rows = [[_dmy(e.get("date")), names.get(e.get("property_id"), ""), e.get("category") or "", e.get("title") or "",
                 e.get("notes") or "", e.get("method") or "", _inr(e["amount"])] for e in reversed(spent)]
    scope = props[0].get("name", "") if property_id else "All PGs"
    rows = [[f"Accounts for {month[5:]}-{month[:4]}", scope], []]
    rows += _section("Payments received", ["Date", "PG", "Resident", "Room", "Bill type", "Billing month", "Method",
                                           "UTR / reference", "Amount (INR)"], paid_rows, [8])
    rows += _section("Bills raised", ["Bill type", "Billing month", "PG", "Resident", "Room", "Amount (INR)", "Paid (INR)",
                                      "Still due (INR)"], bill_rows, [5, 6, 7])
    rows += _section("Deposits (money out is negative)", ["Date", "PG", "Resident", "Room", "Entry", "Note", "Amount (INR)"],
                     dep_rows, [6])
    rows += _section("Expenses", ["Date", "PG", "Category", "Item", "Note", "Method", "Amount (INR)"], exp_rows, [6])
    return _csv(rows[:-1], f"accounts_{month}{'_' + (props[0].get('code') or 'pg') if property_id else '_all_pgs'}.csv")


def export_occupancy(property_id: str = Query(...), current_user: FSUser = Depends(require_fs_roles(*OWNER_ROLES))):
    prop = _own_property(property_id, current_user)
    by_bed = {r["bed_id"]: r for r in repo.residents_for_report(property_id, ops.LIVE_STATUSES)
              if r.get("bed_id")}
    rows = [["Property", "Room Number", "Bed Number", "Bed Status", "Resident Name", "Resident Phone", "Check-in Date"]]
    beds = sorted(repo.list_beds_by_property(property_id), key=lambda b: (str(b.get("room_number")), str(b.get("bed_number"))))
    for b in beds:
        r = by_bed.get(b["id"])
        rows.append([prop.get("name", ""), b.get("room_number") or "", b.get("bed_number") or "",
                     "OCCUPIED" if r else "AVAILABLE", (r or {}).get("full_name", ""), (r or {}).get("phone", ""),
                     ((r or {}).get("check_in_date") or "")[:10]])
    return _csv(rows, f"occupancy_{prop.get('code') or 'property'}.csv")
