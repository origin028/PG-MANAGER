# UPI Payment Integration Implementation Report

## 1. Existing Payment Architecture (Audit Summary)

Before our changes, the **PG Management System** (`D:\pg\PG-MANAGER`) already had:
- **Backend (`apps/api`)**: FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 18 (`pg_management_v2`).
  - `Payment`, `Invoice`, and `Receipt` models (`app/models/`).
  - `UpiPaymentService` (`app/services/upi_payment_service.py`) with NPCI `upi://pay` URI builder (`build_upi_uri`), idempotent payment initiation (`/payments/upi/initiate`), Android Intent callback recording (`/payments/upi/response`), return/cancel/status endpoints, admin settlement (`/payments/upi/{payment_id}/admin-settle`), reconciliation (`/payments/upi/{payment_id}/reconcile`), and HMAC-authenticated bank webhook (`/payments/upi/webhook/bank`).
  - Encrypted file storage (`FileService` in `app/services/file_service.py`) and PDF receipt generation (`/receipts/{receipt_id}/pdf`).
- **Mobile & Web Unified App (`apps/mobile`)**: Expo SDK 58 / React Native 0.88 / TypeScript serving Residents, Owners/Admins, and Kitchen staff.
  - Native Android UPI Intent module (`apps/mobile/modules/upi-intent`) and `apps/mobile/src/lib/upi.ts`.
  - Resident Rent screen (`apps/mobile/src/app/resident/pay.tsx`) with UPI app picker and receipt PDF download.
  - Admin verification screen (`apps/mobile/src/app/manage/confirm-payments.tsx`) with basic UTR entry and approve/reject actions.
- **Identified Gaps**:
  1. Merchant config pointed to an older VPA (`vyapar.178604511536@hdfcbank` / `SMART GROUP PG S`) instead of `9886699258-3@ybl` / `SMART GROUP PG'S`.
  2. `Payment` model lacked `utr_number`, `transaction_screenshot`, `verification_status`, `verified_by`, `verified_at`, `rejection_reason`, and `notes`.
  3. Residents could not submit a UTR or upload a payment screenshot (`submit-utr` / `upload-proof`), and admins could not view uploaded proof (`GET /payments/{payment_id}/proof`) or see payment dashboard stats (`GET /payments/admin/stats`).
  4. Resident Pay UI lacked Dynamic UPI QR code (`Scan & Pay`), `Copy UPI ID`, Paytm as a featured option, UTR submission form, and screenshot upload.
  5. Admin verification UI lacked summary stats, filter tabs, room number display, screenshot preview, and custom rejection reason input.

---

## 2. YouPI-PG Reference Analysis

`YouPI-PG.zip` was downloaded from Google Drive and inspected. Key architectural concepts adopted and adapted to FastAPI + PostgreSQL + React Native:
- **Dynamic Vector SVG QR + Direct UPI Deep-Linking**: Same backend-authoritative `upi://pay` URI rendered both as direct app intents (Google Pay, PhonePe, Paytm, Navi, BHIM, system chooser) and as a scannable SVG QR code.
- **Manual UPI Verification Authority**: Client-side UPI Intent callbacks, UTR submissions, and screenshots are treated strictly as claims (`PENDING_VERIFICATION` / `SUBMITTED`), never as proof of settlement. Invoices are updated only upon authoritative admin verification (`admin-settle` / `reconcile`) or HMAC-verified bank webhook (`/payments/upi/webhook/bank`).
- **Idempotency & Auditability**: Idempotency keys per invoice attempt, duplicate UTR blocking across payments, and full audit logging of submissions, approvals, and rejections.

---

## 3. Files Created and Modified

