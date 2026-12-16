# Backend-Only Payment Integration Report (YouPI-PG → PG-MANAGER)

## 1. Strict Frontend Protection Verification

- **Frontend Status**: **100% Unchanged**.
- Verified via `git -c safe.directory=D:/pg/PG-MANAGER status --short apps/mobile/` (empty output — zero modified or untracked files in `apps/mobile/`, `apps/web/`, `apps/checkout-web/`, `apps/admin/`, or `apps/resident/`).
- Verified `npm run typecheck` (`tsc --noEmit`) in `apps/mobile/` passes with exit code `0`.

---

## 2. YouPI-PG Backend Analysis (`YouPI-PG.zip`)

Inspected `apps/payment-api/src/routes/*.js`, `packages/core/src/*.js`, and `packages/db/src/*.js` from `YouPI-PG.zip`:
- **Framework**: Node.js HTTP server (`apps/payment-api`) + SQLite WAL (`packages/db`).
- **Key Payment Mechanisms**:
  1. **Manual UPI / UTR Review (`MANUAL_REVIEW`)**: Customer submits a UTR claim; transaction remains pending until an authenticated admin verifies the receiving bank account and approves or rejects with a reason.
  2. **Deterministic Bank Statement CSV Reconciliation (`statement-parser.js`, `statement-reconciliation.js`)**: Parses operator-exported bank statement CSVs (Date, Narration, Deposit/Credit, Withdrawal/Debit, Chq./Ref.No.), extracts 12-digit UTRs, matches `CREDIT` lines 1-to-1 against pending sessions with exact INR amount, flags mismatches/ambiguity as `CONFLICT`, ignores debits, and prevents duplicate reconciliation.
  3. **Authoritative State Machine (`state-machine.js`)**: Never marks a payment settled from client callbacks, UTR claims, or screenshots alone.
  4. **Signed Webhooks & Replay Protection**: HMAC signature verification and idempotency.

---

## 3. What Was Reused & Adapted into PG-MANAGER

