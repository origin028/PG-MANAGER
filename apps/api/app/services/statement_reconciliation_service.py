"""Bank statement CSV parser and deterministic UPI reconciliation service.

Ported from YouPI-PG's `statement-parser.js` and `statement-reconciliation.js`.
Matches operator-imported bank statement credit lines against pending UPI
payments by exact amount and 12-digit UTR/RRN, then atomically settles via
`UpiPaymentService.settle_trusted_payment`.
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError
from app.models.payment import Payment
from app.services.upi_payment_service import UpiPaymentService, parse_upi_client_metadata

MAX_STATEMENT_ROWS = 2000
_UTR_RE = re.compile(r"(?<!\d)(\d{12})(?!\d)")


@dataclass
class StatementLine:
    booked_on: Optional[str]
    amount: Decimal
    direction: str  # CREDIT | DEBIT
    utr: Optional[str]
    reference_count: int
    narration: str


def _classify_header(value: str) -> Optional[str]:
    h = re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()
    if not h:
        return None
    if h in ("date", "txn date", "transaction date", "tran date"):
        return "date"
    if h in ("value dt", "value date") or h.startswith("value dt"):
        return "value_date"
    if h in ("narration", "description") or "particular" in h or "remark" in h:
        return "narration"
    if "withdrawal" in h or h == "debit" or h.startswith("debit "):
        return "debit"
    if "deposit" in h or h == "credit" or h.startswith("credit "):
        return "credit"
    if "chq" in h or "ref" in h:
        return "ref"
    return None


def _parse_amount(raw: Any) -> Optional[Decimal]:
    text = str(raw or "").strip()
    if not text or text in ("-", "0", "0.00", "0.0"):
        return Decimal("0.00")
    cleaned = re.sub(r"[₹,\s]", "", text)
    cleaned = re.sub(r"(cr|dr)$", "", cleaned, flags=re.IGNORECASE)
    if not re.fullmatch(r"\d+(\.\d{1,2})?", cleaned):
        return None
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _parse_date(raw: Any) -> Optional[str]:
    text = str(raw or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.fullmatch(r"(\d{2})[/-](\d{2})[/-](\d{4})", text)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.fullmatch(r"(\d{2})[/-](\d{2})[/-](\d{2})", text)
    if m:
        yr = int(m.group(3))
        year = 2000 + yr if yr < 70 else 1900 + yr
        return f"{year:04d}-{m.group(2)}-{m.group(1)}"
    return None


def parse_statement_csv(csv_text: str) -> List[StatementLine]:
    """Parses a bank statement CSV into structured credit/debit lines."""
    src = (csv_text or "").lstrip("\ufeff").strip()
    if not src:
        raise BadRequestError("Bank statement CSV is empty.")

    reader = csv.reader(io.StringIO(src))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if len(rows) < 2:
        raise BadRequestError("Bank statement CSV must include a header row and at least one transaction row.")
    if len(rows) - 1 > MAX_STATEMENT_ROWS:
        raise BadRequestError(f"Bank statement CSV exceeds maximum {MAX_STATEMENT_ROWS} rows.")

    col_map: Dict[str, int] = {}
    for idx, cell in enumerate(rows[0]):
        kind = _classify_header(cell)
        if kind and kind not in col_map:
            col_map[kind] = idx

    if "date" not in col_map or "narration" not in col_map or "credit" not in col_map:
        raise BadRequestError(
            "CSV header must include Date, Narration/Description, and Deposit/Credit columns."
        )

    lines: List[StatementLine] = []
    for row in rows[1:]:
        def get_col(k: str) -> str:
            i = col_map.get(k)
            return row[i].strip() if i is not None and i < len(row) else ""

        credit_amt = _parse_amount(get_col("credit"))
        debit_amt = _parse_amount(get_col("debit")) if "debit" in col_map else Decimal("0.00")
        if credit_amt is None or debit_amt is None:
            continue

        if credit_amt > Decimal("0.00"):
            direction = "CREDIT"
            amount = credit_amt
        elif debit_amt > Decimal("0.00"):
            direction = "DEBIT"
            amount = debit_amt
        else:
            continue

        narration = get_col("narration")
        ref_col = get_col("ref")
        refs = list(dict.fromkeys(_UTR_RE.findall(f"{ref_col} {narration}")))
        utr = refs[0] if len(refs) == 1 else None
        booked_on = _parse_date(get_col("value_date") or get_col("date"))

        lines.append(
            StatementLine(
                booked_on=booked_on,
                amount=amount,
                direction=direction,
                utr=utr,
                reference_count=len(refs),
                narration=narration[:255],
            )
        )
    return lines


class StatementReconciliationService:
    """Reconciles parsed bank statement credit lines against pending UPI payments."""

    def __init__(self, db: Session):
        self.db = db
        self.upi_service = UpiPaymentService(db)

    def reconcile_csv(
        self,
        property_id: uuid.UUID,
        csv_text: str,
        admin_user: Any,
    ) -> Dict[str, Any]:
        lines = parse_statement_csv(csv_text)
        pending_payments = list(
            self.db.scalars(
                sa.select(Payment).where(
                    Payment.property_id == property_id,
                    Payment.status.in_(("PENDING", "PENDING_VERIFICATION")),
                )
            ).all()
        )
        settled_payments = list(
            self.db.scalars(
                sa.select(Payment).where(
                    Payment.property_id == property_id,
                    Payment.status.in_(("PAID", "SUCCESS")),
                )
            ).all()
        )

        results: List[Dict[str, Any]] = []
        reconciled_count = 0
        conflict_count = 0
        unmatched_count = 0
        duplicate_count = 0
        ignored_count = 0

        for line in lines:
            if line.direction != "CREDIT":
                ignored_count += 1
                results.append(
                    {
                        "utr": line.utr,
                        "amount": float(line.amount),
                        "outcome": "IGNORED",
                        "reason": "DEBIT",
                    }
                )
                continue

            if not line.utr:
                conflict_count += 1
                reason = "AMBIGUOUS_REFERENCE" if line.reference_count > 1 else "MISSING_REFERENCE"
                results.append(
                    {
                        "utr": None,
                        "amount": float(line.amount),
                        "outcome": "CONFLICT",
                        "reason": reason,
                    }
                )
                continue

            # Idempotent check against already settled payments
            already = next(
                (
                    p
                    for p in settled_payments
                    if p.gateway_payment_id == line.utr or p.utr_number == line.utr
                ),
                None,
            )
            if already:
                duplicate_count += 1
                results.append(
                    {
                        "utr": line.utr,
                        "amount": float(line.amount),
                        "outcome": "DUPLICATE",
                        "reason": "ALREADY_RECONCILED",
                        "payment_id": str(already.id),
                    }
                )
                continue

            # Match against pending payments by submitted UTR or client-reported UPI txn ID
            candidates = []
            for p in pending_payments:
                meta = parse_upi_client_metadata(p.gateway_signature)
                if line.utr in (p.utr_number, meta.get("client_upi_txn_id")):
                    candidates.append(p)

            exact = [p for p in candidates if Decimal(str(p.amount)).quantize(Decimal("0.01")) == line.amount]
            mismatched = [p for p in candidates if Decimal(str(p.amount)).quantize(Decimal("0.01")) != line.amount]

            if len(exact) > 1 or mismatched:
                conflict_count += 1
                results.append(
                    {
                        "utr": line.utr,
                        "amount": float(line.amount),
                        "outcome": "CONFLICT",
                        "reason": "MULTIPLE_SESSIONS" if len(exact) > 1 else "AMOUNT_MISMATCH",
                    }
                )
                continue

            if len(exact) == 1:
                target = exact[0]
                target_id = target.id
                try:
                    settled_pay, receipt, newly_settled = self.upi_service.settle_trusted_payment(
                        payment_id=target.id,
                        bank_reference=line.utr,
                        admin_user=admin_user,
                        notes=f"Reconciled from bank statement CSV ({line.booked_on or 'date N/A'})",
                    )
                except ConflictError as exc:
                    # e.g. a cancelled or already paid bill. Earlier lines are already saved: report this one and go on.
                    self.db.rollback()
                    conflict_count += 1
                    results.append(
                        {
                            "utr": line.utr,
                            "amount": float(line.amount),
                            "outcome": "CONFLICT",
                            "reason": "NOT_SETTLED",
                            "detail": exc.message,
                            "payment_id": str(target_id),
                        }
                    )
                    continue
                pending_payments = [p for p in pending_payments if p.id != target_id]
                settled_payments.append(settled_pay)
                if newly_settled:
                    reconciled_count += 1
                results.append(
                    {
                        "utr": line.utr,
                        "amount": float(line.amount),
                        "outcome": "RECONCILED",
                        "payment_id": str(settled_pay.id),
                        "receipt_number": receipt.receipt_number if receipt else None,
                    }
                )
                continue

            unmatched_count += 1
            results.append(
                {
                    "utr": line.utr,
                    "amount": float(line.amount),
                    "outcome": "UNMATCHED",
                    "reason": "NO_MATCHING_PENDING_PAYMENT",
                }
            )

        return {
            "total_lines": len(lines),
            "reconciled": reconciled_count,
            "duplicates": duplicate_count,
            "conflicts": conflict_count,
            "unmatched": unmatched_count,
            "ignored": ignored_count,
            "lines": results,
        }

