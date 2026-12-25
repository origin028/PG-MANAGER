"""Validates signed bank UPI notifications and settles only unambiguous credits.

The signature proves who sent the message, not that money arrived. A payment is settled only
when the bank states success, quotes its own reference (UTR/RRN) and reports exactly the amount
we asked for, in rupees. Everything else is stored for manual review and settles nothing.
"""
import hashlib
import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import ConflictError, NotFoundError
from app.models.payment import Payment
from app.models.receipt import Receipt
from app.models.webhook_event import ProcessedWebhookEvent
from app.services.audit_service import record_audit_log
from app.services.payment_state import lock_invoice_and_payment, transition_payment
from app.services.upi_payment_service import UpiPaymentService

logger = logging.getLogger(__name__)

SUCCESS_STATUSES = frozenset({"SUCCESS", "SUCCESSFUL", "CREDITED", "COMPLETED", "PAID"})
_STATUS_KEYS = ("status", "txnstatus", "transactionstatus", "paymentstatus")
_TYPE_KEYS = ("event", "eventtype", "type", "txntype", "transactiontype")
# A *successful* refund or debit is not a rent payment.
_NON_CREDIT_WORDS = ("REVERS", "REFUND", "DEBIT", "CHARGEBACK", "FAIL", "DECLIN", "PENDING", "EXPIR", "CANCEL")


class BankWebhookResult:
    def __init__(self, message: str, payment: Optional[Payment] = None, receipt: Optional[Receipt] = None,
                 for_review: bool = False):
        self.message = message
        self.payment = payment
        self.receipt = receipt
        self.for_review = for_review


def process_bank_notification(db: Session, payload: Dict[str, Any], raw_body: bytes) -> BankWebhookResult:
    """Handles one authenticated notification. Raises an HTTP error when it cannot be trusted as a credit."""
    txn_ref = _text(payload.get("transaction_ref") or payload.get("tr"))
    bank_utr = _text(payload.get("bank_reference") or payload.get("utr") or payload.get("rrn"))
    event_id = _text(payload.get("event_id")) or f"upi_bank_{txn_ref}_{bank_utr}"
    if len(event_id) > 150:
        event_id = hashlib.sha256(event_id.encode("utf-8")).hexdigest()

    # Only settled notifications are remembered under their own id, so a PENDING message
    # never hides the SUCCESS that follows it.
    if db.scalar(
        sa.select(ProcessedWebhookEvent.id).where(
            ProcessedWebhookEvent.provider == "UPI_BANK", ProcessedWebhookEvent.event_id == event_id
        )
    ):
        return BankWebhookResult("Webhook already processed (idempotent duplicate).")

    def review(reason: str, payment_id: Optional[uuid.UUID] = None, money_claimed: bool = True) -> None:
        _record_for_review(db, payload, raw_body, reason, txn_ref, bank_utr, payment_id, money_claimed)

    if not txn_ref:
        review("Missing transaction_ref.")
        raise _unprocessable("Missing transaction_ref.")

    matches = db.scalars(sa.select(Payment).where(Payment.gateway_order_id == txn_ref).limit(2)).all()
    if not matches:
        review("No payment has this transaction reference.")
        raise NotFoundError("Payment with transaction ref not found.")
    if len(matches) > 1:
        review("Several payments share this transaction reference.")
        raise ConflictError("Transaction reference matches more than one payment.")
    payment = matches[0]
    if (payment.payment_mode or "").upper() == "CASH":
        review("Cash payments cannot be settled via bank UPI webhook.", payment.id, money_claimed=False)
        raise _unprocessable("Cash payments cannot be settled via bank UPI webhook.")

    not_credit = _non_credit_reason(payload)
    if not_credit:
        review(not_credit, payment.id, money_claimed=False)
        return BankWebhookResult(f"Recorded for manual review: {not_credit}", payment, for_review=True)

    problems = _credit_problems(payload, payment, bank_utr)
    if problems:
        review(" ".join(problems), payment.id)
        raise _unprocessable(" ".join(problems))

    try:
        payment, receipt, newly_settled = UpiPaymentService(db).settle_trusted_payment(
            payment_id=payment.id,
            bank_reference=bank_utr,
            event_id=event_id,
            transaction_ref=txn_ref,
            confirmed_amount=_amounts(payload)[0],
        )
    except ConflictError as exc:
        # Money arrived that we cannot apply, e.g. for a cancelled or already paid invoice.
        db.rollback()
        review(exc.message, payment.id)
        raise

    if not newly_settled:
        if payment.gateway_payment_id != bank_utr:
            review(f"Payment was already settled with reference {payment.gateway_payment_id}.", payment.id)
        return BankWebhookResult("Payment already settled.", payment, receipt)
    return BankWebhookResult("UPI payment settled via direct bank webhook.", payment, receipt)


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _values(payload: Dict[str, Any], names: tuple) -> List[str]:
    """Upper-cased values of the given fields, matched ignoring case and separators."""
    found = {}
    for key, value in payload.items():
        found.setdefault(str(key).lower().replace("_", "").replace("-", ""), []).append(_text(value).upper())
    return [value for name in names for value in found.get(name, []) if value]