### Reused / Adapted from YouPI-PG
- **Bank Statement CSV Reconciliation Engine**: Ported `statement-parser.js` and `statement-reconciliation.js` into [statement_reconciliation_service.py](file:///D:/pg/PG-MANAGER/apps/api/app/services/statement_reconciliation_service.py) and exposed at `POST /api/v1/payments/upi/reconcile/statement`.
- **Manual UPI Verification & Proof Tracking**: Added `utr_number`, `transaction_screenshot`, `verification_status` (`PENDING`, `SUBMITTED`, `VERIFIED`, `REJECTED`), `verified_by`, `verified_at`, `rejection_reason`, and `notes` to [payment.py](file:///D:/pg/PG-MANAGER/apps/api/app/models/payment.py).
- **UTR Submission & Encrypted Proof Upload**: Added `submit_utr()` and `attach_proof()` in [upi_payment_service.py](file:///D:/pg/PG-MANAGER/apps/api/app/services/upi_payment_service.py) with duplicate UTR prevention, magic-byte validation, and AES/Fernet encryption at rest via `FileService`.
- **Admin Payment Statistics**: Added `GET /api/v1/payments/admin/stats` for real-time collection and verification counts.

---

## 4. Modified & Created Backend Files

| File | Change |
|---|---|
| `apps/api/.env`, `apps/api/.env.example`, `apps/api/app/core/config.py` | Configured merchant VPA `9886699258-3@ybl` and name `SMART GROUP PG'S` |
| `apps/api/app/models/payment.py` | Added verification, UTR, screenshot, auditor, and rejection fields |
| `apps/api/migrations/versions/0009_payment_upi_verification_fields.py` | Additive Alembic migration (`0008 -> 0009`) |
| `apps/api/app/schemas/payment.py` | Extended `PaymentSummary`, `UpiPaymentStatusRead`; added `UpiSubmitUtrRequest`, `PaymentAdminStatsRead`, `StatementReconcileRequest`, `StatementReconcileRead` |
| `apps/api/app/schemas/resident_mobile.py` | Extended `ResidentPaymentHistoryItem` with optional verification fields |
| `apps/api/app/services/upi_payment_service.py` | Added `submit_utr()`, `attach_proof()`; updated `settle_trusted_payment()` and `reject_pending_payment()` |
| `apps/api/app/services/statement_reconciliation_service.py` | Ported YouPI-PG CSV statement parser & deterministic reconciliation service |
| `apps/api/app/services/resident_mobile_service.py` | Populated new optional verification fields in `get_payments()` |
| `apps/api/app/api/v1/endpoints/payments.py` | Added `/upi/{id}/submit-utr`, `/upi/{id}/upload-proof`, `/{id}/proof`, `/admin/stats`, `/upi/reconcile/statement` |
| `apps/api/tests/test_upi_verification_workflow.py` | Added integration tests for UTR, proof upload, stats, and CSV reconciliation |

---

## 5. Database Changes

Alembic migration `0009_payment_upi_verification_fields.py` (`0008 -> 0009`) applied cleanly to PostgreSQL (`pg_management_v2`) without modifying or deleting existing records:
- `payments.utr_number` (`VARCHAR(100)`, indexed)
- `payments.transaction_screenshot` (`VARCHAR(512)`)
- `payments.verification_status` (`VARCHAR(50)`, default `'PENDING'`, indexed)
- `payments.verified_by` (`UUID`, FK -> `users.id` `ON DELETE SET NULL`, indexed)
- `payments.verified_at` (`TIMESTAMPTZ`)
- `payments.rejection_reason` (`TEXT`)
- `payments.notes` (`TEXT`)

---

## 6. Supported Payment Methods & Verification

- **Supported Methods**: Direct UPI Intent (Google Pay, PhonePe, Paytm, Navi, BHIM, generic `upi://pay`), Manual UPI / UTR + Screenshot submission, Bank Statement CSV Reconciliation, Razorpay (when configured), and Offline Cash/Bank Transfer collection.
- **Verification Security**:
  - Client-side UPI Intent callbacks, UTR submissions, and screenshots never mark a payment `PAID` or settle an invoice; they remain `PENDING_VERIFICATION`.
  - Settlement happens **only** via:
    1. Authenticated Admin/Property Manager approval (`/upi/{id}/admin-settle` or `/upi/{id}/reconcile`),
    2. Operator Bank Statement CSV Reconciliation (`/upi/reconcile/statement`) matching exact INR amount and 12-digit UTR, or
    3. HMAC-SHA256 verified bank webhook (`/upi/webhook/bank`) with replay protection (`ProcessedWebhookEvent`).

---

## 7. Frontend API Compatibility

All existing endpoints used by the untouched `apps/mobile` frontend (`pay.tsx`, `confirm-payments.tsx`, `money.tsx`) remain 100% compatible:
- `GET /api/v1/resident/invoices`
- `GET /api/v1/resident/payments`
- `POST /api/v1/payments/upi/initiate`
- `POST /api/v1/payments/upi/response`
- `POST /api/v1/payments/upi/{payment_id}/return`
- `POST /api/v1/payments/upi/{payment_id}/cancel`
- `GET /api/v1/payments?property_id=...&page_size=100`
- `GET /api/v1/payments/history`
- `POST /api/v1/payments/collect`
- `POST /api/v1/payments/upi/{payment_id}/admin-settle`
- `POST /api/v1/payments/upi/{payment_id}/reconcile`
- `GET /api/v1/receipts/{receipt_id}/pdf`

All newly added response fields are optional with defaults so existing frontend TypeScript types and parsers continue working without modification.

---

## 8. Backend Test Results

Ran `pytest` across all 5 payment test suites:
```powershell
python -m pytest tests/test_upi_rent_payments.py tests/test_direct_upi_intent.py tests/test_upi_verification_workflow.py tests/test_payments.py tests/test_payment_webhooks.py -v -p no:warnings
```
- **Result**: **42 passed, 0 failed** in 32.19s.

---

## 9. Remaining Blockers / Notes

- **Live Bank Webhook / Aggregator Credentials**: `UPI_BANK_WEBHOOK_SECRET` and `RAZORPAY_*` are unset in `apps/api/.env`, so automatic bank webhook settlement is inactive until credentials are configured; manual admin verification and bank statement CSV reconciliation are active immediately.

