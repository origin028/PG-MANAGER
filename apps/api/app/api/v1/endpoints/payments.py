import hashlib
import hmac
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session
import sqlalchemy as sa

from app.dependencies import (
    accessible_property_ids,
    get_current_active_resident,
    get_current_user,
    get_db,
    require_roles,
    verify_property_access,
)
from app.models.user import User
from app.models.invoice import Invoice
from app.models.property import Property
from app.models.receipt import Receipt
from app.models.resident import LIVING_STATUSES, Resident
from app.models.payment import Payment
from app.core.clock import day_start, today, tz
from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, PermissionDeniedError
from app.integrations.payment_gateway import RazorpayGateway, MockPaymentGateway, get_payment_gateway
from app.repositories.payment_repository import PaymentRepository
from app.schemas.common import APIResponse, PaginatedData
from app.schemas.payment import (
    PaymentSummary,
    PaymentRequestCreate,
    PaymentRequestRead,
    PaymentStatusRead,
    PaymentVerifyRequest,
    PaymentLinkCreate,
    PaymentLinkRead,
    PublicPaymentCheckoutDetails,
    UpiAdminReconcileRequest,
    UpiAdminSettleRequest,
    UpiClientVerifyRequest,
    UpiClientVerifyResponse,
    UpiPaymentInitiateRead,
    UpiPaymentInitiateRequest,
    UpiPaymentResponseRequest,
    UpiPaymentStatusRead,
    ManualPaymentCreate,
    ManualPaymentRead,
    DemoPaymentRequest,
    DemoPaymentResponse,
    RentCollectionCreate,
    RentCollectionRead,
    PaymentDetailRead,
    PaymentHistoryItemRead,
    PaymentAdminStatsRead,
    StatementReconcileRequest,
    StatementReconcileRead,
    UpiSubmitUtrRequest,
)
from app.services.payment_bank_webhook import process_bank_notification
from app.services.receipt_delivery_service import schedule_receipt_delivery
from app.services.payment_reservation_service import RESERVE_FOR, check_not_reserved, reuse_payment_request
from app.services.settlement_service import WebhookSettlementService
from app.services.payment_link_service import PaymentLinkService
from app.services.upi_payment_service import (
    BHIM_PACKAGE_NAME,
    GPAY_PACKAGE_NAME,
    NAVI_PACKAGE_NAME,
    PAYTM_PACKAGE_NAME,
    PHONEPE_PACKAGE_NAME,
    UpiPaymentService,
    compute_reconciliation_status,
    parse_upi_client_metadata,
)

logger = logging.getLogger(__name__)

router = APIRouter()


async def get_raw_body(request: Request) -> bytes:
    """Reads the exact request bytes, so webhook handlers can be plain ``def`` (run off the event loop)."""
    return await request.body()


@router.post("/links", response_model=APIResponse[PaymentLinkRead], status_code=status.HTTP_201_CREATED)
def create_payment_link(
    payload: PaymentLinkCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Generates an opaque, unguessable payment link for an invoice and optionally delivers via WhatsApp."""
    service = PaymentLinkService(db)
    payment_link, raw_token, public_url = service.create_payment_link(
        invoice_id=payload.invoice_id,
        amount=payload.amount,
        idempotency_key=payload.idempotency_key,
        current_user=current_user,
        send_whatsapp=payload.send_whatsapp,
    )
    payment = db.get(Payment, payment_link.payment_id)
    return APIResponse(
        success=True,
        message="Payment link generated successfully.",
        data=PaymentLinkRead(
            link_id=payment_link.id,
            payment_id=payment_link.payment_id,
            payment_number=payment.payment_number if payment else "",
            payment_url=public_url,
            expires_at=payment_link.expires_at,
            whatsapp_sent=payment_link.whatsapp_sent,
            whatsapp_message_id=payment_link.whatsapp_message_id,
        ),
    )


@router.get("/links/{token}/checkout", response_model=APIResponse[PublicPaymentCheckoutDetails], status_code=status.HTTP_200_OK)
def get_public_checkout_details(
    token: str,
    db: Session = Depends(get_db),
):
    """Public checkout query exposing only safe presentation data needed to initialize Razorpay modal.

    Does not expose sensitive resident data, database IDs, or secrets.
    """
    service = PaymentLinkService(db)
    details = service.get_payment_link_details(token)
    return APIResponse(
        success=True,
        message="Checkout details retrieved.",
        data=PublicPaymentCheckoutDetails(**details),
    )


@router.post("/links/{link_id}/whatsapp", response_model=APIResponse[Dict[str, Any]], status_code=status.HTTP_200_OK)
def send_payment_link_whatsapp(
    link_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Sends or retries sending a payment request via WhatsApp Cloud API for an existing active link."""
    from app.models.payment_link import PaymentLink
    link = db.get(PaymentLink, link_id)
    if not link:
        raise NotFoundError("Payment link not found.")

    invoice = db.get(Invoice, link.invoice_id)
    if not invoice:
        raise NotFoundError("Invoice not found.")

    # Authorization
    if current_user.role.name == "RESIDENT":
        resident = db.get(Resident, link.resident_id)
        if not resident or resident.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
    else:
        verify_property_access(invoice.property_id, current_user, db)

    now = datetime.now(timezone.utc)
    link_exp = link.expires_at
    if link_exp.tzinfo is None:
        link_exp = link_exp.replace(tzinfo=timezone.utc)
    if link.is_revoked or link_exp <= now:
        raise ConflictError("Payment link is expired or revoked.")

    base_url = settings.PAYMENT_LINK_BASE_URL.rstrip("/")
    # If the user triggers manual send, we regenerate an active token securely
    import secrets
    from app.services.payment_link_service import hash_token
    raw_token = secrets.token_urlsafe(32)
    link.token_hash = hash_token(raw_token)
    db.commit()

    link_url = f"{base_url}/{raw_token}"
    service = PaymentLinkService(db)
    service.dispatch_whatsapp_payment_request(link, link_url)

    return APIResponse(
        success=True,
        message="WhatsApp payment request dispatched.",
        data={"link_id": str(link.id), "whatsapp_message_id": link.whatsapp_message_id},
    )



@router.post("/webhook/razorpay", status_code=status.HTTP_200_OK)
def handle_razorpay_webhook(
    background_tasks: BackgroundTasks,
    raw_body: bytes = Depends(get_raw_body),
    x_razorpay_signature: Optional[str] = Header(None, alias="X-Razorpay-Signature"),
    db: Session = Depends(get_db),
):
    """Secure webhook endpoint for incoming Razorpay payment notifications."""
    try:
        gateway = get_payment_gateway()
    except ValueError as exc:  # no keys in production
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Razorpay webhook processing is not configured.",
        ) from exc
    secret = settings.RAZORPAY_WEBHOOK_SECRET or ("mock_webhook_secret" if isinstance(gateway, MockPaymentGateway) else "")
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Razorpay webhook processing is not configured.",
        )

    if not x_razorpay_signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing required X-Razorpay-Signature header.",
        )

    # Exact raw body bytes are needed for HMAC SHA256 signature verification
    if not gateway.verify_webhook_signature(
        raw_body, x_razorpay_signature, secret
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature.",
        )

    # Safely parse JSON payload
    try:
        import json
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload.",
        )

    def inside(value: Any, *path: str) -> Dict[str, Any]:
        """The object at ``path``, or an empty one when any part of it is missing or not an object."""
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value if isinstance(value, dict) else {}

    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")
    event_id = payload.get("event_id") or payload.get("id")
    event_type = payload.get("event")
    payment_entity = inside(payload, "payload", "payment", "entity")

    settlement_service = WebhookSettlementService(db)

    # Handle payment.captured (successful payment)
    if event_type == "payment.captured":
        order_id = payment_entity.get("order_id")
        provider_payment_id = payment_entity.get("id")
        amount = payment_entity.get("amount")  # in paise
        currency = payment_entity.get("currency") or "INR"
        method = payment_entity.get("method")

        if not order_id or not provider_payment_id or not isinstance(amount, int):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Incomplete payment entity in webhook payload.",
            )

        success, msg, receipt = settlement_service.settle_payment_captured(
            provider_order_id=order_id,
            provider_payment_id=provider_payment_id,
            amount_paise=amount,
            currency=currency,
            payment_method=method,
            event_id=event_id,
            raw_event=payload,
        )
        if not success:
            settlement_service.report_unapplied(order_id, provider_payment_id, amount, currency, msg)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=msg,
            )

        # Deliver after the response is sent; until it succeeds the receipt stays PENDING in the outbox.
        schedule_receipt_delivery(background_tasks, db, receipt)

        return {"status": "ok", "message": msg}

    elif event_type == "payment.failed":
        order_id = payment_entity.get("order_id")
        provider_payment_id = payment_entity.get("id")
        error_desc = payment_entity.get("error_description")

        if order_id:
            settlement_service.handle_payment_failed(
                provider_order_id=order_id,
                provider_payment_id=provider_payment_id,
                event_id=event_id,
                reason=error_desc,
            )
        return {"status": "ok", "message": "Failure event acknowledged."}

    # Acknowledge other legitimate events (e.g. order.paid, payment.authorized, refund.processed) safely
    return {"status": "ok", "message": f"Event '{event_type}' acknowledged."}



