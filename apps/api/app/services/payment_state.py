"""Single source of truth for payment and invoice status changes.

Rules every writer follows:
  - Lock order is invoice first, then payment. Taking only one of the two is fine.
  - Never decide from a row read before the lock: the lock helpers reload it.
  - Change Payment.status only through ``transition_payment``; settled states are final.
"""
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Tuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.models.invoice import Invoice
from app.models.payment import Payment

SETTLED_STATUSES = frozenset({"PAID", "SUCCESS"})
OPEN_STATUSES = frozenset({"PENDING", "PENDING_VERIFICATION"})
FINAL_STATUSES = SETTLED_STATUSES | {"REFUNDED"}

# FAILED, CANCELLED and EXPIRED are not final: the money can still arrive late, or the
# resident can retry the attempt. Settled and refunded payments never change again here.
PAYMENT_TRANSITIONS = {
    "PENDING": SETTLED_STATUSES | {"PENDING_VERIFICATION", "FAILED", "CANCELLED", "EXPIRED"},
    "PENDING_VERIFICATION": SETTLED_STATUSES | {"FAILED", "CANCELLED"},
    "FAILED": SETTLED_STATUSES | {"PENDING", "PENDING_VERIFICATION", "CANCELLED"},
    "CANCELLED": SETTLED_STATUSES | {"PENDING", "PENDING_VERIFICATION", "FAILED"},
    "EXPIRED": SETTLED_STATUSES | {"PENDING_VERIFICATION", "FAILED", "CANCELLED"},
    "PAID": frozenset(),
    "SUCCESS": frozenset(),
    "REFUNDED": frozenset(),
}

# Status changes a manager may make by hand. PAID and PARTIALLY_PAID only come from payments.
INVOICE_MANUAL_TRANSITIONS = {
    "PENDING": frozenset({"PENDING", "OVERDUE", "CANCELLED"}),
    "OVERDUE": frozenset({"PENDING", "OVERDUE", "CANCELLED"}),
    "PARTIALLY_PAID": frozenset({"OVERDUE"}),
    "CANCELLED": frozenset({"PENDING", "OVERDUE", "CANCELLED"}),
    "PAID": frozenset(),
}


def lock_invoice(db: Session, invoice_id: uuid.UUID) -> Optional[Invoice]:
    """Locks the invoice row and reloads it, replacing any copy read before the lock."""
    return db.scalar(
        sa.select(Invoice)
        .where(Invoice.id == invoice_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def lock_payment(db: Session, payment_id: uuid.UUID) -> Optional[Payment]:
    """Locks the payment row and reloads it, replacing any copy read before the lock."""
    return db.scalar(
        sa.select(Payment)
        .where(Payment.id == payment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def lock_invoice_and_payment(
    db: Session, payment_id: uuid.UUID
) -> Tuple[Optional[Invoice], Optional[Payment]]:
    """Locks a payment together with its invoice, in the shared lock order."""
    # A payment never moves to another invoice, so this unlocked read is safe.
    invoice_id = db.scalar(sa.select(Payment.invoice_id).where(Payment.id == payment_id))
    if invoice_id is None:
        return None, None
    return lock_invoice(db, invoice_id), lock_payment(db, payment_id)


def transition_payment(payment: Payment, new_status: str) -> None:
    """Moves a *locked* payment to ``new_status``, or refuses."""
    if payment.status == new_status and new_status not in SETTLED_STATUSES:
        return
    if new_status not in PAYMENT_TRANSITIONS.get(payment.status, frozenset()):
        raise ConflictError(f"Payment cannot change from '{payment.status}' to '{new_status}'.")
    payment.status = new_status


def check_invoice_status_change(db: Session, invoice: Invoice, new_status: str) -> None:
    """Refuses a manual status change that contradicts the money on a *locked* invoice."""
    paid = Decimal(str(invoice.paid_amount))
    if invoice.status == "PAID" or paid >= Decimal(str(invoice.amount)):
        raise ConflictError("This invoice is fully paid. Its status can no longer be changed by hand.")
    if new_status == "CANCELLED":
        if paid > 0:
            raise ConflictError("Cannot cancel an invoice with recorded payments.")
        _refuse_if_payment_in_progress(db, invoice)
    if new_status == "PENDING" and paid > 0:
        raise ConflictError("This invoice is partly paid and cannot be set back to PENDING.")
    if new_status not in INVOICE_MANUAL_TRANSITIONS.get(invoice.status, frozenset()):
        raise ConflictError(f"Invoice cannot change from '{invoice.status}' to '{new_status}'.")


def _refuse_if_payment_in_progress(db: Session, invoice: Invoice) -> None:
    # Every writer that can open or reopen a payment takes the invoice lock, which the caller holds.
    # An abandoned PENDING attempt stops blocking once its reservation has run out.
    blocking = db.scalar(
        sa.select(Payment.status)
        .where(
            Payment.invoice_id == invoice.id,
            sa.or_(
                Payment.status.in_(("PENDING_VERIFICATION", *SETTLED_STATUSES)),
                sa.and_(
                    Payment.status == "PENDING",
                    sa.or_(
                        Payment.reservation_expires_at.is_(None),
                        Payment.reservation_expires_at > datetime.now(timezone.utc),
                    ),
                ),
            ),
        )
        .limit(1)
    )
    if blocking in SETTLED_STATUSES:
        raise ConflictError("Cannot cancel an invoice with recorded payments.")
    if blocking:
        raise ConflictError(
            "A payment for this invoice is still in progress or awaiting verification. "
            "Confirm or reject that payment before cancelling the invoice."
        )