def _non_credit_reason(payload: Dict[str, Any]) -> Optional[str]:
    """Why the bank itself says this is not a completed credit, if it does."""
    for value in _values(payload, _STATUS_KEYS):
        if value not in SUCCESS_STATUSES:
            return f"Bank status is '{value[:40]}', not a success."
    for value in _values(payload, _TYPE_KEYS):
        if any(word in value for word in _NON_CREDIT_WORDS):
            return f"Bank event '{value[:40]}' is not a credit."
    return None


def _amounts(payload: Dict[str, Any]) -> List[Optional[Decimal]]:
    """Every amount in the payload, in rupees; None marks one that is not a usable number."""
    amounts: List[Optional[Decimal]] = []
    for key in ("amount", "am"):
        if payload.get(key) is None:
            continue
        try:
            value = Decimal(str(payload[key]).strip())
        except InvalidOperation:
            value = None
        amounts.append(value if value is not None and value.is_finite() else None)
    return amounts


def _credit_problems(payload: Dict[str, Any], payment: Payment, bank_utr: str) -> List[str]:
    """What is missing or wrong in a notification that does not deny being a credit."""
    problems = []
    if not _values(payload, _STATUS_KEYS):
        problems.append("Missing payment status.")
    if not bank_utr:
        problems.append("Missing bank reference (UTR / RRN).")
    elif len(bank_utr) > 150:
        problems.append("Bank reference is too long.")

    expected = Decimal(str(payment.amount))
    amounts = _amounts(payload)
    if not amounts:
        problems.append("Missing amount.")
    for amount in amounts:
        if amount is None:
            problems.append("Invalid amount format in bank webhook payload.")
        elif amount <= 0:
            problems.append("Amount must be greater than zero.")
        elif amount != expected:
            problems.append(f"Amount mismatch: received {amount}, expected {payment.amount}.")

    currency = _text(payload.get("currency") or payload.get("cu"))
    if currency and currency.upper() != "INR":
        problems.append(f"Unsupported currency '{currency[:10]}'. Only INR is accepted.")

    # Checked only when the bank sends it, since not every bank does.
    terminal = _values(payload, ("terminalid",))
    if terminal and settings.UPI_BANK_TERMINAL_ID and terminal[0] != settings.UPI_BANK_TERMINAL_ID.strip().upper():
        problems.append("Notification is for a different bank terminal.")
    return problems


def _record_for_review(
    db: Session,
    payload: Dict[str, Any],
    raw_body: bytes,
    reason: str,
    txn_ref: str,
    bank_utr: str,
    payment_id: Optional[uuid.UUID],
    money_claimed: bool,
) -> None:
    """Stores the notification in the audit trail once, however often the bank resends it."""
    digest = hashlib.sha256(raw_body).hexdigest()
    logger.warning("Bank UPI notification %s needs manual review: %s", digest[:12], reason)
    review_id = f"review_{digest}"
    if db.scalar(sa.select(ProcessedWebhookEvent.id).where(ProcessedWebhookEvent.event_id == review_id)):
        return

    payment = None
    if payment_id:
        _, payment = lock_invoice_and_payment(db, payment_id)
        if payment and money_claimed and payment.status == "PENDING":
            # Keeps it on the reconciliation list and stops the invoice being cancelled meanwhile.
            transition_payment(payment, "PENDING_VERIFICATION")
    db.add(
        ProcessedWebhookEvent(
            provider="UPI_BANK", event_id=review_id, event_type="UPI_BANK_NOTIFICATION", status="REVIEW"
        )
    )
    try:
        record_audit_log(
            db=db,
            action="UPI_BANK_NOTIFICATION_REVIEW",
            resource_type="payment",
            user_email="bank_system@webhook",
            user_role="SYSTEM",
            property_id=payment.property_id if payment else None,
            resource_id=str(payment.id) if payment else None,
            details={
                "reason": reason[:500],
                "transaction_ref": txn_ref[:100],
                "bank_reference": bank_utr[:150],
                "amount": _text(payload.get("amount", payload.get("am")))[:40],
                "status": ", ".join(_values(payload, _STATUS_KEYS))[:80],
                "payload_sha256": digest,
            },
            commit=False,
        )
        db.commit()
    except IntegrityError:
        db.rollback()  # the same message was recorded by a parallel delivery