@router.post("/requests", response_model=APIResponse[PaymentRequestRead], status_code=status.HTTP_201_CREATED)
def create_payment_request(payload: PaymentRequestCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    invoice = db.scalar(sa.select(Invoice).where(Invoice.id == payload.invoice_id).with_for_update())
    if not invoice:
        raise NotFoundError("Invoice not found.")
    resident = db.get(Resident, invoice.resident_id)
    if not resident or resident.property_id != invoice.property_id:
        raise NotFoundError("Invoice resident relationship is invalid.")
    if current_user.role.name == "RESIDENT":
        if resident.user_id != current_user.id:
            raise PermissionDeniedError("Residents can only pay their own invoices.")
        if getattr(current_user, "approval_status", "APPROVED") != "APPROVED" or resident.status not in LIVING_STATUSES:
            raise PermissionDeniedError("Resident account is pending admin approval or inactive.")
    else:
        verify_property_access(invoice.property_id, current_user, db)
    if invoice.status in ("CANCELLED", "PAID"):
        raise ConflictError("Invoice is not eligible for payment.")

    prop = db.get(Property, invoice.property_id)
    prop_name = prop.name if prop else None
    res_user = resident.user if resident else None

    existing = db.scalar(sa.select(Payment).where(Payment.invoice_id == invoice.id, Payment.idempotency_key == payload.idempotency_key))
    if existing:
        reuse_payment_request(db, invoice, existing, payload.amount, datetime.now(timezone.utc))
        db.commit()
        return APIResponse(
            success=True,
            message="Payment request already exists.",
            data=PaymentRequestRead(
                payment_id=existing.id,
                payment_number=existing.payment_number,
                gateway_order_id=existing.gateway_order_id or "",
                amount=existing.amount,
                amount_paise=int(Decimal(str(existing.amount)) * 100),
                key_id=settings.RAZORPAY_KEY_ID,
                property_name=prop_name,
                description=f"Rent Payment for {invoice.billing_month}",
                resident_name=res_user.full_name if res_user else None,
                resident_phone=res_user.phone if res_user else None,
                resident_email=res_user.email if res_user else None,
            ),
        )

    now = datetime.now(timezone.utc)
    check_not_reserved(db, invoice, payload.amount, now)
    try:
        gateway = RazorpayGateway(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
    except ValueError as exc:
        if getattr(settings, "PAYMENT_GATEWAY_PROVIDER", "AUTO").upper() == "MOCK":
            gateway = MockPaymentGateway()
        else:
            raise HTTPException(status_code=503, detail="Online payment gateway is not configured.") from exc
    payment = Payment(property_id=invoice.property_id, invoice_id=invoice.id, resident_id=resident.id,
                      payment_number=f"PAY-{uuid.uuid4().hex[:20].upper()}", amount=payload.amount, payment_mode="UPI", status="PENDING", idempotency_key=payload.idempotency_key, reservation_expires_at=now + RESERVE_FOR)
    try:
        order = gateway.create_order(int(payload.amount * 100), "INR", payment.payment_number, {"invoice_id": str(invoice.id), "payment_number": payment.payment_number})
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Unable to create payment order.") from exc
    payment.gateway_order_id = order["order_id"]
    db.add(payment); db.commit(); db.refresh(payment)
    gateway_key_id = getattr(gateway, "key_id", settings.RAZORPAY_KEY_ID or "mock_key_pg_demo")
    return APIResponse(
        success=True,
        message="Payment request created.",
        data=PaymentRequestRead(
            payment_id=payment.id,
            payment_number=payment.payment_number,
            gateway_order_id=payment.gateway_order_id or "",
            amount=payment.amount,
            amount_paise=int(payload.amount * 100),
            key_id=gateway_key_id,
            property_name=prop_name,
            description=f"Rent Payment for {invoice.billing_month}",
            resident_name=res_user.full_name if res_user else None,
            resident_phone=res_user.phone if res_user else None,
            resident_email=res_user.email if res_user else None,
        ),
    )


@router.get("/{payment_id}/status", response_model=APIResponse[PaymentStatusRead], status_code=status.HTTP_200_OK)
def get_payment_status(
    payment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Authoritative payment status inquiry endpoint with resident ownership scoping."""
    payment = db.get(Payment, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")

    if current_user.role.name == "RESIDENT":
        resident = db.get(Resident, payment.resident_id)
        if not resident or resident.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
        if getattr(current_user, "approval_status", "APPROVED") != "APPROVED" or resident.status not in LIVING_STATUSES:
            raise PermissionDeniedError("Resident account is pending admin approval or inactive.")
    else:
        verify_property_access(payment.property_id, current_user, db)

    receipt = db.scalar(
        sa.select(Receipt).where(Receipt.payment_id == payment.id)
    )
    meta = parse_upi_client_metadata(payment.gateway_signature)

    return APIResponse(
        success=True,
        message="Payment status retrieved.",
        data=PaymentStatusRead(
            payment_id=payment.id,
            payment_number=payment.payment_number,
            invoice_id=payment.invoice_id,
            amount=float(payment.amount),
            status=payment.status,
            reconciliation_status=compute_reconciliation_status(payment.status),
            payment_mode=payment.payment_mode,
            gateway_order_id=payment.gateway_order_id,
            gateway_payment_id=payment.gateway_payment_id,
            transaction_ref=payment.gateway_order_id,
            bank_reference=payment.gateway_payment_id,
            client_upi_txn_id=meta.get("client_upi_txn_id"),
            paid_at=payment.paid_at,
            is_settled=(payment.status in ("SUCCESS", "PAID")),
            receipt_id=receipt.id if receipt else None,
            receipt_number=receipt.receipt_number if receipt else None,
        ),
    )


@router.post("/verify", response_model=APIResponse[PaymentStatusRead], status_code=status.HTTP_200_OK)
def verify_payment_checkout(
    payload: PaymentVerifyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Verifies Razorpay standard checkout client signature and safely reconciles status.
    Never trusts client success alone: requires valid HMAC SHA-256 signature and authoritative settlement.
    """
    payment = db.get(Payment, payload.payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")

    if current_user.role.name == "RESIDENT":
        resident = db.get(Resident, payment.resident_id)
        if not resident or resident.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
        if getattr(current_user, "approval_status", "APPROVED") != "APPROVED" or resident.status not in LIVING_STATUSES:
            raise PermissionDeniedError("Resident account is pending admin approval or inactive.")
    else:
        verify_property_access(payment.property_id, current_user, db)

    if payment.gateway_order_id != payload.razorpay_order_id:
        raise BadRequestError("Gateway order ID does not match the payment request.")

    # 1. If already marked SUCCESS (e.g. settled by concurrent webhook delivery):
    if payment.status == "SUCCESS":
        receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == payment.id))
        return APIResponse(
            success=True,
            message="Payment already verified and settled.",
            data=PaymentStatusRead(
                payment_id=payment.id,
                payment_number=payment.payment_number,
                invoice_id=payment.invoice_id,
                amount=float(payment.amount),
                status=payment.status,
                payment_mode=payment.payment_mode,
                gateway_order_id=payment.gateway_order_id,
                gateway_payment_id=payment.gateway_payment_id,
                paid_at=payment.paid_at,
                is_settled=True,
                receipt_id=receipt.id if receipt else None,
                receipt_number=receipt.receipt_number if receipt else None,
            ),
        )

    # 2. Cryptographic signature verification (order_id|payment_id) with server secret
    try:
        gateway = RazorpayGateway(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
    except ValueError as exc:
        if getattr(settings, "PAYMENT_GATEWAY_PROVIDER", "AUTO").upper() == "MOCK":
            gateway = MockPaymentGateway()
        else:
            raise HTTPException(status_code=503, detail="Payment gateway credentials not configured.") from exc

    if not gateway.verify_payment_signature(
        payload.razorpay_order_id,
        payload.razorpay_payment_id,
        payload.razorpay_signature,
    ):
        raise BadRequestError("Invalid payment signature.")

    # 3. Independent server-side capture verification with Razorpay API (or mock/test environment reconciliation)
    is_captured = False
    amount_paise = int(Decimal(str(payment.amount)) * 100)
    if isinstance(gateway, MockPaymentGateway):
        is_captured = True
    else:
        try:
            import razorpay
            rzp_client: Any = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
            rzp_payment = rzp_client.payment.fetch(payload.razorpay_payment_id)
            if (
                rzp_payment.get("order_id") == payload.razorpay_order_id
                and rzp_payment.get("status") == "captured"
                and rzp_payment.get("amount") == amount_paise
            ):
                is_captured = True
        except Exception:
            # The signature proves who paid, not that the money was captured. Leave the payment pending:
            # the webhook, or the app calling this again, settles it once Razorpay confirms.
            logger.warning("Razorpay capture check failed for payment %s; left pending", payment.id, exc_info=True)

    if is_captured:
        settlement_service = WebhookSettlementService(db)
        success, msg, receipt = settlement_service.settle_payment_captured(
            provider_order_id=payload.razorpay_order_id,
            provider_payment_id=payload.razorpay_payment_id,
            amount_paise=amount_paise,
            currency="INR",
            payment_method="UPI",
            event_id=f"verify_{payload.razorpay_payment_id}",
        )
        if not success:
            raise BadRequestError(msg)

        db.refresh(payment)
        return APIResponse(
            success=True,
            message="Payment verified and invoice settled successfully.",
            data=PaymentStatusRead(
                payment_id=payment.id,
                payment_number=payment.payment_number,
                invoice_id=payment.invoice_id,
                amount=float(payment.amount),
                status=payment.status,
                payment_mode=payment.payment_mode,
                gateway_order_id=payment.gateway_order_id,
                gateway_payment_id=payment.gateway_payment_id,
                paid_at=payment.paid_at,
                is_settled=True,
                receipt_id=receipt.id if receipt else None,
                receipt_number=receipt.receipt_number if receipt else None,
            ),
        )

    # If capture is pending on provider, return pending status (await webhook)
    return APIResponse(
        success=True,
        message="Payment signature valid; awaiting capture confirmation.",
        data=PaymentStatusRead(
            payment_id=payment.id,
            payment_number=payment.payment_number,
            invoice_id=payment.invoice_id,
            amount=float(payment.amount),
            status=payment.status,
            payment_mode=payment.payment_mode,
            gateway_order_id=payment.gateway_order_id,
            gateway_payment_id=payload.razorpay_payment_id,
            paid_at=payment.paid_at,
            is_settled=False,
            receipt_id=None,
            receipt_number=None,
        ),
    )



def _enrich_payment_summaries(db: Session, payments: List[Payment]) -> List[PaymentSummary]:
    if not payments:
        return []
    payment_ids = [p.id for p in payments]
    receipts = db.scalars(sa.select(Receipt).where(Receipt.payment_id.in_(payment_ids))).all()
    receipt_by_payment = {r.payment_id: r for r in receipts}
    verifier_ids = [p.verified_by for p in payments if getattr(p, "verified_by", None)]
    verifiers = (
        {u.id: u.full_name for u in db.scalars(sa.select(User).where(User.id.in_(verifier_ids))).all()}
        if verifier_ids
        else {}
    )
    out: List[PaymentSummary] = []
    for p in payments:
        meta = parse_upi_client_metadata(p.gateway_signature)
        rec = receipt_by_payment.get(p.id)
        room_no = None
        if p.resident and getattr(p.resident, "room", None):
            room_no = p.resident.room.room_number
        out.append(
            PaymentSummary.model_validate(p).model_copy(
                update={
                    "resident_name": p.resident.user.full_name if p.resident and p.resident.user else None,
                    "invoice_number": p.invoice.invoice_number if p.invoice else None,
                    "room_number": room_no,
                    "transaction_ref": p.gateway_order_id,
                    "bank_reference": p.gateway_payment_id,
                    "client_upi_txn_id": meta.get("client_upi_txn_id"),
                    "app_package": meta.get("app_package"),
                    "response_code": meta.get("response_code"),
                    "reconciliation_status": compute_reconciliation_status(p.status),
                    "is_settled": (p.status in ("PAID", "SUCCESS")),
                    "receipt_id": rec.id if rec else None,
                    "receipt_number": rec.receipt_number if rec else None,
                    "utr_number": getattr(p, "utr_number", None),
                    "verification_status": getattr(p, "verification_status", None),
                    "has_screenshot": bool(getattr(p, "transaction_screenshot", None)),
                    "verified_by_name": verifiers.get(p.verified_by) if getattr(p, "verified_by", None) else None,
                    "verified_at": getattr(p, "verified_at", None),
                    "rejection_reason": getattr(p, "rejection_reason", None),
                }
            )
        )
    return out


@router.get("/my", response_model=APIResponse[List[PaymentSummary]], status_code=status.HTTP_200_OK)
def get_my_payments(
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """Retrieves all payment records for the authenticated, fully-approved resident."""
    payments = list(
        db.scalars(
            sa.select(Payment)
            .where(Payment.resident_id == active_resident.id)
            .order_by(Payment.created_at.desc())
        ).all()
    )
    summaries = _enrich_payment_summaries(db, payments)
    return APIResponse(
        success=True,
        message=f"Retrieved {len(summaries)} payment records.",
        data=summaries,
    )


def _build_upi_status_read(
    db: Session, payment: Payment, receipt: Optional[Receipt] = None
) -> UpiPaymentStatusRead:
    if receipt is None:
        receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == payment.id))
    invoice = db.get(Invoice, payment.invoice_id)
    meta = parse_upi_client_metadata(payment.gateway_signature)
    return UpiPaymentStatusRead(
        payment_id=payment.id,
        payment_number=payment.payment_number,
        invoice_id=payment.invoice_id,
        invoice_number=invoice.invoice_number if invoice else None,
        amount=float(payment.amount),
        status=payment.status,
        reconciliation_status=compute_reconciliation_status(payment.status),
        payment_mode=payment.payment_mode,
        transaction_ref=payment.gateway_order_id,
        bank_reference=payment.gateway_payment_id,
        client_upi_txn_id=meta.get("client_upi_txn_id"),
        app_package=meta.get("app_package"),
        response_code=meta.get("response_code"),
        is_settled=(payment.status in ("SUCCESS", "PAID")),
        paid_at=payment.paid_at,
        receipt_id=receipt.id if receipt else None,
        receipt_number=receipt.receipt_number if receipt else None,
        utr_number=getattr(payment, "utr_number", None),
        verification_status=getattr(payment, "verification_status", None),
        has_screenshot=bool(getattr(payment, "transaction_screenshot", None)),
        verified_at=getattr(payment, "verified_at", None),
        rejection_reason=getattr(payment, "rejection_reason", None),
    )


@router.get("/history", response_model=APIResponse[List[PaymentHistoryItemRead]], status_code=status.HTTP_200_OK)
def get_payment_history(
    property_id: Optional[uuid.UUID] = Query(None, description="Optional property filter for admins"),
    status_filter: Optional[str] = Query(None, alias="status", description="Optional status filter"),
    payment_mode: Optional[str] = Query(None, description="Optional payment mode filter (e.g. UPI)"),
    invoice_id: Optional[uuid.UUID] = Query(None, description="Optional invoice filter"),
    search: Optional[str] = Query(None, description="Search by resident, invoice, txn_ref, or UTR"),
    limit: int = Query(100, ge=1, le=250),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieves detailed payment & UPI reconciliation history scoped by caller role:
    - RESIDENT: strictly own payment records.
    - SUPER_ADMIN / PROPERTY_MANAGER: property-authorized records across tenants.
    """
    stmt = (
        sa.select(Payment, Invoice, Resident, User, Receipt)
        .join(Invoice, Payment.invoice_id == Invoice.id)
        .join(Resident, Payment.resident_id == Resident.id)
        .join(User, Resident.user_id == User.id)
        .outerjoin(Receipt, Receipt.payment_id == Payment.id)
    )

    if current_user.role.name == "RESIDENT":
        resident = db.scalar(sa.select(Resident).where(Resident.user_id == current_user.id))
        if not resident:
            raise PermissionDeniedError("Resident profile not found for this account.")
        if getattr(current_user, "approval_status", "APPROVED") != "APPROVED" or resident.status not in LIVING_STATUSES:
            raise PermissionDeniedError("Resident account is pending admin approval or inactive.")
        stmt = stmt.where(Payment.resident_id == resident.id)
    else:
        if property_id:
            verify_property_access(property_id, current_user, db)
            stmt = stmt.where(Payment.property_id == property_id)
        else:
            # Assignments alone are not trusted: this also keeps to the caller's own company.
            stmt = stmt.where(Payment.property_id.in_(accessible_property_ids(current_user, db)))

    if status_filter and status_filter.strip().upper() != "ALL":
        stmt = stmt.where(Payment.status == status_filter.strip().upper())
    if payment_mode and payment_mode.strip().upper() != "ALL":
        stmt = stmt.where(Payment.payment_mode == payment_mode.strip().upper())
    if invoice_id:
        stmt = stmt.where(Payment.invoice_id == invoice_id)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            sa.or_(
                Invoice.invoice_number.ilike(pattern),
                User.full_name.ilike(pattern),
                Payment.payment_number.ilike(pattern),
                Payment.gateway_order_id.ilike(pattern),
                Payment.gateway_payment_id.ilike(pattern),
            )
        )

    rows = db.execute(stmt.order_by(Payment.created_at.desc()).limit(limit)).all()
    items: List[PaymentHistoryItemRead] = []
    for pay, inv, _res, res_user, rec in rows:
        meta = parse_upi_client_metadata(pay.gateway_signature)
        items.append(
            PaymentHistoryItemRead(
                id=pay.id,
                payment_id=pay.id,
                payment_number=pay.payment_number,
                property_id=pay.property_id,
                invoice_id=pay.invoice_id,
                invoice_number=inv.invoice_number,
                billing_month=inv.billing_month,
                due_date=inv.due_date.isoformat() if inv.due_date else None,
                resident_id=pay.resident_id,
                resident_name=res_user.full_name if res_user else None,
                resident_phone=res_user.phone if res_user else None,
                amount=float(pay.amount),
                payment_mode=pay.payment_mode,
                status=pay.status,
                reconciliation_status=compute_reconciliation_status(pay.status),
                transaction_ref=pay.gateway_order_id,
                bank_reference=pay.gateway_payment_id,
                client_upi_txn_id=meta.get("client_upi_txn_id"),
                app_package=meta.get("app_package"),
                response_code=meta.get("response_code"),
                receipt_id=rec.id if rec else None,
                receipt_number=rec.receipt_number if rec else None,
                paid_at=pay.paid_at,
                created_at=pay.created_at,
            )
        )

    return APIResponse(
        success=True,
        message=f"Retrieved {len(items)} payment history records.",
        data=items,
    )


@router.get("", response_model=APIResponse[PaginatedData[PaymentSummary]], status_code=status.HTTP_200_OK)
def list_payments(
    property_id: uuid.UUID = Query(..., description="Property ID filter"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF")),
    db: Session = Depends(get_db),
):
    """Lists payments recorded for a property."""
    verify_property_access(property_id, current_user, db)
    repo = PaymentRepository(db)
    payments, total = repo.list_by_property(property_id=property_id, page=page, page_size=page_size)
    summaries = _enrich_payment_summaries(db, payments)
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1

    return APIResponse(
        success=True,
        message=f"Retrieved {len(summaries)} payments.",
        data=PaginatedData(
            items=summaries,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        ),
    )


# --- DIRECT UPI RENT PAYMENT FLOW (GOOGLE PAY, PHONEPE & NAVI) ---

@router.get("/upi/config", response_model=APIResponse[Dict[str, Any]], status_code=status.HTTP_200_OK)
def get_upi_payee_config(
    current_user: User = Depends(get_current_user),
):
    """
    Returns the centralized PG Management business UPI configuration for resident payments.
    Never invents a merchant code or VPA fallback if unconfigured.
    """
    merchant_vpa = (getattr(settings, "UPI_MERCHANT_VPA", None) or "").strip()
    fallback_vpa = (getattr(settings, "UPI_PAYEE_VPA", None) or "").strip()
    payee_vpa = merchant_vpa or fallback_vpa
    if not payee_vpa:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PG business UPI ID (UPI_PAYEE_VPA) is not configured. Please contact the PG management.",
        )
    payee_name = (
        (getattr(settings, "UPI_MERCHANT_NAME", None) or "").strip()
        or (getattr(settings, "UPI_PAYEE_NAME", None) or "").strip()
        or "SMART GROUP PG S"
    )
    raw_mc = (getattr(settings, "UPI_MERCHANT_CODE", None) or "").strip()
    merchant_code = raw_mc if raw_mc else None
    bank_name = (getattr(settings, "UPI_BANK_NAME", None) or "").strip() or None
    return APIResponse(
        success=True,
        message="UPI payee configuration fetched successfully.",
        data={
            "payee_vpa": payee_vpa,
            "payee_name": payee_name,
            "merchant_code": merchant_code,
            "bank_name": bank_name,
            "currency": "INR",
            "supported_apps": [
                {"id": "google_pay", "name": "Google Pay", "package_name": GPAY_PACKAGE_NAME},
                {"id": "phonepe", "name": "PhonePe", "package_name": PHONEPE_PACKAGE_NAME},
                {"id": "navi", "name": "Navi", "package_name": NAVI_PACKAGE_NAME},
                {"id": "paytm", "name": "Paytm", "package_name": PAYTM_PACKAGE_NAME},
                {"id": "bhim", "name": "BHIM", "package_name": BHIM_PACKAGE_NAME},
            ],
        },
    )


@router.post("/upi/initiate", response_model=APIResponse[UpiPaymentInitiateRead], status_code=status.HTTP_201_CREATED)
def initiate_upi_rent_payment(
    payload: UpiPaymentInitiateRequest,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """
    Initiates a direct UPI rent payment attempt for an invoice.
    Computes exact payable amount from DB (does not trust client amount or resident ID).
    Generates standard NPCI UPI URI with Google Pay and PhonePe direct intent packages.
    """
    service = UpiPaymentService(db)
    payment, intent_data = service.initiate_payment(
        resident=active_resident,
        invoice_id=payload.invoice_id,
        idempotency_key=payload.idempotency_key,
        app_name=payload.app_name,
        package_name=payload.package_name,
    )
    return APIResponse(
        success=True,
        message="UPI payment attempt initiated successfully.",
        data=UpiPaymentInitiateRead(**intent_data),
    )


@router.post("/upi/response", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def record_upi_intent_response(
    payload: UpiPaymentResponseRequest,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """
    Records the callback result returned by the resident's UPI app via Android Intent.
    Security rule: Never marks payment PAID from client callback parameters alone.
    Client-reported SUCCESS/SUBMITTED/PENDING transitions payment to PENDING_VERIFICATION.
    """
    service = UpiPaymentService(db)
    payment = service.record_upi_response(
        payment_id=payload.payment_id,
        resident=active_resident,
        status_str=payload.status,
        txn_ref=payload.txn_ref,
        upi_txn_id=payload.upi_txn_id,
        approval_ref_no=payload.approval_ref_no,
        response_code=payload.response_code,
        raw_response=payload.raw_response,
        app_package=payload.app_package,
    )
    return APIResponse(
        success=True,
        message=(
            "UPI response recorded. Payment is awaiting bank/admin verification."
            if payment.status == "PENDING_VERIFICATION"
            else f"UPI response recorded with status '{payment.status}'."
        ),
        data=_build_upi_status_read(db, payment),
    )


@router.post("/upi/{payment_id}/return", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def return_from_upi_app(
    payment_id: uuid.UUID,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """
    Endpoint called when the resident returns to the app from Google Pay or PhonePe.
    Transitions status to PENDING_VERIFICATION.
    Strict rule: Returning from a UPI app does NOT automatically mark payment as PAID.
    """
    service = UpiPaymentService(db)
    payment = service.record_app_return(payment_id=payment_id, resident=active_resident)
    return APIResponse(
        success=True,
        message="Returned from UPI app. Payment is pending authoritative verification.",
        data=_build_upi_status_read(db, payment),
    )


@router.post("/upi/{payment_id}/cancel", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def cancel_upi_payment(
    payment_id: uuid.UUID,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """Cancels a pending UPI payment attempt."""
    service = UpiPaymentService(db)
    payment = service.cancel_payment(payment_id=payment_id, resident=active_resident)
    return APIResponse(
        success=True,
        message="Payment attempt cancelled.",
        data=_build_upi_status_read(db, payment),
    )


@router.get("/upi/{payment_id}/status", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def get_upi_payment_status(
    payment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieves authoritative UPI payment status with resident ownership scoping."""
    service = UpiPaymentService(db)
    is_admin = current_user.role.name in ("SUPER_ADMIN", "PROPERTY_MANAGER")
    payment, receipt = service.get_payment_status(
        payment_id=payment_id,
        resident_or_user_id=current_user.id,
        is_admin=is_admin,
    )
    if is_admin:
        verify_property_access(payment.property_id, current_user, db)

    return APIResponse(
        success=True,
        message="Payment status retrieved.",
        data=_build_upi_status_read(db, payment, receipt),
    )


@router.post("/upi/{payment_id}/verify", response_model=APIResponse[UpiClientVerifyResponse], status_code=status.HTTP_200_OK)
def verify_upi_payment_attempt(
    payment_id: uuid.UUID,
    payload: Optional[UpiClientVerifyRequest] = None,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """
    Client-initiated verification query.
    Fails closed: Never trusts client-reported success, screenshots, or UTRs.
    Keeps payment in PENDING_VERIFICATION until confirmed by authoritative bank integration.
    """
    service = UpiPaymentService(db)
    result = service.verify_client_attempt(
        payment_id=payment_id,
        resident=active_resident,
        client_data=payload.model_dump() if payload else None,
    )
    return APIResponse(
        success=True,
        message=result["message"],
        data=UpiClientVerifyResponse(**result),
    )


@router.post("/upi/{payment_id}/submit-utr", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def submit_upi_utr(
    payment_id: uuid.UUID,
    payload: UpiSubmitUtrRequest,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """
    Allows a resident to submit their UTR / UPI transaction reference number for manual verification.
    Never marks the payment as PAID; sets verification_status=SUBMITTED and status=PENDING_VERIFICATION.
    """
    service = UpiPaymentService(db)
    payment = service.submit_utr(
        payment_id=payment_id,
        resident=active_resident,
        utr_number=payload.utr_number,
        payment_method=payload.payment_method,
        notes=payload.notes,
    )
    return APIResponse(
        success=True,
        message="UTR submitted for owner verification.",
        data=_build_upi_status_read(db, payment),
    )


@router.post("/upi/{payment_id}/upload-proof", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def upload_upi_payment_proof(
    payment_id: uuid.UUID,
    proof: UploadFile = File(..., description="Payment screenshot (JPG, PNG, or PDF, max 5MB)"),
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """
    Uploads and encrypts a payment screenshot for manual admin verification.
    Validates file size, extension, and magic bytes, and counts against the resident's upload limits.
    """
    from app.services import upload_service

    service = UpiPaymentService(db)
    service.check_proof_allowed(payment_id, active_resident)  # before anything is stored
    storage_key = upload_service.store(
        db, {"payment_proof": proof}, upload_service.PAYMENT_PROOF, active_resident.user_id
    )["payment_proof"]
    try:
        payment, replaced = service.attach_proof(
            payment_id=payment_id,
            resident=active_resident,
            storage_key=storage_key,
        )
    except Exception:
        db.rollback()
        upload_service.discard(db, [storage_key])
        raise
    upload_service.discard(db, [replaced])
    return APIResponse(
        success=True,
        message="Payment proof uploaded for verification.",
        data=_build_upi_status_read(db, payment),
    )


@router.get("/{payment_id}/proof", status_code=status.HTTP_200_OK)
def get_payment_proof(
    payment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieves the decrypted payment screenshot/proof.
    Strictly scoped to the owning resident or an authorized admin/manager of the property.
    """
    from app.services.file_service import FileService

    payment = db.get(Payment, payment_id)
    if not payment or not getattr(payment, "transaction_screenshot", None):
        raise NotFoundError("Payment proof not found.")

    if current_user.role.name == "RESIDENT":
        resident = db.get(Resident, payment.resident_id)
        if not resident or resident.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
    else:
        verify_property_access(payment.property_id, current_user, db)

    raw, mime = FileService.load(payment.transaction_screenshot)
    return Response(
        content=raw,
        media_type=mime,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.get("/admin/stats", response_model=APIResponse[PaymentAdminStatsRead], status_code=status.HTTP_200_OK)
def get_admin_payment_stats(
    property_id: uuid.UUID = Query(..., description="Property ID"),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF")),
    db: Session = Depends(get_db),
):
    """Returns payment verification and collection statistics for the admin dashboard."""
    verify_property_access(property_id, current_user, db)

    payments = list(
        db.scalars(
            sa.select(Payment).where(Payment.property_id == property_id)
        ).all()
    )
    month_start = day_start(today().replace(day=1))

    total_payments = len(payments)
    successful_payments = sum(1 for p in payments if (p.status or "").upper() in ("PAID", "SUCCESS"))
    pending_verification = sum(
        1 for p in payments if (p.status or "").upper() in ("PENDING", "PENDING_VERIFICATION")
    )
    rejected_payments = sum(
        1
        for p in payments
        if (p.status or "").upper() in ("FAILED", "REJECTED")
        or (getattr(p, "verification_status", "") or "").upper() == "REJECTED"
    )
    total_collected_rent = float(
        sum(Decimal(str(p.amount)) for p in payments if (p.status or "").upper() in ("PAID", "SUCCESS"))
    )
    monthly_collection = 0.0
    for p in payments:
        if (p.status or "").upper() in ("PAID", "SUCCESS"):
            ts = p.paid_at or p.created_at
            if ts:
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts >= month_start:
                    monthly_collection += float(p.amount)

    return APIResponse(
        success=True,
        message="Payment statistics fetched successfully.",
        data=PaymentAdminStatsRead(
            total_payments=total_payments,
            successful_payments=successful_payments,
            pending_verification=pending_verification,
            rejected_payments=rejected_payments,
            total_collected_rent=round(total_collected_rent, 2),
            monthly_collection=round(monthly_collection, 2),
        ),
    )


@router.post(
    "/upi/reconcile/statement",
    response_model=APIResponse[StatementReconcileRead],
    status_code=status.HTTP_200_OK,
)
def reconcile_upi_bank_statement(
    payload: StatementReconcileRequest,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Reconciles an operator-exported bank statement CSV against pending UPI payments
    (ported from YouPI-PG's StatementReconciliation engine).
    Matches exact INR amount and 12-digit UTR/RRN, atomically settles invoices,
    issues receipts, and flags amount mismatches or ambiguous references as conflicts.
    """
    from app.services.statement_reconciliation_service import StatementReconciliationService

    verify_property_access(payload.property_id, current_user, db)
    service = StatementReconciliationService(db)
    summary = service.reconcile_csv(
        property_id=payload.property_id,
        csv_text=payload.csv_text,
        admin_user=current_user,
    )
    return APIResponse(
        success=True,
        message=f"Statement processed: {summary['reconciled']} reconciled, {summary['conflicts']} conflicts.",
        data=StatementReconcileRead(**summary),
    )


@router.post("/upi/{payment_id}/admin-settle", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def admin_settle_upi_payment(
    payment_id: uuid.UUID,
    payload: UpiAdminSettleRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Authoritative settlement endpoint for administrators/property managers
    reconciling confirmed bank statement credits. Atomically updates invoice and issues receipt.
    """
    payment = db.get(Payment, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")

    verify_property_access(payment.property_id, current_user, db)
    if (payment.payment_mode or "").upper() == "CASH":
        raise BadRequestError("Cash payments must be confirmed through the cash confirmation workflow.")

    service = UpiPaymentService(db)
    payment, receipt, newly_settled = service.settle_trusted_payment(
        payment_id=payment.id,
        bank_reference=payload.bank_reference,
        admin_user=current_user,
        notes=payload.notes,
    )

    schedule_receipt_delivery(background_tasks, db, receipt)

    msg = "Payment verified and invoice settled." if newly_settled else "Payment already settled (idempotent)."
    return APIResponse(
        success=True,
        message=msg,
        data=_build_upi_status_read(db, payment, receipt),
    )


@router.post("/upi/{payment_id}/reconcile", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def admin_reconcile_upi_payment(
    payment_id: uuid.UUID,
    payload: UpiAdminReconcileRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """
    Admin UPI reconciliation endpoint:
    - APPROVE: verifies bank credit UTR/RRN, settles invoice atomically, and issues receipt.
    - REJECT: marks unverified/pending payment as FAILED with audit trail if no bank credit exists.
    """
    payment = db.get(Payment, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")

    verify_property_access(payment.property_id, current_user, db)
    if (payment.payment_mode or "").upper() == "CASH":
        raise BadRequestError("Cash payments must be confirmed or rejected through the cash confirmation workflow.")
    service = UpiPaymentService(db)

    if payload.action == "REJECT":
        updated = service.reject_pending_payment(
            payment_id=payment.id,
            admin_user=current_user,
            notes=payload.notes,
        )
        return APIResponse(
            success=True,
            message="Pending UPI payment marked as failed after reconciliation review.",
            data=_build_upi_status_read(db, updated),
        )

    clean_ref = (payload.bank_reference or "").strip()
    if not clean_ref:
        raise BadRequestError("Verified bank_reference (UTR / RRN) is required to approve payment.")

    payment, receipt, newly_settled = service.settle_trusted_payment(
        payment_id=payment.id,
        bank_reference=clean_ref,
        admin_user=current_user,
        notes=payload.notes,
    )
    schedule_receipt_delivery(background_tasks, db, receipt)

    msg = "Payment verified and invoice settled." if newly_settled else "Payment already settled (idempotent)."
    return APIResponse(
        success=True,
        message=msg,
        data=_build_upi_status_read(db, payment, receipt),
    )


@router.post("/upi/webhook/bank", status_code=status.HTTP_200_OK)
def bank_direct_upi_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    raw_body: bytes = Depends(get_raw_body),
    db: Session = Depends(get_db),
):
    """
    Direct bank webhook for automated UPI collection notifications.
    Validates X-Bank-Signature with constant-time HMAC verification against UPI_BANK_WEBHOOK_SECRET,
    enforces replay/duplicate prevention via ProcessedWebhookEvent, and atomically settles the payment.

    Required to settle: ``transaction_ref``, ``bank_reference`` (or utr/rrn), ``status`` stating success and
    ``amount`` in rupees equal to the requested amount. Anything else is recorded for manual review.
    """
    if not settings.UPI_BANK_WEBHOOK_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Bank webhook secret is not configured.",
        )

    sig = request.headers.get("X-Bank-Signature")
    if not sig:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Bank-Signature header.",
        )

    # Calculate HMAC-SHA256 digest of raw request payload
    expected_hmac = hmac.new(
        settings.UPI_BANK_WEBHOOK_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    # Accept HMAC-SHA256 hex digest using constant-time comparison
    clean_sig = sig.removeprefix("sha256=").strip()
    is_valid = hmac.compare_digest(clean_sig.encode("utf-8"), expected_hmac.encode("utf-8"))
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bank webhook signature.",
        )

    try:
        import json
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")

    result = process_bank_notification(db, payload, raw_body)
    schedule_receipt_delivery(background_tasks, db, result.receipt)

    body = {"status": "recorded_for_review" if result.for_review else "ok", "message": result.message}
    if result.payment:
        body["payment_number"] = result.payment.payment_number
    return body


# --- CASH PAYMENT WORKFLOW (MANUAL ADMIN CONFIRMATION ONLY) ---

from pydantic import BaseModel as _BaseModel, Field as _Field  # noqa: E402


class _CashInitiateBody(_BaseModel):
    invoice_id: uuid.UUID
    notes: Optional[str] = _Field(default=None, max_length=500)
    idempotency_key: Optional[str] = _Field(default=None, max_length=128)


class _CashActionBody(_BaseModel):
    notes: Optional[str] = _Field(default=None, max_length=500)


class _CashAdminRequestBody(_BaseModel):
    property_id: uuid.UUID
    resident_id: uuid.UUID
    amount: Decimal = _Field(gt=0, max_digits=10, decimal_places=2)
    due_date: str = _Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
    invoice_type: str = _Field(default="RENT", max_length=50)
    payment_mode: str = _Field(default="CASH", max_length=20)
    notes: Optional[str] = _Field(default=None, max_length=500)
    idempotency_key: Optional[str] = _Field(default=None, max_length=128)


@router.post("/cash/request", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_201_CREATED)
def admin_request_cash_payment(
    payload: _CashAdminRequestBody,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Admin Collect Cash flow (Rent only): records a CASH payment as PENDING_VERIFICATION
    for manual confirmation, linked to the resident's RENT invoice for the billing month."""
    from datetime import date as _date
    from app.services.alert_service import notify_home
    from app.services.audit_service import record_audit_log
    from app.services.payment_state import lock_invoice

    verify_property_access(payload.property_id, current_user, db)
    if (payload.invoice_type or "").strip().upper() != "RENT":
        raise BadRequestError("Collect Cash only supports Rent.")
    if (payload.payment_mode or "").strip().upper() != "CASH":
        raise BadRequestError("Collect Cash only supports CASH payments.")
    try:
        parsed_due = _date.fromisoformat(payload.due_date)
    except ValueError:
        raise BadRequestError("Enter a valid date (YYYY-MM-DD).")

    resident = db.get(Resident, payload.resident_id)
    if not resident or resident.property_id != payload.property_id:
        raise NotFoundError("Resident not found in the specified property.")

    amount = payload.amount
    if not amount.is_finite() or amount <= Decimal("0.00"):
        raise BadRequestError("Amount must be greater than zero.")

    billing_month = parsed_due.isoformat()[:7]
    idem_key = payload.idempotency_key.strip() if payload.idempotency_key and payload.idempotency_key.strip() else None
    if idem_key:
        existing_key = db.scalar(
            sa.select(Payment).where(
                Payment.resident_id == resident.id,
                Payment.idempotency_key == idem_key,
            )
        )
        if existing_key:
            return APIResponse(
                success=True,
                message="Cash payment already recorded and awaiting confirmation.",
                data=_build_upi_status_read(db, existing_key),
            )

    invoice = db.scalar(
        sa.select(Invoice).where(
            Invoice.resident_id == resident.id,
            Invoice.billing_month == billing_month,
            Invoice.invoice_type == "RENT",
        ).with_for_update()
    )
    if invoice and invoice.status != "CANCELLED":
        invoice = lock_invoice(db, invoice.id) or invoice
        outstanding = Decimal(str(invoice.amount)) - Decimal(str(invoice.paid_amount))
        if invoice.status == "PAID" or outstanding <= Decimal("0.00"):
            raise ConflictError(f"Rent invoice for {billing_month} is already fully paid.")
        if amount > outstanding:
            raise ConflictError(f"Cash amount INR {amount} exceeds remaining rent balance INR {outstanding}.")
        existing_waiting = db.scalar(
            sa.select(Payment).where(
                Payment.invoice_id == invoice.id,
                Payment.status == "PENDING_VERIFICATION",
            ).limit(1)
        )
        if existing_waiting:
            if (existing_waiting.payment_mode or "").upper() == "CASH":
                return APIResponse(
                    success=True,
                    message="Cash payment is already pending confirmation for this rent bill.",
                    data=_build_upi_status_read(db, existing_waiting),
                )
            raise ConflictError("A UPI payment is already pending verification for this rent bill.")
    else:
        invoice = invoice or Invoice()
        for field, value in dict(
            property_id=payload.property_id,
            resident_id=resident.id,
            invoice_number=f"INV-{billing_month.replace('-', '')}-{uuid.uuid4().hex[:8].upper()}",
            billing_month=billing_month,
            invoice_type="RENT",
            amount=float(amount),
            paid_amount=0.00,
            due_date=parsed_due,
            status="PENDING",
            notes=(payload.notes or "").strip() or None,
        ).items():
            setattr(invoice, field, value)
        db.add(invoice)
        db.flush()

    payment = Payment(
        property_id=payload.property_id,
        invoice_id=invoice.id,
        resident_id=resident.id,
        payment_number=f"PAY-CSH-{uuid.uuid4().hex[:16].upper()}",
        idempotency_key=idem_key,
        amount=amount,
        payment_mode="CASH",
        gateway_order_id=f"CASH-{uuid.uuid4().hex[:12].upper()}",
        status="PENDING_VERIFICATION",
        verification_status="PENDING",
        notes=(payload.notes or "").strip() or None,
    )
    db.add(payment)
    db.flush()
    record_audit_log(
        db=db,
        action="CASH_PAYMENT_REQUESTED",
        resource_type="payment",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=payload.property_id,
        resource_id=str(payment.id),
        details={"invoice_id": str(invoice.id), "invoice_type": "RENT", "amount": float(amount), "payment_mode": "CASH"},
        commit=False,
    )
    db.commit()
    db.refresh(payment)
    notify_home(
        db,
        payload.property_id,
        "PAYMENT",
        f"Cash payment to confirm: {resident.full_name or 'Resident'}",
        f"Cash rent payment of INR {float(amount):,.0f} is pending confirmation.",
        "/manage/confirm-payments",
    )
    return APIResponse(
        success=True,
        message="Cash payment recorded and awaiting manual confirmation.",
        data=_build_upi_status_read(db, payment),
    )


@router.post("/cash/initiate", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_201_CREATED)
def initiate_cash_payment(
    payload: _CashInitiateBody,
    active_resident: Resident = Depends(get_current_active_resident),
    db: Session = Depends(get_db),
):
    """Records a resident-reported cash payment as PENDING_VERIFICATION until admin confirms it."""
    from app.services.alert_service import notify_home
    from app.services.audit_service import record_audit_log
    from app.services.payment_state import lock_invoice

    invoice = lock_invoice(db, payload.invoice_id)
    if not invoice:
        raise NotFoundError("Invoice not found.")
    if invoice.resident_id != active_resident.id:
        raise PermissionDeniedError("Residents can only pay their own invoices.")
    if invoice.property_id != active_resident.property_id:
        raise PermissionDeniedError("Invoice does not belong to resident's allocated property.")
    if invoice.status in ("PAID", "CANCELLED"):
        raise ConflictError(f"Invoice is not eligible for payment (current status: '{invoice.status}').")

    outstanding = Decimal(str(invoice.amount)) - Decimal(str(invoice.paid_amount))
    if outstanding <= Decimal("0.00"):
        raise ConflictError("Invoice has no outstanding balance.")

    idem_key = payload.idempotency_key.strip() if payload.idempotency_key and payload.idempotency_key.strip() else None
    if idem_key:
        existing_key = db.scalar(
            sa.select(Payment).where(Payment.invoice_id == invoice.id, Payment.idempotency_key == idem_key)
        )
        if existing_key:
            return APIResponse(
                success=True,
                message="Cash payment request already recorded.",
                data=_build_upi_status_read(db, existing_key),
            )

    existing_waiting = db.scalar(
        sa.select(Payment).where(
            Payment.invoice_id == invoice.id,
            Payment.status == "PENDING_VERIFICATION",
        ).limit(1)
    )
    if existing_waiting:
        if (existing_waiting.payment_mode or "").upper() == "CASH":
            return APIResponse(
                success=True,
                message="Cash payment is already pending admin confirmation.",
                data=_build_upi_status_read(db, existing_waiting),
            )
        raise ConflictError("A UPI payment is already pending verification for this bill.")

    payment = Payment(
        property_id=invoice.property_id,
        invoice_id=invoice.id,
        resident_id=active_resident.id,
        payment_number=f"PAY-CSH-{uuid.uuid4().hex[:16].upper()}",
        idempotency_key=idem_key,
        amount=outstanding,
        payment_mode="CASH",
        gateway_order_id=f"CASH-{uuid.uuid4().hex[:12].upper()}",
        status="PENDING_VERIFICATION",
        verification_status="PENDING",
        notes=(payload.notes or "").strip() or None,
    )
    db.add(payment)
    db.flush()
    record_audit_log(
        db=db,
        action="CASH_PAYMENT_REQUESTED",
        resource_type="payment",
        user_id=active_resident.user_id,
        user_role="RESIDENT",
        property_id=invoice.property_id,
        resource_id=str(payment.id),
        details={"invoice_id": str(invoice.id), "amount": float(outstanding), "payment_mode": "CASH"},
        commit=False,
    )
    db.commit()
    db.refresh(payment)
    notify_home(
        db,
        invoice.property_id,
        "PAYMENT",
        f"Cash payment to confirm: {active_resident.full_name or 'Resident'}",
        f"{active_resident.full_name or 'Resident'} reported paying INR {float(outstanding):,.0f} in cash. Confirm or reject in Payments.",
        "/manage/confirm-payments",
    )
    return APIResponse(
        success=True,
        message="Cash payment submitted and awaiting admin confirmation.",
        data=_build_upi_status_read(db, payment),
    )


@router.post("/cash/{payment_id}/confirm", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def confirm_cash_payment(
    payment_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    payload: _CashActionBody = _CashActionBody(),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Manually confirms a pending CASH payment (no UTR required). Strictly refuses non-CASH payments."""
    from app.services.audit_service import record_audit_log
    from app.services.payment_state import FINAL_STATUSES, lock_invoice_and_payment, transition_payment

    invoice, payment = lock_invoice_and_payment(db, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")
    verify_property_access(payment.property_id, current_user, db)
    if (payment.payment_mode or "").upper() != "CASH":
        raise BadRequestError("Only cash payments can be confirmed manually here.")

    existing_receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == payment.id))
    if payment.status in FINAL_STATUSES or existing_receipt:
        if payment.status not in FINAL_STATUSES:
            transition_payment(payment, "PAID")
            db.commit()
        return APIResponse(
            success=True,
            message="Cash payment already confirmed.",
            data=_build_upi_status_read(db, payment, existing_receipt),
        )
    if payment.status != "PENDING_VERIFICATION":
        raise BadRequestError(f"Cash payment cannot be confirmed from status '{payment.status}'.")
    if not invoice or invoice.property_id != payment.property_id:
        raise NotFoundError("Invoice associated with payment not found.")
    if invoice.status == "CANCELLED":
        raise ConflictError("Cannot confirm payment against a cancelled invoice.")

    current_paid = Decimal(str(invoice.paid_amount))
    invoice_total = Decimal(str(invoice.amount))
    amount = Decimal(str(payment.amount))
    if invoice.status == "PAID" or current_paid >= invoice_total:
        raise ConflictError("Invoice has already been fully settled.")
    if current_paid + amount > invoice_total:
        raise ConflictError(f"Payment amount {amount} exceeds invoice outstanding balance {invoice_total - current_paid}.")

    now = datetime.now(timezone.utc)
    transition_payment(payment, "PAID")
    payment.paid_at = now
    payment.verification_status = "VERIFIED"
    payment.verified_by = current_user.id
    payment.verified_at = now
    payment.rejection_reason = None
    if not payment.gateway_payment_id:
        payment.gateway_payment_id = f"CASH-{payment.payment_number}"
    if payload.notes and payload.notes.strip():
        payment.notes = payload.notes.strip()

    new_paid = current_paid + amount
    invoice.paid_amount = float(new_paid)
    invoice.status = "PAID" if new_paid >= invoice_total else "PARTIALLY_PAID"

    receipt = Receipt(
        payment_id=payment.id,
        invoice_id=invoice.id,
        receipt_number=f"RCT-CSH-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}",
        amount=amount,
        issued_at=now,
        whatsapp_status="PENDING",
        whatsapp_attempts=0,
    )
    db.add(receipt)
    record_audit_log(
        db=db,
        action="CASH_PAYMENT_CONFIRMED",
        resource_type="payment",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=payment.property_id,
        resource_id=str(payment.id),
        details={"amount": float(amount), "invoice_id": str(invoice.id), "receipt_number": receipt.receipt_number},
        commit=False,
    )
    db.commit()
    db.refresh(payment)
    db.refresh(receipt)
    schedule_receipt_delivery(background_tasks, db, receipt)
    return APIResponse(
        success=True,
        message="Cash payment confirmed and receipt issued.",
        data=_build_upi_status_read(db, payment, receipt),
    )


@router.post("/cash/{payment_id}/reject", response_model=APIResponse[UpiPaymentStatusRead], status_code=status.HTTP_200_OK)
def reject_cash_payment(
    payment_id: uuid.UUID,
    payload: _CashActionBody = _CashActionBody(),
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Rejects a pending CASH payment. Strictly refuses non-CASH and already settled payments."""
    from app.services.audit_service import record_audit_log
    from app.services.payment_state import FINAL_STATUSES, lock_invoice_and_payment, transition_payment

    _, payment = lock_invoice_and_payment(db, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")
    verify_property_access(payment.property_id, current_user, db)
    if (payment.payment_mode or "").upper() != "CASH":
        raise BadRequestError("Only cash payments can be rejected here.")
    existing_receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == payment.id))
    if payment.status in FINAL_STATUSES or existing_receipt:
        raise ConflictError("Cannot reject an already settled payment.")

    reason = (payload.notes or "").strip() or "Cash payment rejected by admin."
    transition_payment(payment, "FAILED")
    payment.verification_status = "REJECTED"
    payment.verified_by = current_user.id
    payment.verified_at = datetime.now(timezone.utc)
    payment.rejection_reason = reason
    record_audit_log(
        db=db,
        action="CASH_PAYMENT_REJECTED",
        resource_type="payment",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=payment.property_id,
        resource_id=str(payment.id),
        details={"reason": reason},
        commit=False,
    )
    db.commit()
    db.refresh(payment)
    return APIResponse(
        success=True,
        message="Cash payment rejected.",
        data=_build_upi_status_read(db, payment),
    )


# How long an identical entry on the same bill counts as a double tap rather than more money.
DOUBLE_TAP = timedelta(seconds=60)


def _check_received_once(db: Session, invoice: Invoice, amount: Decimal, mode: str, reference: Optional[str]) -> Optional[str]:
    """Refuses money recorded twice on a *locked* invoice. Returns the reference to store.

    The stored reference has to be unique, but one cheque or transfer can pay several bills, so from
    the second bill on it gets a number ("UTR123 #2")."""
    same_bill = sa.select(Payment.id).where(Payment.invoice_id == invoice.id, Payment.status.in_(("PAID", "SUCCESS")))
    if db.scalar(same_bill.where(
        Payment.amount == amount, Payment.payment_mode == mode, Payment.reservation_expires_at.is_(None),
        Payment.created_at > datetime.now(timezone.utc) - DOUBLE_TAP,
    ).limit(1)):
        raise ConflictError("The same payment was saved on this bill a moment ago. If you were really paid twice, add it again in a minute.")
    reference = (reference or "").strip()
    if not reference:
        return None
    family = sa.or_(Payment.gateway_payment_id == reference, Payment.gateway_payment_id.startswith(f"{reference} #", autoescape=True))
    if sum(c.isdigit() for c in reference) >= 6 and db.scalar(same_bill.where(family).limit(1)):
        raise ConflictError(f"Reference '{reference}' is already recorded on this bill.")
    used = db.scalar(sa.select(sa.func.count(Payment.id)).where(family)) or 0
    return f"{reference[:140]} #{used + 1}" if used else reference


@router.post("/manual", response_model=APIResponse[ManualPaymentRead], status_code=status.HTTP_201_CREATED)
def record_manual_payment(
    payload: ManualPaymentCreate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF")),
    db: Session = Depends(get_db),
):
    """Records a manual cash, bank transfer, cheque, or POS card payment by authorized staff."""
    invoice = db.scalar(sa.select(Invoice).where(Invoice.id == payload.invoice_id).with_for_update())
    if not invoice:
        raise NotFoundError("Invoice not found.")

    verify_property_access(invoice.property_id, current_user, db)

    if invoice.status in ("CANCELLED", "PAID"):
        raise ConflictError(f"Cannot record payment for invoice with status '{invoice.status}'.")

    outstanding = Decimal(str(invoice.amount)) - Decimal(str(invoice.paid_amount))
    if payload.amount > outstanding:
        raise ConflictError(f"Payment amount INR {payload.amount} exceeds remaining invoice balance INR {outstanding}.")
    reference = _check_received_once(db, invoice, payload.amount, payload.payment_mode.upper(), payload.reference_number)

    now = datetime.now(timezone.utc)
    payment_number = f"PAY-MAN-{uuid.uuid4().hex[:14].upper()}"
    payment = Payment(
        property_id=invoice.property_id,
        invoice_id=invoice.id,
        resident_id=invoice.resident_id,
        payment_number=payment_number,
        amount=payload.amount,
        payment_mode=payload.payment_mode.upper(),
        gateway_payment_id=reference or f"REF-{uuid.uuid4().hex[:12].upper()}",
        status="PAID",
        paid_at=now,
        notes=payload.notes,
    )
    db.add(payment)
    db.flush()

    new_paid = Decimal(str(invoice.paid_amount)) + payload.amount
    invoice.paid_amount = float(new_paid)
    if new_paid >= Decimal(str(invoice.amount)):
        invoice.status = "PAID"
    elif new_paid > Decimal("0.00"):
        invoice.status = "PARTIALLY_PAID"

    receipt_number = f"RCT-MAN-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
    receipt = Receipt(
        payment_id=payment.id,
        invoice_id=invoice.id,
        receipt_number=receipt_number,
        amount=payload.amount,
        issued_at=now,
        whatsapp_status="PENDING",
        whatsapp_attempts=0,
    )
    db.add(receipt)

    from app.services.audit_service import record_audit_log
    record_audit_log(
        db=db,
        action="MANUAL_PAYMENT_RECORDED",
        resource_type="payment",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else "STAFF",
        property_id=invoice.property_id,
        resource_id=str(payment.id),
        details={
            "payment_number": payment.payment_number,
            "invoice_number": invoice.invoice_number,
            "amount": float(payload.amount),
            "payment_mode": payload.payment_mode,
            "reference_number": payload.reference_number,
            "receipt_number": receipt.receipt_number,
        },
    )

    db.commit()
    db.refresh(payment)
    db.refresh(invoice)
    db.refresh(receipt)

    remaining_balance = max(0.0, float(invoice.amount) - float(invoice.paid_amount))

    return APIResponse(
        success=True,
        message="Manual payment recorded and receipt issued successfully.",
        data=ManualPaymentRead(
            payment_id=payment.id,
            payment_number=payment.payment_number,
            invoice_id=invoice.id,
            amount=float(payment.amount),
            payment_mode=payment.payment_mode,
            status=payment.status,
            paid_at=payment.paid_at or now,
            receipt_id=receipt.id,
            receipt_number=receipt.receipt_number,
            invoice_status=invoice.status,
            new_paid_amount=float(invoice.paid_amount),
            remaining_balance=remaining_balance,
        ),
    )


DEMO_PAYMENT_OPENAPI_EXTRA = {
    "requestBody": {
        "description": "Demo payment payload. Provide `idempotency_key` to support safe retries and avoid 409 Conflict.",
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "$ref": "#/components/schemas/DemoPaymentRequest"
                },
                "examples": {
                    "with_idempotency_key": {
                        "summary": "Demo payment with idempotency key (Recommended)",
                        "description": "Includes an idempotency_key for safe retry and deduplication.",
                        "value": {
                            "invoice_id": "550e8400-e29b-41d4-a716-446655440000",
                            "amount": 12000.00,
                            "payment_mode": "DEMO_ONLINE",
                            "idempotency_key": "demo-idem-20261101-001",
                        },
                    },
                    "full_invoice_balance": {
                        "summary": "Full balance payment (omits amount)",
                        "description": "Automatically settles the total outstanding invoice balance.",
                        "value": {
                            "invoice_id": "550e8400-e29b-41d4-a716-446655440000",
                            "payment_mode": "DEMO_ONLINE",
                            "idempotency_key": "demo-idem-20261101-002",
                        },
                    },
                },
            }
        },
    }
}


@router.post(
    "/demo/pay",
    response_model=APIResponse[DemoPaymentResponse],
    status_code=status.HTTP_200_OK,
    summary="Process Demo Payment",
    description=(
        "Processes an instant demo payment in local testing mode without requiring external payment gateway credentials.\n\n"
        "### Idempotency Protection\n"
        "- When `idempotency_key` is supplied, repeated requests with the same key for the same invoice "
        "return the existing payment and digital receipt with HTTP 200 without creating duplicate payments or duplicate receipts.\n"
        "- If the invoice has already been settled and a request is made with a different or missing `idempotency_key`, "
        "the endpoint rejects it with HTTP 409 Conflict."
    ),
    openapi_extra=DEMO_PAYMENT_OPENAPI_EXTRA,
)
def process_demo_payment(
    payload: DemoPaymentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Processes an instant demo payment in local testing mode without requiring external payment gateway credentials."""
    if settings.is_production:
        # Would let a resident mark their own rent as paid without paying.
        raise NotFoundError("Not found.")
    invoice = db.scalar(sa.select(Invoice).where(Invoice.id == payload.invoice_id).with_for_update())
    if not invoice:
        raise NotFoundError("Invoice not found.")

    resident = db.get(Resident, invoice.resident_id)
    if not resident or resident.property_id != invoice.property_id:
        raise NotFoundError("Invoice resident relationship is invalid.")

    if current_user.role.name == "RESIDENT":
        if resident.user_id != current_user.id:
            raise PermissionDeniedError("Residents can only pay their own invoices.")
        if getattr(current_user, "approval_status", "APPROVED") != "APPROVED" or resident.status not in LIVING_STATUSES:
            raise PermissionDeniedError("Resident account is pending admin approval or inactive.")
    else:
        verify_property_access(invoice.property_id, current_user, db)

    # Clean idempotency key
    idem_key = payload.idempotency_key.strip() if payload.idempotency_key and payload.idempotency_key.strip() else None

    # Idempotency protection for demo payments (checked before status to return existing payment safely)
    if idem_key:
        existing = db.scalar(
            sa.select(Payment).where(
                Payment.invoice_id == invoice.id,
                Payment.idempotency_key == idem_key,
            )
        )
        if existing:
            existing_receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == existing.id))
            if not existing_receipt:
                existing_receipt = db.scalar(sa.select(Receipt).where(Receipt.invoice_id == invoice.id))
            remaining_balance = max(0.0, float(invoice.amount) - float(invoice.paid_amount))
            return APIResponse(
                success=True,
                message="Demo payment already processed (idempotent duplicate).",
                data=DemoPaymentResponse(
                    payment_id=existing.id,
                    payment_number=existing.payment_number,
                    invoice_id=existing.invoice_id,
                    amount=float(existing.amount),
                    status=existing.status,
                    paid_at=existing.paid_at or existing.created_at,
                    receipt_id=existing_receipt.id if existing_receipt else None,
                    receipt_number=existing_receipt.receipt_number if existing_receipt else None,
                    invoice_status=invoice.status,
                    paid_amount=float(invoice.paid_amount),
                    remaining_balance=remaining_balance,
                ),
            )

    if invoice.status in ("CANCELLED", "PAID"):
        raise ConflictError(f"Invoice is not eligible for payment (current status: '{invoice.status}').")

    outstanding = Decimal(str(invoice.amount)) - Decimal(str(invoice.paid_amount))
    pay_amount = payload.amount if payload.amount is not None else outstanding
    if pay_amount <= Decimal("0.00"):
        raise ConflictError("Payment amount must be greater than zero.")
    if pay_amount > outstanding:
        raise ConflictError(f"Requested amount INR {pay_amount} exceeds outstanding invoice balance INR {outstanding}.")

    # Enforce DEMO_ prefix to prevent demo payments from colliding with real payment modes
    raw_mode = (payload.payment_mode or "DEMO_ONLINE").upper()
    clean_mode = raw_mode if raw_mode.startswith("DEMO_") else f"DEMO_{raw_mode}"

    now = datetime.now(timezone.utc)
    payment_number = f"PAY-DEMO-{uuid.uuid4().hex[:14].upper()}"
    demo_order_id = f"order_demo_{uuid.uuid4().hex[:12]}"
    demo_payment_id = f"pay_demo_{uuid.uuid4().hex[:12]}"

    payment = Payment(
        property_id=invoice.property_id,
        invoice_id=invoice.id,
        resident_id=resident.id,
        payment_number=payment_number,
        idempotency_key=idem_key,
        amount=pay_amount,
        payment_mode=clean_mode,
        gateway_order_id=demo_order_id,
        gateway_payment_id=demo_payment_id,
        status="PAID",
        paid_at=now,
    )
    db.add(payment)
    db.flush()

    new_paid = Decimal(str(invoice.paid_amount)) + pay_amount
    invoice.paid_amount = float(new_paid)
    if new_paid >= Decimal(str(invoice.amount)):
        invoice.status = "PAID"
    elif new_paid > Decimal("0.00"):
        invoice.status = "PARTIALLY_PAID"

    receipt_number = f"RCT-DEMO-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
    receipt = Receipt(
        payment_id=payment.id,
        invoice_id=invoice.id,
        receipt_number=receipt_number,
        amount=pay_amount,
        issued_at=now,
        whatsapp_status="PENDING",
        whatsapp_attempts=0,
    )
    db.add(receipt)

    from app.services.audit_service import record_audit_log
    record_audit_log(
        db=db,
        action="DEMO_PAYMENT_PROCESSED",
        resource_type="payment",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else "RESIDENT",
        property_id=invoice.property_id,
        resource_id=str(payment.id),
        details={
            "payment_number": payment.payment_number,
            "invoice_number": invoice.invoice_number,
            "amount": float(pay_amount),
            "receipt_number": receipt.receipt_number,
            "demo_payment_id": demo_payment_id,
        },
    )

    db.commit()
    db.refresh(payment)
    db.refresh(invoice)
    db.refresh(receipt)

    remaining_balance = max(0.0, float(invoice.amount) - float(invoice.paid_amount))

    return APIResponse(
        success=True,
        message="Demo payment processed and receipt generated successfully.",
        data=DemoPaymentResponse(
            payment_id=payment.id,
            payment_number=payment.payment_number,
            invoice_id=invoice.id,
            amount=float(pay_amount),
            status=payment.status,
            paid_at=payment.paid_at or now,
            receipt_id=receipt.id,
            receipt_number=receipt.receipt_number,
            invoice_status=invoice.status,
            paid_amount=float(invoice.paid_amount),
            remaining_balance=remaining_balance,
        ),
    )


@router.post(
    "/collect",
    response_model=APIResponse[RentCollectionRead],
    status_code=status.HTTP_201_CREATED,
    summary="Admin Offline Rent Collection",
    description="Collects rent offline (Cash, Bank Transfer, UPI, Cheque), updates invoice balance and generates receipt.",
)
def collect_rent(
    payload: RentCollectionCreate,
    current_user: User = Depends(require_roles("SUPER_ADMIN", "ADMIN", "OWNER", "PROPERTY_MANAGER")),
    db: Session = Depends(get_db),
):
    """Collects rent offline and updates invoice status with atomic transaction guarantee."""
    verify_property_access(payload.property_id, current_user, db)

    invoice = db.scalar(
        sa.select(Invoice).where(Invoice.id == payload.invoice_id).with_for_update()
    )
    if not invoice:
        raise NotFoundError("Invoice not found.")
    if invoice.property_id != payload.property_id:
        raise BadRequestError("Invoice does not belong to specified property.")
    if invoice.resident_id != payload.resident_id:
        raise BadRequestError("Invoice does not belong to specified resident.")

    if invoice.status in ("CANCELLED", "PAID"):
        raise ConflictError(f"Invoice is not eligible for collection (current status: '{invoice.status}').")

    outstanding = Decimal(str(invoice.amount)) - Decimal(str(invoice.paid_amount))
    if payload.collect_amount <= Decimal("0.00"):
        raise BadRequestError("Collection amount must be greater than zero.")
    if payload.collect_amount > outstanding:
        raise ConflictError(f"Collection amount INR {payload.collect_amount} exceeds outstanding balance INR {outstanding}.")
    reference = _check_received_once(
        db, invoice, payload.collect_amount, payload.payment_mode.upper(), payload.transaction_reference)

    now = payload.collection_date or datetime.now(timezone.utc)
    if not now.tzinfo:  # typed in by the owner, so it is the time at the PG
        now = now.replace(tzinfo=tz())
    payment_number = f"PAY-COL-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"

    payment = Payment(
        property_id=payload.property_id,
        invoice_id=payload.invoice_id,
        resident_id=payload.resident_id,
        payment_number=payment_number,
        amount=payload.collect_amount,
        payment_mode=payload.payment_mode.upper(),
        gateway_order_id=reference or f"OFFLINE-{uuid.uuid4().hex[:8]}",
        gateway_payment_id=reference or f"OFFLINE-{uuid.uuid4().hex[:8]}",
        status="SUCCESS",
        paid_at=now,
        notes=payload.notes,
    )
    db.add(payment)
    db.flush()

    new_paid = Decimal(str(invoice.paid_amount)) + payload.collect_amount
    invoice.paid_amount = float(new_paid)
    if new_paid >= Decimal(str(invoice.amount)):
        invoice.status = "PAID"
    elif new_paid > Decimal("0.00"):
        invoice.status = "PARTIALLY_PAID"

    receipt_number = f"RCT-COL-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
    receipt = Receipt(
        payment_id=payment.id,
        invoice_id=invoice.id,
        receipt_number=receipt_number,
        amount=payload.collect_amount,
        issued_at=now,
        whatsapp_status="PENDING",
        whatsapp_attempts=0,
    )
    db.add(receipt)

    from app.services.audit_service import record_audit_log
    record_audit_log(
        db=db,
        action="RENT_COLLECTED",
        resource_type="payments",
        user_id=current_user.id,
        user_email=current_user.email,
        user_role=current_user.role.name if current_user.role else None,
        property_id=invoice.property_id,
        resource_id=str(payment.id),
        details={
            "payment_number": payment.payment_number,
            "invoice_number": invoice.invoice_number,
            "amount": float(payload.collect_amount),
            "payment_mode": payment.payment_mode,
            "receipt_number": receipt.receipt_number,
            "notes": payload.notes,
        },
    )

    db.commit()
    db.refresh(payment)
    db.refresh(invoice)
    db.refresh(receipt)

    remaining_balance = max(0.0, float(invoice.amount) - float(invoice.paid_amount))

    return APIResponse(
        success=True,
        message="Rent collected successfully.",
        data=RentCollectionRead(
            payment_id=payment.id,
            payment_number=payment.payment_number,
            invoice_id=invoice.id,
            resident_id=invoice.resident_id,
            property_id=invoice.property_id,
            amount=float(payload.collect_amount),
            payment_mode=payment.payment_mode,
            status=payment.status,
            paid_at=payment.paid_at or now,
            receipt_id=receipt.id,
            receipt_number=receipt.receipt_number,
            invoice_status=invoice.status,
            invoice_paid_amount=float(invoice.paid_amount),
            remaining_balance=remaining_balance,
        ),
    )


@router.get(
    "/{payment_id}",
    response_model=APIResponse[PaymentDetailRead],
    status_code=status.HTTP_200_OK,
    summary="Get Payment Details",
)
def get_payment_detail(
    payment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieves full payment details with receipt and invoice data."""
    payment = db.get(Payment, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")

    resident = db.get(Resident, payment.resident_id)
    if current_user.role.name == "RESIDENT":
        if not resident or resident.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
    else:
        verify_property_access(payment.property_id, current_user, db)

    receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == payment.id))
    invoice = db.get(Invoice, payment.invoice_id)
    resident_user = resident.user if resident else None

    detail = PaymentDetailRead(
        id=payment.id,
        payment_number=payment.payment_number,
        property_id=payment.property_id,
        invoice_id=payment.invoice_id,
        resident_id=payment.resident_id,
        amount=float(payment.amount),
        payment_mode=payment.payment_mode,
        status=payment.status,
        gateway_order_id=payment.gateway_order_id,
        gateway_payment_id=payment.gateway_payment_id,
        paid_at=payment.paid_at,
        created_at=payment.created_at,
        receipt_id=receipt.id if receipt else None,
        receipt_number=receipt.receipt_number if receipt else None,
        resident_name=resident_user.full_name if resident_user else None,
        resident_phone=resident_user.phone if resident_user else None,
        invoice_number=invoice.invoice_number if invoice else None,
    )
    return APIResponse(
        success=True,
        message="Payment details retrieved successfully.",
        data=detail,
    )


@router.get(
    "/{payment_id}/receipt",
    response_model=APIResponse[Dict[str, Any]],
    status_code=status.HTTP_200_OK,
    summary="Get Payment Receipt",
)
def get_payment_receipt(
    payment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieves receipt metadata for a given payment."""
    payment = db.get(Payment, payment_id)
    if not payment:
        raise NotFoundError("Payment not found.")

    resident = db.get(Resident, payment.resident_id)
    if current_user.role.name == "RESIDENT":
        if not resident or resident.user_id != current_user.id:
            raise PermissionDeniedError("Access denied.")
    else:
        verify_property_access(payment.property_id, current_user, db)

    receipt = db.scalar(sa.select(Receipt).where(Receipt.payment_id == payment.id))
    if not receipt:
        raise NotFoundError("Receipt not found for this payment.")

    return APIResponse(
        success=True,
        message="Receipt retrieved successfully.",
        data={
            "receipt_id": str(receipt.id),
            "receipt_number": receipt.receipt_number,
            "payment_id": str(payment.id),
            "invoice_id": str(receipt.invoice_id),
            "amount": float(receipt.amount),
            "issued_at": receipt.issued_at.isoformat() if receipt.issued_at else None,
            "receipt_url": f"/api/v1/receipts/{receipt.id}/pdf",
        },
    )