### Backend (`apps/api`)
- **Modified**: `apps/api/.env` and `apps/api/.env.example` — Configured `UPI_PAYEE_VPA=9886699258-3@ybl`, `UPI_PAYEE_NAME=SMART GROUP PG'S`, `UPI_MERCHANT_VPA=9886699258-3@ybl`, `UPI_MERCHANT_NAME=SMART GROUP PG'S`.
- **Modified**: `apps/api/app/core/config.py` — Updated default `UPI_PAYEE_VPA`, `UPI_PAYEE_NAME`, `UPI_MERCHANT_VPA`, `UPI_MERCHANT_NAME`.
- **Modified**: `apps/api/app/models/payment.py` — Added `utr_number`, `transaction_screenshot`, `verification_status`, `verified_by`, `verified_at`, `rejection_reason`, `notes`.
- **Created**: `apps/api/migrations/versions/0009_payment_upi_verification_fields.py` — Additive Alembic migration (`0008 -> 0009`) adding columns, indexes, and foreign key `fk_payments_verified_by_users`.
- **Modified**: `apps/api/app/schemas/payment.py` — Extended `PaymentSummary` and `UpiPaymentStatusRead`; added `UpiSubmitUtrRequest` and `PaymentAdminStatsRead`.
- **Modified**: `apps/api/app/schemas/resident_mobile.py` — Extended `ResidentPaymentHistoryItem` with `utr_number`, `verification_status`, `has_screenshot`, `rejection_reason`.
- **Modified**: `apps/api/app/services/upi_payment_service.py` — Added `submit_utr()` and `attach_proof()`; updated `settle_trusted_payment()` and `reject_pending_payment()` to persist `verification_status`, `verified_by`, `verified_at`, `rejection_reason`, and rejection notifications.
- **Modified**: `apps/api/app/services/resident_mobile_service.py` — Populated new verification fields in `get_payments()`.
- **Modified**: `apps/api/app/api/v1/endpoints/payments.py` — Added `POST /payments/upi/{payment_id}/submit-utr`, `POST /payments/upi/{payment_id}/upload-proof`, `GET /payments/{payment_id}/proof`, `GET /payments/admin/stats`; enriched `_enrich_payment_summaries()` and `_build_upi_status_read()`.
- **Created**: `apps/api/tests/test_upi_verification_workflow.py` — End-to-end tests for the new verification workflow.

### Mobile / Web App (`apps/mobile`)
- **Modified**: `apps/mobile/src/lib/upi.ts` — Removed hardcoded VPA fallback, promoted Paytm to featured alongside Google Pay and PhonePe, and added `copyUpiValue()`.
- **Modified**: `apps/mobile/src/app/resident/pay.tsx` — Added resident name & bill breakdown, `Copy UPI ID`, `Scan & Pay` Dynamic QR code (`react-native-qrcode-svg`), UTR submission form, screenshot upload (`pickImage` + `appendFile`), and rejection reason display in history/receipts.
- **Modified**: `apps/mobile/src/app/manage/confirm-payments.tsx` — Added admin payment stats cards, status filter tabs (`Pending`, `All`, `Paid`, `Rejected`), room number & UTR display, payment detail sheet with authenticated screenshot viewer, UTR pre-fill, and rejection reason input.

---

## 4. Database Changes

Migration `0009_payment_upi_verification_fields.py` (`0008 -> 0009`) applied cleanly to PostgreSQL (`pg_management_v2`):
- `payments.utr_number` (`VARCHAR(100)`, indexed)
- `payments.transaction_screenshot` (`VARCHAR(512)`)
- `payments.verification_status` (`VARCHAR(50)`, default `'PENDING'`, indexed)
- `payments.verified_by` (`UUID`, FK to `users.id` `ON DELETE SET NULL`, indexed)
- `payments.verified_at` (`TIMESTAMPTZ`)
- `payments.rejection_reason` (`TEXT`)
- `payments.notes` (`TEXT`)

---

## 5. API Endpoints

All endpoints are mounted under `/api/v1/payments`:

| Method | Path | Auth / Role | Purpose |
|---|---|---|---|
| `GET` | `/upi/config` | Authenticated user | Returns merchant VPA (`9886699258-3@ybl`), merchant name (`SMART GROUP PG'S`), currency (`INR`), and supported UPI apps. |
| `POST` | `/upi/initiate` | `RESIDENT` (active) | Computes exact outstanding balance from DB, creates idempotent `Payment`, returns `upi://pay` URI and app-specific URIs. |
| `POST` | `/upi/response` | `RESIDENT` (owner) | Records Android UPI Intent callback; keeps payment in `PENDING_VERIFICATION` on claimed success. |
| `POST` | `/upi/{payment_id}/return` | `RESIDENT` (owner) | Records return from external UPI app; keeps payment in `PENDING_VERIFICATION`. |
| `POST` | `/upi/{payment_id}/submit-utr` | `RESIDENT` (owner) | Submits UTR/reference number (`verification_status=SUBMITTED`), blocks duplicate UTRs. |
| `POST` | `/upi/{payment_id}/upload-proof` | `RESIDENT` (owner) | Validates (size <= 5MB, JPEG/PNG/PDF magic bytes) and encrypts screenshot at rest. |
| `GET` | `/{payment_id}/proof` | Owning `RESIDENT` or Property Admin | Decrypts and serves uploaded payment screenshot. |
| `POST` | `/upi/{payment_id}/cancel` | `RESIDENT` (owner) | Cancels pending attempt. |
| `GET` | `/upi/{payment_id}/status` | Owning `RESIDENT` or Property Admin | Returns current payment, verification, and receipt status. |
| `POST` | `/upi/{payment_id}/admin-settle` | `SUPER_ADMIN`, `PROPERTY_MANAGER` | Verifies bank UTR, atomically updates invoice `paid_amount` & `status` (including partial payments), issues immutable `Receipt`. |
| `POST` | `/upi/{payment_id}/reconcile` | `SUPER_ADMIN`, `PROPERTY_MANAGER` | Approves with bank UTR or rejects with `notes` (`verification_status=REJECTED`, `rejection_reason` stored, resident notified). |
| `GET` | `/admin/stats` | `SUPER_ADMIN`, `PROPERTY_MANAGER`, `STAFF` | Returns `total_payments`, `successful_payments`, `pending_verification`, `rejected_payments`, `total_collected_rent`, `monthly_collection`. |
| `POST` | `/upi/webhook/bank` | HMAC `X-Bank-Signature` | Automated bank credit settlement with replay protection (`ProcessedWebhookEvent`), amount & currency validation. |

