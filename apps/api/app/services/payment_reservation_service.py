from datetime import datetime, timedelta, timezone
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.services.payment_state import FINAL_STATUSES, transition_payment

RESERVE_FOR = timedelta(minutes=15)


def check_not_reserved(db: Session, invoice: Invoice, amount: Decimal, now: datetime, ignore: Payment | None = None) -> None:
    """Refuses an amount that is more than what is still due and not already being paid. The invoice must be locked."""
    reserved = sa.select(sa.func.coalesce(sa.func.sum(Payment.amount), 0)).where(
        Payment.invoice_id == invoice.id, Payment.status == "PENDING", Payment.reservation_expires_at > now)
    if ignore is not None:
        reserved = reserved.where(Payment.id != ignore.id)
    outstanding = Decimal(str(invoice.amount)) - Decimal(str(invoice.paid_amount)) - Decimal(str(db.scalar(reserved)))
    if amount > outstanding:
        raise ConflictError("Requested amount exceeds the invoice outstanding balance.")


def reuse_payment_request(db: Session, invoice: Invoice, payment: Payment, amount: Decimal, now: datetime) -> None:
    """Makes an earlier request with the same idempotency key payable again, or says why it cannot be.

    Razorpay takes another try on an order after a failed or abandoned one. Handing the order back without
    reserving the money again gave links that had already run out."""
    if Decimal(str(payment.amount)) != amount:
        raise ConflictError("Idempotency key was already used with a different amount.")
    if payment.status in FINAL_STATUSES:
        raise ConflictError("This payment has already been completed.")
    if payment.status not in ("PENDING", "FAILED"):
        raise ConflictError("This payment request has ended. Please start a new one.")
    until = payment.reservation_expires_at
    if until and not until.tzinfo:
        until = until.replace(tzinfo=timezone.utc)
    if payment.status == "PENDING" and (until is None or until > now):
        return
    check_not_reserved(db, invoice, amount, now, ignore=payment)
    transition_payment(payment, "PENDING")
    payment.reservation_expires_at = now + RESERVE_FOR
    db.flush()


class PaymentReservationService:
    """Idempotently expires only unconfirmed, time-limited payment requests."""
    def __init__(self, db: Session):
        self.db = db

    def expire_due(self, now: datetime | None = None) -> int:
        now = now or datetime.now(timezone.utc)
        result = self.db.execute(
            sa.update(Payment)
            .execution_options(synchronize_session=False)
            .where(Payment.status == "PENDING", Payment.reservation_expires_at.is_not(None), Payment.reservation_expires_at <= now)
            .values(status="EXPIRED")
        )
        self.db.commit()
        return result.rowcount