---

## 6. Payment Verification Mechanism

1. **Path A — Manual UPI Verification (Default)**:
   - Resident pays via Google Pay, PhonePe, Paytm, other UPI app, or Dynamic QR (`9886699258-3@ybl`).
   - Resident submits their UTR number and/or uploads a payment screenshot.
   - Backend stores the submission as `PENDING_VERIFICATION` (`verification_status=SUBMITTED`); the invoice remains `PENDING` / `PARTIALLY_PAID`.
   - Admin reviews the UTR and decrypted screenshot in the Admin App, checks their bank statement, and either **Approves** (atomically updating invoice balance/status and issuing a PDF receipt) or **Rejects** with a reason.
2. **Path B — Automatic Bank Webhook Verification**:
   - `POST /api/v1/payments/upi/webhook/bank` validates `X-Bank-Signature` (HMAC-SHA256 against `UPI_BANK_WEBHOOK_SECRET`), checks `ProcessedWebhookEvent` for replay prevention, validates exact `amount` and `INR` currency, and atomically settles the payment.

---

## 7. Testing Results

- **Backend (`pytest`)**:
  - Command: `python -m pytest tests/test_upi_rent_payments.py tests/test_direct_upi_intent.py tests/test_upi_verification_workflow.py -v -p no:warnings`
  - Result: **29 passed, 0 failed** (covers initiation, server-side amount calculation, partial payments, cross-resident isolation, return/cancel/failure handling, UTR submission, duplicate UTR rejection, magic-byte upload validation, proof access control, admin approval/rejection, invoice sync, receipt generation, webhook HMAC & replay protection, and admin stats).
- **Mobile (`apps/mobile`)**:
  - `npm run typecheck` (`tsc --noEmit`): **Passed (0 errors)**.
  - `npx eslint src/app/resident/pay.tsx src/app/manage/confirm-payments.tsx src/lib/upi.ts`: **Passed (0 errors, 0 warnings)**.

---

## 8. Setup & Execution Instructions

1. **Database Migration**:
   ```powershell
   cd D:\pg\PG-MANAGER\apps\api
   .\.venv\Scripts\alembic.exe upgrade head
   ```
2. **Start FastAPI Backend**:
   ```powershell
   cd D:\pg\PG-MANAGER\apps\api
   .\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
   ```
3. **Start Expo Mobile / Web App**:
   ```powershell
   cd D:\pg\PG-MANAGER\apps\mobile
   npx expo start
   ```

---

## 9. Remaining Limitations

- **Automatic Bank Verification**: No live bank/aggregator API credentials (`UPI_BANK_WEBHOOK_SECRET`, `UPI_BANK_API_KEY`) are configured in `.env`; therefore, Path A (Manual Admin Verification) is active until bank webhook credentials are provisioned.
- **Native Device Testing**: Android UPI Intent deep-linking (`com.google.android.apps.nbu.paisa.user`, `com.phonepe.app`, `net.one97.paytm`) requires an Android EAS dev/production build with the custom `upi-intent` native module; Expo Go falls back to `Linking.openURL`.
- **Full Non-UPI Test Suite & Expo Export**: Only the UPI payment test suites (29 tests) and TypeScript/ESLint checks on the mobile app were executed in this session.

