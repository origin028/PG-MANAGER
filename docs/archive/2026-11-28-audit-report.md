# PG-MANAGER Deep Technical Audit Report

**Repository:** `PG-MANAGER` (`Origin Living`)  
**Audited Branch / Commit:** `rebuild/backend-hardening` (`193a395`)  
**Audit Date:** 2026-11-28

---

## Executive Summary

1. **Why Firebase isn't connected and demo data is still active:** GCP/Firebase project `originpg` (`637745031154`) has **billing disabled** (`billingEnabled: false`), and Cloud Run, Cloud SQL, Secret Manager, Artifact Registry, Cloud Build, and Cloud Scheduler APIs are all disabled with `0` GCS buckets provisioned. [`infra/firebase/deploy.sh`](../infra/firebase/deploy.sh) has never run, [`.github/workflows/deploy-api.yml`](../.github/workflows/deploy-api.yml) stays skipped without GCP Workload Identity variables, and [`apps/mobile`](../apps/mobile) remains on `EXPO_PUBLIC_DEMO=1` ([`data.json`](../apps/mobile/src/demo/data.json)).
2. **Backend security & auth gaps:** Critical authentication bypasses (`admin/login/verify`, `admin/register/verify`), cross-tenant IDORs (`properties`, `invoices`, `food_menus`, `notices`, `staff`, `rooms`/`beds`, `complaints`, `leads`), registered PG owners locked out as `PROPERTY_MANAGER`, and payment verification / bank webhook fallbacks (`except Exception: is_captured = True`, missing bank status validation).
3. **Runtime crashes & silent data loss:** `GET /residents?search=...` crashes with `AttributeError`; `NotificationService.dispatch()` calls after `db.commit()` silently roll back; `AuditLog` entries omit `company_id` in 14 modules; `Complaint.resolved_at` and `Resident.verified_at`/`verified_by_id` are not DB columns; `checkout_resident` deducts dues from deposit without settling `Invoice` rows; `"PAID"` vs `"SUCCESS"` payment status divergence breaks resident dashboard history; missing `tzdata` threatens `ZoneInfo("Asia/Kolkata")` inside Docker/Cloud Run.
4. **Frontend, deployment & contract drift:** `apps/mobile` has UPI retry `IntegrityError` (`upi-${invoice.id}`), missing iOS/Android `upi://` manifest queries, biometric lock bypassed on `/manage/*` and `/approve/[id]`, `"BOOKED"` vs `"CONVERTED"` leads mismatch, and missing fields in `confirm-payments.tsx`/`complaints.tsx`. `apps/web` fails isolated Vercel installs because of unused `@pg/api-client`, `apps/checkout-web` points to a dead Render URL and lacks Razorpay verification/polling, and `docs/openapi.json` is missing 17 live endpoints.

---

## 1. Baseline Verification Results (Observed During Audit)

| Surface | Check / Command | Outcome | Notes |
|---|---|---|---|
| **API (`apps/api`)** | `ruff check app tests` | **Passed** | `pyproject.toml` limits rules to bug subset (`E9,F63,F7,F82,F811,F5,F6,B006`); unused imports (`F401`) exist across models/integrations/scripts |
| **API (`apps/api`)** | `pytest -q -p no:warnings` (`pg_management_test` + SQLite fixture) | **434 passed, 8 skipped** | CI (`ci.yml`) also omits `TEST_DATABASE_URL`, skipping the 8 PostgreSQL concurrency tests by default |
| **API (`apps/api`)** | `TEST_DATABASE_URL=... pytest tests/test_postgres*.py` | **8 passed** | Verified against disposable local PostgreSQL DB |
| **API (`apps/api`)** | `pip-audit -r requirements.txt` | **Passed** | `No known vulnerabilities found` |
| **OpenAPI / Client** | `app.openapi()` vs `docs/openapi.json` | **Drifted** | Live API has **151 paths**; `docs/openapi.json` has **134 paths** (17 missing) |
| **Mobile (`apps/mobile`)** | `npm run typecheck`, `npm run lint`, `expo export -p web` | **Passed** | Static types/lint/web bundle build succeed; runtime/contract bugs detailed below |
| **Web (`apps/web`)** | `npm run lint -w @pg/web`, `npm run build -w @pg/web` | **Passed (monorepo)** | Fails when Vercel installs with Root Directory `apps/web` due to `@pg/api-client` workspace dependency |
| **Checkout (`apps/checkout-web`)** | `npm test` (Vitest), `npm run build` | **Passed** | 8/8 unit tests pass; `vite build` does not run `tsc` |
| **Shared Client (`packages/api-client`)** | `npx tsc --noEmit` | **Passed** | Unused anywhere; types generated from stale `docs/openapi.json` |
| **Legacy Flutter (`apps/admin`, `apps/resident`)** | `flutter` CLI | **Not run** | `flutter` not installed locally; superseded by `apps/mobile` and excluded from CI |

---

## 2. Firebase / GCP Deployment & Demo Mode Diagnosis

### 2.1 GCP / Firebase Project State (`originpg`)
- **Project:** `originpg` (Project Number `637745031154`, active `gcloud` account `origin.workin@gmail.com`).
- **Billing:** `billingEnabled: false` (`billingAccountName: ''`). Blaze upgrade documented in [`docs/DEPLOY.md`](./DEPLOY.md#L9) has not been completed.
- **Services & Resources:**
  - `run.googleapis.com` (Cloud Run), `sqladmin.googleapis.com` (Cloud SQL), `secretmanager.googleapis.com`, `artifactregistry.googleapis.com`, `cloudbuild.googleapis.com`, and `cloudscheduler.googleapis.com` are **not enabled**.
  - `gcloud storage buckets list --project=originpg` returned **0 items**.
  - Note: Despite living under `infra/firebase/`, [`deploy.sh`](../infra/firebase/deploy.sh) deploys to **Cloud Run + Cloud SQL (or `EXTERNAL_DATABASE_URL`) + GCS + Secret Manager + Cloud Scheduler**—it does not use Firestore, Firebase Auth, or Firebase Hosting.

### 2.2 Vercel & Frontend Environment Wiring
- [`apps/mobile/.vercel/project.json`](../apps/mobile/.vercel/project.json) links `origin-living-app` (`prj_cmX8GQLtOBry3jAaZGgBGiBnhG5t`, `team_Y1FoI4PoFcDovE1bnNniUsrb`), which cannot be accessed from the currently authenticated Vercel CLI account (`visionprintt-1339s-projects`).
- **Silent localhost fallbacks in builds:**
  - [`apps/mobile/src/lib/api.ts`](../apps/mobile/src/lib/api.ts#L10-L12): defaults `API_URL` to `"http://localhost:8000"` and `APP_URL` to `"http://localhost:8081"` (on native iOS/Android where `window.location?.origin` is absent, join QR codes in [`manage/join-qr.tsx`](../apps/mobile/src/app/manage/join-qr.tsx) encode `http://localhost:8081/join?...` if `EXPO_PUBLIC_APP_URL` isn't set).
  - [`apps/web/src/lib/config.ts`](../apps/web/src/lib/config.ts#L2-L5): defaults `API_URL` to `"http://localhost:8000"` (without stripping trailing slash) and `APP_URL` to `"http://localhost:8081"`.
- **Demo Mode (`apps/mobile/src/demo/`):**
  - Enabled whenever `EXPO_PUBLIC_DEMO=1` ([`src/demo/index.ts`](../apps/mobile/src/demo/index.ts#L16)). [`eas.json`](../apps/mobile/eas.json) only sets it on the `demo` profile.
  - [`src/demo/README.md`](../apps/mobile/src/demo/README.md#L28-L30) omits `owner-login.tsx` and `resident-login.tsx` from its prose removal list (though both carry `DEMO-MODE` markers).
  - Known demo-mode defects:
    - [`api.ts`](../apps/mobile/src/lib/api.ts#L73) does not pass `rest.body` (`FormData`) to `demoApi(...)`, dropping photo/KYC payloads on `join.tsx`, `complete-kyc.tsx`, `new-complaint.tsx`, and `menu-editor.tsx`.
    - [`owner.ts`](../apps/mobile/src/lib/owner.ts#L40) returns `DEMO_IMAGE` unconditionally in demo mode, showing fake KYC docs even for residents with `kyc_submitted: false`.
    - [`demo/index.ts`](../apps/mobile/src/demo/index.ts#L171) returns flat `resident_name: "Demo Resident"` for `/kitchen/scan`, whereas [`kitchen/index.tsx`](../apps/mobile/src/app/kitchen/index.tsx) expects `resident: { name, room, bed }`.
    - `DROP_FROM_LIST["admin-settle"]` ([`demo/index.ts`](../apps/mobile/src/demo/index.ts#L80)) targets `/payments/upi/pending` instead of `/payments`.
    - `POST /rooms` has no `/rooms` key in `data.json`, so created rooms disappear; `PUT /kitchen/settings`, `POST /kitchen/staff`, `PATCH /settings/company`, `POST /notifications/read-all`, and `POST /leads/{id}/convert` do not persist/map properly; `create()` defaults new complaints to `status: "ACTIVE"` instead of `"PENDING"`; query-key fallback returns mismatched PG/status data when exact query string isn't recorded.

---

## 3. Backend (`apps/api`) Security, Auth & RBAC Bugs

### 3.1 Authentication & Privilege Escalation
- **Passwordless Admin Login/Verify Backdoor ([`endpoints/auth.py`](../apps/api/app/api/v1/endpoints/auth.py#L1125-L1322)):**
  - `POST /api/v1/auth/admin/login/verify` (`L1263-L1322`) and `POST /api/v1/auth/admin/register/verify` (`L1125-L1192`) accept **only** `email` + the single platform-wide `ADMIN_REGISTRATION_SUPER_KEY` (shared across all PG owners who register) with no password or per-user login OTP check. Any owner with that shared key can obtain tokens for any other company's `SUPER_ADMIN`/`PROPERTY_MANAGER`/`STAFF`/`KITCHEN` account.
  - `admin_register_verify` flips `user.is_verified = True` and `approval_status = "APPROVED"` without checking `user.is_active`, and `AuthService.issue_tokens_for_admin` ([`auth_service.py`](../apps/api/app/services/auth_service.py)) also lacks an `is_active` check.
- **Registered Owner Role Mismatch ([`endpoints/auth.py`](../apps/api/app/api/v1/endpoints/auth.py#L1066-L1077)):**
  - `POST /api/v1/auth/admin/register` assigns newly registered PG owners the role `PROPERTY_MANAGER` (falling back to `SUPER_ADMIN` only if `PROPERTY_MANAGER` is absent).
  - Multiple owner-level routes exclude `PROPERTY_MANAGER` and check only `SUPER_ADMIN` (or non-existent `"OWNER"`/`"ADMIN"`): [`settings.py`](../apps/api/app/api/v1/endpoints/settings.py#L61) (`PATCH /settings/company`, `GET /settings/subscription`, `GET/POST /settings/license*`), [`properties.py`](../apps/api/app/api/v1/endpoints/properties.py#L171) (`DELETE /properties/{id}`, `POST /properties/{id}/access`), [`staff.py`](../apps/api/app/api/v1/endpoints/staff.py#L288) (`DELETE /staff/{id}`), [`expenses.py`](../apps/api/app/api/v1/endpoints/expenses.py) (`DELETE /expenses/{id}`), [`leads.py`](../apps/api/app/api/v1/endpoints/leads.py) (`DELETE /leads/{id}`), [`users.py`](../apps/api/app/api/v1/endpoints/users.py) (`PATCH /users/{id}/email`), and [`audit_logs.py`](../apps/api/app/api/v1/endpoints/audit_logs.py#L22).
- **Pending/Notice Resident Auth Gaps:**
  - `AuthService.login` and `OTPService.request_password_change_otp` do not reject `PENDING_APPROVAL`/`REJECTED` residents, letting pending applicants reset passwords and log in before failing with 403 on `get_current_active_resident` ([`dependencies.py`](../apps/api/app/dependencies.py#L165-L193)).
  - `get_current_active_resident` (`dependencies.py:190`) and [`meal_service.py`](../apps/api/app/services/meal_service.py#L113) reject `resident.status != "ACTIVE"`, blocking `"NOTICE_PERIOD"` residents from dashboard, invoices, payments, complaints, and meal passes while still living in the PG.
- **Unauthenticated KYC Path Injection ([`endpoints/auth.py`](../apps/api/app/api/v1/endpoints/auth.py#L565-L578)):**
  - The JSON path of `/resident/register/otp/request` accepts client-supplied `aadhaar_front_path`, `passport_path`, `resident_selfie_path`, etc., while [`file_service.py`](../apps/api/app/services/file_service.py#L123) authorizes downloads by `STORED_KEY` regex alone without binding keys to a specific resident/company.

### 3.2 Cross-Tenant IDORs & Missing Property Scope
- **Property Deactivation & Access Assignment ([`endpoints/properties.py`](../apps/api/app/api/v1/endpoints/properties.py#L168-L236)):** `deactivate_property` and `assign_property_access` never check `prop.company_id == current_user.company_id` or `target_user.company_id == current_user.company_id`.
- **Invoices Listing ([`endpoints/invoices.py`](../apps/api/app/api/v1/endpoints/invoices.py#L231-L280)):** `GET /api/v1/invoices` uses `get_current_user` with no `require_roles(...)`. Any resident (including `PENDING_APPROVAL`) passes `verify_property_access` for their PG and can read **every resident's** invoices, names, mobile numbers, and room numbers.
- **Food Menus & Notices ([`endpoints/food_menus.py`](../apps/api/app/api/v1/endpoints/food_menus.py#L103-L158), [`endpoints/notices.py`](../apps/api/app/api/v1/endpoints/notices.py#L101-L148)):** Both explicitly skip `verify_property_access` when `current_user.role.name == "RESIDENT"`, allowing cross-tenant reads by `property_id` or item UUID.
- **Staff Creation & Scoping ([`endpoints/staff.py`](../apps/api/app/api/v1/endpoints/staff.py#L35-L41), `L160`, `L199`, `L296`):**
  - `POST /staff` without `property_id` picks `sa.select(Company)` (the first company row in PostgreSQL) instead of `current_user.company_id`. Same fallback exists in [`models/staff.py`](../apps/api/app/models/staff.py).
  - `GET`/`PATCH`/`DELETE /staff/{staff_id}` only call `verify_property_access` `if staff.property_id:`, leaving company-wide staff (`property_id=None`) exposed across tenants.
- **Rooms & Beds Resident Privacy Leak ([`endpoints/rooms.py`](../apps/api/app/api/v1/endpoints/rooms.py#L200-L280), `L362`; [`endpoints/beds.py`](../apps/api/app/api/v1/endpoints/beds.py#L221-L244)):** `GET /rooms/floor-wise`, `GET /rooms/{room_id}`, `GET /rooms/property/{id}/floors`, `GET /beds/rooms/{room_id}/beds` (bypasses `require_roles`), and `GET /beds/{bed_id}` use `get_current_user`, exposing all room rents and co-residents' names/IDs (`resident_name`) to any resident.
- **Complaints, Leads, Residents, Finance Report Scoping:**
  - [`endpoints/complaints.py`](../apps/api/app/api/v1/endpoints/complaints.py#L155-L204): assigns `Staff` by UUID without checking `staff.company_id == current_user.company_id` or `staff.property_id == complaint.property_id`.
  - [`endpoints/leads.py`](../apps/api/app/api/v1/endpoints/leads.py#L333-L384): `convert_lead` queries `User.phone == clean_phone` without `company_id` filter and assigns `bed_id` onto `Resident` even if `bed` does not exist, belongs to another company/property, or is not `AVAILABLE`.
  - [`endpoints/residents.py`](../apps/api/app/api/v1/endpoints/residents.py): `PATCH /residents/{id}` allows updating `room_id` without verifying ownership against `resident.property_id`, and iterates `setattr(resident, f, v)` over payload fields.
  - [`endpoints/reports.py`](../apps/api/app/api/v1/endpoints/reports.py#L505): `GET /reports/finance` passes `None` to `scope_for()` when `property_id` is omitted, bypassing `accessible_property_ids()` for restricted managers.
  - [`dependencies.py`](../apps/api/app/dependencies.py#L138-L162) & [`property_repository.py`](../apps/api/app/repositories/property_repository.py): `PROPERTY_MANAGER`/`STAFF` with zero `UserPropertyAccess` rows gain access to all company properties; creating one property in `properties.py` adds a single row and silently revokes access to earlier properties. `announcements.py` leaves `STAFF` unscoped. `users.py` allows `PROPERTY_MANAGER` to inspect any user in `company_id`.

### 3.3 Payment Security & Verification Bugs
- **Razorpay Verification Fallback ([`endpoints/payments.py`](../apps/api/app/api/v1/endpoints/payments.py#L480-L493)):** `POST /api/v1/payments/verify` accepts `"authorized"` (not yet captured) and executes `except Exception: is_captured = True`, settling invoices whenever `rzp_client.payment.fetch()` fails for any network/API error.
- **Direct Bank UPI Webhook ([`endpoints/payments.py`](../apps/api/app/api/v1/endpoints/payments.py#L1011-L1133)):**
  - Accepts plain static `UPI_BANK_WEBHOOK_SECRET` in `X-Bank-Signature` (`L1045`) alongside HMAC.
  - **Never checks payment status** in the webhook payload—`FAILED`/`PENDING`/`REVERSED` notifications settle invoices as paid.
  - Skips amount check when `amount`/`am` is omitted (`L1081`) and fabricates `f"BANK-{txn_ref}"` if UTR/RRN is omitted (`L1059`).
  - Records `ProcessedWebhookEvent` *after* `UpiPaymentService.settle_trusted_payment()` commits (`L1103-L1118`), creating a concurrent-delivery race (`IntegrityError` 500).

### 3.4 Injection, Hardening & Rate-Limit Bugs
- **CSV Formula Injection:** `reports.py` writes resident/property/room values into CSV responses without neutralizing leading `=`, `+`, `-`, `@`.
- **Email HTML Injection:** `email_service.py` interpolates user/property strings directly into HTML emails without `html.escape()`.
- **Log Injection & In-Process Rate Limiter ([`core/rate_limit.py`](../apps/api/app/core/rate_limit.py), [`core/http.py`](../apps/api/app/core/http.py)):**
  - `TRUSTED_PROXY_IPS` / `trusted_proxies` in [`config.py`](../apps/api/app/core/config.py#L103) is unused; `client_ip()` reads only `request.client.host`.
  - `_hits` and `_failures` in `rate_limit.py` grow unboundedly with no key eviction.
  - `AuthService.authenticate_user` keys lockout by raw `identifier` (5 failed email attempts + 5 failed phone attempts bypass lockout).
  - `settings.py:199` and `residents.py:347` call `hit()` directly (ignoring `RATE_LIMIT_ENABLED`) and raise `400` instead of `429`. `AUTH_LIMITS` omits `/change-password` and `/logout`.
  - `http.py` logs untrusted `X-Request-ID` headers without stripping `\r`/`\n`.
- **Production Config Validation Gaps ([`core/config.py`](../apps/api/app/core/config.py#L80-L89), `L173-L203`):**
  - Hardcodes default business VPA `"9886699258-3@ybl"` / `"SMART GROUP PG'S"` / `"Bank of Baroda"`.
  - Does not enforce `GCS_BUCKET` when `STORAGE_BACKEND=gcs`, `RAZORPAY_*` secrets, `ATTENDANCE_DEVICE_KEY`, or `LICENSE_PUBLIC_KEY` when `LICENSE_ENFORCED=True` at production startup.
  - `GET /api/v1/health/ready` ([`health.py`](../apps/api/app/api/v1/endpoints/health.py#L78)) exposes `settings.ENVIRONMENT` unauthenticated.

---

## 4. Backend Logic, Data Integrity, Database & Tasks Bugs

### 4.1 Crashes & Unpersisted Attributes
- **Resident Search Crash ([`endpoints/residents.py`](../apps/api/app/api/v1/endpoints/residents.py#L380-L387)):** `Resident.full_name.ilike(...)` and `Resident.phone.ilike(...)` fail with `AttributeError` because `full_name` and `phone` ([`models/resident.py`](../apps/api/app/models/resident.py#L102-L120)) are Python `@property` accessors backed by `User`, not mapped columns.
- **Transient ORM Attributes Discarded on Commit:**
  - `Resident.verified_at` and `Resident.verified_by_id` ([`models/resident.py`](../apps/api/app/models/resident.py#L132-L146)) are Python-only attributes (`_verified_at_val`, `_verified_by_id_val`) with no DB columns.
  - `Resident.kyc_notes.setter` (`resident.py:156-163`) mutates `self.kyc_documents` dict in place without `MutableDict` or `flag_modified`, risking lost `sa.JSON` updates.
  - `Complaint.resolved_at` is set in [`complaints.py`](../apps/api/app/api/v1/endpoints/complaints.py#L256), but [`models/complaint.py`](../apps/api/app/models/complaint.py) has no `resolved_at` column; `resident_mobile_service.py` also accesses non-existent `issue` attribute.
- **Python 3.14 PEP 649 Annotation Shadowing ([`models/expense.py`](../apps/api/app/models/expense.py#L39-L49)):** Column `date: Mapped[py_date]` shadows `date` in class scope, so `expense_date` annotations `-> date` / `val: date` resolve to `InstrumentedAttribute`.
- **Leap-Day DOB Crash (`resident_mobile.py`):** `_date.today().replace(year=_date.today().year - 15)` raises `ValueError` on Feb 29.
- **Standalone DB Init No-op ([`db/init_db.py`](../apps/api/app/db/init_db.py#L5-L17)):** Calls `Base.metadata.create_all()` without importing `app.models`, creating zero tables.

### 4.2 Transactions, Notifications & Audit Trail
- **Notifications Rolled Back ([`notification_service.py`](../apps/api/app/services/notification_service.py#L26-L38)):** `dispatch()` opens a savepoint without committing; 7 callers (`invoices.py`, `residents.py`, `complaints.py`, `notices.py`, `resident_mobile_service.py`) call `dispatch()` *after* `db.commit()`, so every queued notification is rolled back when the request ends. No worker consumes `PENDING` rows from `notifications`.
- **Audit Logs Filtered Out ([`audit_logs.py`](../apps/api/app/api/v1/endpoints/audit_logs.py#L26)):** 14 modules call `record_audit_log(...)` without `company_id`, leaving `company_id=NULL` so `GET /audit-logs` never displays them; several endpoints also invoke `record_audit_log` (which defaults to `commit=True`) before `db.commit()` or `db.delete()`.

### 4.3 Financial, Deposit, Room/Bed & Concurrency Bugs
- **Checkout Doesn't Settle Invoices ([`endpoints/residents.py`](../apps/api/app/api/v1/endpoints/residents.py#L857-L876)):** `checkout_resident` deducts `unpaid_dues` from the deposit ledger without updating the unpaid `Invoice` rows, leaving settled invoices `PENDING`/`PARTIALLY_PAID` and inflating pending receivables.
- **Deposit `0.00` Falsy Fallback & Unrecorded Initial Deposits:**
  - `residents.py:869` and `resident_mobile.py` use `deposit_service.balance(resident.id) or money(resident.security_deposit)`. Once a resident's ledger balance becomes `Decimal("0.00")`, it falls back to `resident.security_deposit`.
  - `onboard_resident` and `convert_lead` set `resident.security_deposit` without calling `DepositService.record_received()`.
- **`"PAID"` vs `"SUCCESS"` Status Split ([`upi_payment_service.py`](../apps/api/app/services/upi_payment_service.py), [`resident_mobile_service.py`](../apps/api/app/services/resident_mobile_service.py#L148-L152), [`settlement_service.py`](../apps/api/app/services/settlement_service.py#L210)):**
  - UPI Intent, manual, and demo payments store `Payment.status = "PAID"`; Razorpay and `/payments/collect` store `"SUCCESS"`.
  - `resident_mobile_service.py:150` queries `Payment.status == "SUCCESS"` only (omitting UPI/manual payments from resident dashboard last-payment summary).
  - `resident_mobile_service.py:288,327` marks `"CANCELLED"` invoices as `can_pay = True` if `balance_amount > 0`.
  - `settlement_service.py:210` only guards `payment.status == "SUCCESS"` against late `payment.failed` events.
- **UPI Retry `IntegrityError` ([`upi_payment_service.py`](../apps/api/app/services/upi_payment_service.py#L275-L320)):** When `idempotency_key` matches a `FAILED`/`CANCELLED` payment, it falls through and inserts a duplicate `(invoice_id, idempotency_key)`, violating `uq_payment_invoice_idempotency`.
- **Payment Link Reservation & WhatsApp Failure Bugs (`payment_link_service.py`):**
  - Retrying with the same `idempotency_key` overwrites `existing_link.token_hash` (invalidating previously sent links) and skips WhatsApp send.
  - Missing `WHATSAPP_PAYMENT_TEMPLATE` or WhatsApp failure deletes `payment_link` after committing the `PENDING` `Payment`, blocking invoice balance for 15 minutes; `PaymentReservationService.expire_due()` is never scheduled.
- **Missing DB Locks & Uniqueness Constraints:**
  - `_verify_otp` / `_verify_email_otp` ([`otp_service.py`](../apps/api/app/services/otp_service.py#L342-L406)) lack `.with_for_update()`, allowing concurrent brute-force attempts; `OTPVerification` checks for `admin_register_verify` / `verify_resident_registration_otp` omit `PendingResidentRegistration.expires_at` or `is_active` checks.
  - `get_refresh_token` (`user_repository.py`) lacks `.with_for_update()`, causing concurrent `/refresh` requests to trigger false reuse revocation; `change_password` doesn't revoke existing refresh tokens.
  - Missing DB unique constraints for `residents(property_id, biometric_id)`, `rooms(property_id, room_number)`, partial `beds(room_id, bed_number) WHERE is_deleted = false`, `food_menus(property_id, day_of_week, meal_type)`, `lower(users.email)`, and `(provider, event_id)` on `processed_webhook_events` (`event_id` is currently globally unique).
  - `invoices` `uq_resident_invoice_cycle` blocks re-issuing an invoice after a non-test invoice is `CANCELLED`.
  - **Room/Bed occupancy & `NOTICE_PERIOD` bugs ([`rooms.py`](../apps/api/app/api/v1/endpoints/rooms.py#L315-L335), `beds.py`, `models/room.py`):** Custom `room_type` defaults `max_occupancy` to `max(len(beds), 1)`, blocking a 2nd bed; `add_beds` ignores `max_occupancy` and numbers beds using `len(existing_beds)` (colliding after bed deletions); occupancy queries treat only `"ACTIVE"` residents as occupying beds, ignoring `"NOTICE_PERIOD"`.

### 4.4 Container Runtime, Integrations, Tasks & Scripts
- **Missing `tzdata` ([`requirements.txt`](../apps/api/requirements.txt), [`Dockerfile`](../apps/api/Dockerfile)):** `ZoneInfo(settings.PG_TIMEZONE)` (`"Asia/Kolkata"`) in [`meal_service.py`](../apps/api/app/services/meal_service.py#L23-L24) and `finance_service.py` will raise `ZoneInfoNotFoundError` if `python:3.14-slim-bookworm` lacks OS zoneinfo and `tzdata` isn't installed.
- **Blocking Sync I/O in `async def` Handlers:** `auth.py`, `resident_mobile.py`, `food_menus.py`, and `payments.py` run synchronous SQLAlchemy queries + blocking SMTP/HTTP/GCS calls inside `async def` routes, blocking the asyncio loop; `FileService.validate_and_save_upload` buffers entire uploads before checking `MAX_FILE_SIZE` (5 MB) and creates a new `storage.Client()` per GCS operation.
- **Scheduled Jobs ([`tasks/invoice_jobs.py`](../apps/api/app/tasks/invoice_jobs.py), [`tasks/reminder_jobs.py`](../apps/api/app/tasks/reminder_jobs.py), [`tasks/run.py`](../apps/api/app/tasks/run.py)):**
  - Both `invoice_jobs.py` and `reminder_jobs.py` use host `date.today()` rather than `PG_TIMEZONE`.
  - `invoice_jobs.py` bills deactivated properties with `NOTICE_PERIOD` residents, skips `ACTIVE` residents with `bed_id=None`, and commits all invoices in one batch (one conflict rolls back all).
  - `reminder_jobs.py` does not track `last_reminder_sent_at` (re-emails overdue residents on every run), ignores `ResidentPreference`, and has N+1 queries.
  - `run.py` exposes only `monthly-invoices`, `reminders`, and `kyc-deadlines`.
- **Integrations & Scripts:**
  - [`integrations/sms.py`](../apps/api/app/integrations/sms.py): `ProductionSMSProvider` is an unimplemented stub returning `True` without sending SMS.
  - [`integrations/whatsapp.py`](../apps/api/app/integrations/whatsapp.py): sends 10-digit local phones without `+91`/`91` country code and raises raw `requests.HTTPError` without Meta error payload, breaking permanent-error detection in `receipt_delivery_service.py`.
  - [`scripts/run_receipt_delivery_worker.py`](../apps/api/scripts/run_receipt_delivery_worker.py): lacks `sys.path.insert`, failing when run directly (`python scripts/run_receipt_delivery_worker.py`), and permanently marks pending receipts `FAILED` when WhatsApp is unconfigured.
  - [`scripts/create_initial_admin.py`](../apps/api/scripts/create_initial_admin.py) & [`scripts/seed_demo_pg_data.py`](../apps/api/scripts/seed_demo_pg_data.py): call `Base.metadata.create_all()` (bypassing Alembic) and omit the `KITCHEN` role; `seed_demo_pg_data.py` leaves bed `102-A` marked `OCCUPIED` with no resident; [`scripts/seed_demo_extras.py`](../apps/api/scripts/seed_demo_extras.py) seeds invalid emails (`"admin"`, `"kitchen"`), `"0000000000"` phone, invalid expense categories (`"SALARIES"`, `"SUPPLIES"`), and `"OPEN"` complaint status.

---

## 5. Mobile App (`apps/mobile`) Bugs & API Contract Mismatches

1. **UPI Intent Retry & Mobile Manifest Gaps ([`resident/pay.tsx`](../apps/mobile/src/app/resident/pay.tsx#L55-L60), [`app.json`](../apps/mobile/app.json#L12-L33)):**
   - Sends fixed `idempotency_key: "upi-${invoice.id}"` (triggers backend 500 `IntegrityError` when retrying a `FAILED`/`CANCELLED` payment).
   - Missing `LSApplicationQueriesSchemes` (iOS) and Android `<queries>` for `upi://` causes `Linking.canOpenURL` to return `false` even when UPI apps are installed. `android.permissions` also requests unused `RECORD_AUDIO`.
2. **Owner Biometric Lock Bypass ([`owner/_layout.tsx`](../apps/mobile/src/app/owner/_layout.tsx#L19-L63), [`_layout.tsx`](../apps/mobile/src/app/_layout.tsx#L50-L56), [`lib/push.ts`](../apps/mobile/src/lib/push.ts#L33-L36)):**
   - Face ID / fingerprint lock only wraps `OwnerTabs` (`/owner/*`). Sibling stack routes (`/manage/*`, `/approve/[id]`) and push-notification taps bypass biometric lock completely.
3. **Leads `"BOOKED"` vs `"CONVERTED"` Mismatch ([`manage/leads.tsx`](../apps/mobile/src/app/manage/leads.tsx#L15-L70) vs [`endpoints/leads.py`](../apps/api/app/api/v1/endpoints/leads.py#L387)):**
   - UI filters/badges `"BOOKED"`, whereas backend sets `"CONVERTED"`. Converted leads stay under `"Open"` and vanish from `"Booked"`.
4. **Confirm UPI Payments Screen Mismatches ([`manage/confirm-payments.tsx`](../apps/mobile/src/app/manage/confirm-payments.tsx#L12-L51)):**
   - Reads `p.is_settled` and `p.transaction_ref` (neither field exists on backend `PaymentSummary`), omits `"EXPIRED"` from `DONE`, and provides no UI for `POST /payments/upi/{id}/reconcile` (`REJECT`).
5. **Complaints Screen Bugs ([`manage/complaints.tsx`](../apps/mobile/src/app/manage/complaints.tsx)):**
   - Renders missing `c.room_number`, ignores active PG selector (`useProperties().current`), fetches `/staff` across all properties, hides `assign()` errors when the resolve form is closed, and has no complaint-photo viewer (nor a backend endpoint to serve `complaint.photo_path`).
6. **Approve & Resident Detail Bugs ([`approve/[id].tsx`](../apps/mobile/src/app/approve/%5Bid%5D.tsx), [`manage/resident/[id].tsx`](../apps/mobile/src/app/manage/resident/%5Bid%5D.tsx), [`lib/owner.ts`](../apps/mobile/src/lib/owner.ts#L39-L51)):**
   - `approve/[id].tsx`: unguarded `JSON.parse(data)`, stays stuck loading beds if opened via deep link without `data`, performs non-atomic approve + deposit, calls `router.back()` without `canGoBack()` (also in auth screens & `meal-pass.tsx`).
   - `resident/[id].tsx`: saving with empty `monthly_rent` sends `0` (`Number("")`); `onMissing` doc counter never resets; `loadProtectedImage` doesn't refresh expired tokens on 401 (masquerading as missing KYC documents); `add-resident.tsx` swallows deposit errors with `.catch(() => {})`; UI hardcodes `50%` (`deposit / 2`) instead of reading `DEPOSIT_REFUND_PERCENT`.
7. **RBAC, Property Filtering & Library Bugs:**
   - [`session.tsx`](../apps/mobile/src/lib/session.tsx#L16-L17) maps `STAFF` to `"owner"`, causing 403s on `/reports/homes`, `/residents/pending-approvals`, `/kitchen/settings`. `PROPERTY_MANAGER` sees Delete/Company Settings buttons that 403 on backend.
   - `owner/residents.tsx`, `manage/approvals.tsx`, `manage/complaints.tsx`, `owner/money.tsx` (Overview/History/Expenses), and `manage/reports.tsx` ignore the active PG (`current`) or hardcode `page_size=100` without pagination.
   - [`api.ts`](../apps/mobile/src/lib/api.ts#L23-L56): unguarded `sessionStorage`/`JSON.parse` in `tokenStore` (blocks `setReady(true)` on corrupt storage/blocked cookies), and `refresh()` logs users out on transient offline/5xx network errors (`!res?.ok`).
   - [`owner.ts`](../apps/mobile/src/lib/owner.ts#L14-L34) & [`push.ts`](../apps/mobile/src/lib/push.ts#L15): `signOut()` doesn't clear `origin.selectedPg` or `registered`, and `useProperties()` never refreshes when PGs are added/deactivated.
   - [`upload.ts`](../apps/mobile/src/lib/upload.ts#L21-L29): renames non-PNG/PDF images (HEIC/WebP) to `.jpg`, triggering backend magic-byte 400 errors.
   - [`download.ts`](../apps/mobile/src/lib/download.ts#L21-L29): on native, never checks HTTP status from `File.downloadFileAsync`; on web, revokes blob URL immediately without appending `<a>` to `document.body`.
   - [`use-data.ts`](../apps/mobile/src/lib/use-data.ts#L12-L23): `loading` doesn't reset when `path` changes, and `reload()` while `path === null` leaves `refreshing=true`.
   - [`menu-editor.tsx`](../apps/mobile/src/components/menu-editor.tsx#L84): React `key` includes editable fields (`dishes`, `start_time`, `end_time`, `has_image`), unmounting/remounting on save and wiping the checkmark & `photoV`.
   - `manage/kitchen.tsx` password inputs lack `secureTextEntry`; `kitchen/index.tsx` resets `busy.current = false` in `finally` before state commits; `dates.ts`/`meals.ts` use device local time instead of `Asia/Kolkata`.
   - Property type enums diverge: `properties.tsx` sends `GIRLS`/`MENS`/`CO_LIVING`, `owner/index.tsx` expects `WOMEN_ONLY`/`MEN_ONLY`, backend `schemas/property.py` normalizes `GIRLS PG`/`BOYS PG`/`PG`/`HOSTEL`/`FLAT`.
   - [`vercel.json`](../apps/mobile/vercel.json#L18) CSP `connect-src 'self' https:` blocks `http://` local/staging APIs if served over HTTPS.

---

## 6. Landing Website (`apps/web`), Checkout (`apps/checkout-web`) & Shared Client

### 6.1 `apps/web`
- **Broken isolated Vercel build:** [`apps/web/package.json`](../apps/web/package.json#L12) declares `"@pg/api-client": "^0.1.0"` (unused anywhere in `apps/web/src`), which fails `npm install` when Vercel uses Root Directory `apps/web` as documented in [`docs/DEPLOY.md`](./DEPLOY.md#L85).
- **Gitignored `.env.example`:** [`apps/web/.gitignore`](../apps/web/.gitignore#L34) ignores `.env*` without `!.env.example`, so [`apps/web/.env.example`](../apps/web/.env.example) is untracked in git.
- **Visit Form ([`visit-form.tsx`](../apps/web/src/components/landing/visit-form.tsx)) & Public Endpoint ([`public.py`](../apps/api/app/api/v1/endpoints/public.py#L20-L39)):**
  - Swallows `GET /auth/resident/properties` failures (`!r.ok` ignored), leaving the form disabled (`"No homes available right now"`) with no error or retry button.
  - `await res.json()` crashes on non-JSON 502/503 responses; Pydantic v2 `"Value error, "` prefix leaks into UI alerts.
  - Backend `EnquiryIn.phone` applies `max_length=15` *before* `@field_validator` strips non-digits, rejecting formatted numbers >15 chars (`(91) 98765 43210`).
- **3D Room & Layout Issues:**
  - [`room-scene.tsx`](../apps/web/src/components/three/room-scene.tsx#L30-L41) lacks a WebGL `ErrorBoundary`/fallback and instantiates `new Vector3()` on every render in `TagTracker`.
  - `food.tsx` changes height/sticky layout post-hydration on desktop (`useEffect`), risking CLS; `photos.ts` still uses placeholder Unsplash photos; `promise.tsx` ("No conditions, no fine print") conflicts with `faq.tsx` and `deposit_service.py`.

### 6.2 `apps/checkout-web`
- **Stale Vercel Proxy & Dead URL ([`apps/checkout-web/vercel.json`](../apps/checkout-web/vercel.json#L6-L24)):** Rewrites `/api/(.*)` to old Render URL `https://pg-management-api-sw09.onrender.com/api/$1` and retains deprecated Flutter `/admin/*` routing rules.
- **Broken Payment Completion Flow ([`ResidentCheckoutPage.tsx`](../apps/checkout-web/src/pages/ResidentCheckoutPage.tsx#L46-L218)):**
  - Relative `/api/v1/...` fails without a working `/api` proxy or `VITE_API_BASE_URL`; HTML error responses hit `await res.json()` and show `"Unable to connect to payment server"`.
  - Razorpay `handler` discards `(response)` (`razorpay_payment_id`, `razorpay_order_id`, `razorpay_signature`) with no backend verification endpoint or webhook polling.
  - Clicking `"Refresh Status"` either resets back to the active `"Pay"` button (risking double pay before webhook arrives) or hits `409 Conflict` and renders an error screen (`"Payment Already Received"`) instead of a receipt confirmation. No `payment.failed` listener is attached.
- **Config Mismatch:** `PAYMENT_LINK_BASE_URL` in [`config.py`](../apps/api/app/core/config.py#L61) defaults to `http://localhost:3000/pay` (port of `apps/web`, not `apps/checkout-web` on `:5173`).

### 6.3 `packages/api-client` & `docs/openapi.json`
- [`docs/openapi.json`](./openapi.json) is missing **17 live API paths** (`/public/enquiries`, `/kitchen/*`, `/food-menus/{menu_id}/image`, `/reports/finance`, `/reports/homes`, `/resident/*`, `/residents/{id}/access`, `/residents/{id}/send-invite`, `/settings/license*`) and has 9 drifted schemas.
- [`packages/api-client/src/index.ts`](../packages/api-client/src/index.ts): unused across all apps and contains bugs (`"resident_web"` rejected by backend, `request.url.includes("/auth/")` skips 401 refresh on `/auth/me`, `request.clone()` after consumed `POST`/`PATCH` body throws `TypeError`, and `data?.data ?? data` returns outer envelope when `data === null`).

---

## 7. Repository Hygiene, Dead Code & Stale Documentation

- **Uncommitted Edit:** [`SECURITY.md`](../SECURITY.md#L11) has an accidental edit (`*!*Fernet encryption at rest**` instead of `**Fernet encryption at rest**`).
- **Untracked / Clutter Files:** [`apps/api/api.log`](../apps/api/api.log) (~1.5 MB), ~470 files in `apps/api/uploads/kyc/`, unused `apps/web/public/*.svg` boilerplate, stale `apps/api/migrations/versions/__pycache__/4c11d205aa12_*.pyc`, and stale root [`.env.example`](../.env.example).
- **Dead Backend Modules / Stubs:** `endpoints/announcement.py` (unmounted; `announcements.router` mounted twice at `/announcements` and `/announcement`), `integrations/storage.py` (`S3CompatibleStorage`), `integrations/push_notifications.py` (`MockPushProvider`), `repositories/room_repository.py`, `models/payment_reservation.py`, `services/{bed_allocation,payment,invoice,resident,receipt,payment_reservation}_service.py`, `core/permissions.py:{is_role_allowed,has_permission}`.
- **Outdated Docs:** [`docs/database-schema.md`](./database-schema.md) omits 14 of 31 tables and lists outdated columns (`rooms.max_occupancy`, `beds.current_resident_id`, `expenses.receipt_url`); [`docs/api-contract.md`](./api-contract.md) references legacy Flutter apps and omits 9 active route groups; [`docs/DEPLOY.md`](./DEPLOY.md) omits `apps/checkout-web` and states 2 Render cron jobs instead of 3; [`apps/api/README.md`](../apps/api/README.md) references Windows `d:\PG_Management\...` paths.
- **Legacy Flutter Apps ([`apps/admin`](../apps/admin), [`apps/resident`](../apps/resident)):** Superseded by `apps/mobile` and undeployed, but remain in the repo with hardcoded Render URLs (`pg-management-api-sw09.onrender.com`), live-looking UPI VPA (`9886699258-3@ybl`), POC screens, and `com.example.resident_app` namespace.

---

## 8. Prioritized Remediation Checklist

### P0 — Security, Auth & Crashes (Fix Before Any Live Traffic)
- [ ] Lock down or remove passwordless `admin/login/verify` and `admin/register/verify` bypasses in [`auth.py`](../apps/api/app/api/v1/endpoints/auth.py); enforce `is_active` across all admin token issuance.
- [ ] Add company/property access checks to `DELETE /properties/{id}`, `POST /properties/{id}/access`, `GET /invoices`, `GET /food-menus*`, `GET /notices*`, `POST/GET/PATCH/DELETE /staff*`, `GET /rooms/*`, `GET /beds/*`, `PATCH/POST /complaints/*`, `POST /leads/{id}/convert`, and `GET /reports/finance`.
- [ ] Align registered PG owner role (`SUPER_ADMIN` vs `PROPERTY_MANAGER`) across [`auth.py`](../apps/api/app/api/v1/endpoints/auth.py#L1066) and owner endpoints (`settings.py`, `properties.py`, `staff.py`, `expenses.py`, `leads.py`, `users.py`, `audit_logs.py`); fix zero-row `UserPropertyAccess` fallback in [`dependencies.py`](../apps/api/app/dependencies.py).
- [ ] Remove `except Exception: is_captured = True` and `"authorized"` acceptance in [`payments.py`](../apps/api/app/api/v1/endpoints/payments.py#L480-L493); require verified bank status, exact amount, HMAC-only signature, and atomic `ProcessedWebhookEvent` insert in `/upi/webhook/bank`.
- [ ] Fix `GET /residents?search=...` crash (`Resident.full_name.ilike` / `Resident.phone.ilike` -> join `User`) in [`residents.py`](../apps/api/app/api/v1/endpoints/residents.py#L380-L387).
- [ ] Remove pre-existing KYC path injection from unauthenticated JSON registration in [`auth.py`](../apps/api/app/api/v1/endpoints/auth.py#L565-L578).

### P1 — Data Integrity, Concurrency & Core App Bugs
- [ ] Persist `NotificationService.dispatch()` cleanly (flush before final `commit()` or commit explicitly when called post-commit) and wire push/delivery dispatch.
- [ ] Pass `company_id` to all `record_audit_log(...)` calls and execute them inside the same transaction as the audited mutation.
- [ ] Add Alembic migration for `Resident.verified_at`, `Resident.verified_by_id`, `Complaint.resolved_at`, and missing unique indexes (`biometric_id`, `room_number`, partial `bed_number`, `food_menus`, `lower(email)`); fix `Resident.kyc_notes` JSON dirty tracking and `Expense.expense_date` type hint.
- [ ] Fix `checkout_resident` to settle/mark covered invoices and fix `deposit_service.balance(id) or ...` `0.00` falsy fallback; unify `"PAID"` vs `"SUCCESS"` statuses and fix `resident_mobile_service.py` `can_pay` for `"CANCELLED"` invoices.
- [ ] Fix UPI retry `IntegrityError` in [`upi_payment_service.py`](../apps/api/app/services/upi_payment_service.py) (allow new `idempotency_key` or reuse/regenerate for `FAILED`/`CANCELLED`), add `LSApplicationQueriesSchemes` / Android `<queries>` in [`app.json`](../apps/mobile/app.json), and handle `NOTICE_PERIOD` residents consistently.
- [ ] Fix `apps/mobile` critical bugs: wrap `/manage/*` and `/approve/[id]` with biometric lock, change `"BOOKED"` -> `"CONVERTED"` in [`leads.tsx`](../apps/mobile/src/app/manage/leads.tsx), align [`confirm-payments.tsx`](../apps/mobile/src/app/manage/confirm-payments.tsx) with `PaymentSummary` + reject flow, fix [`complaints.tsx`](../apps/mobile/src/app/manage/complaints.tsx) PG filter/staff filter/photo viewer, guard `approve/[id]` deep links, fix `loadProtectedImage` 401 refresh, `upload.ts` extensions, `menu-editor.tsx` key, and `api.ts` offline refresh logout.
- [ ] Add `tzdata` to [`requirements.txt`](../apps/api/requirements.txt) / [`Dockerfile`](../apps/api/Dockerfile); fix `tasks/` timezone (`PG_TIMEZONE`), reminder dedup, and [`run_receipt_delivery_worker.py`](../apps/api/scripts/run_receipt_delivery_worker.py) `sys.path`/config guard.
- [ ] Add `.with_for_update()` on OTP verification and refresh-token rotation; fix rate limiter memory eviction, `email`+`phone` shared lockout key, and sync I/O inside `async def` routes.

### P2 — Firebase / Cloud Run & Vercel Production Wiring
- [ ] Enable billing on GCP project `originpg` (Blaze) or set `EXTERNAL_DATABASE_URL`, then run [`infra/firebase/deploy.sh`](../infra/firebase/deploy.sh) (with real SMTP, `CORS_ORIGINS`, `APP_URL`, owner credentials, and per-PG UPI config).
- [ ] Configure GitHub Actions variables (`GCP_PROJECT`, `GCP_REGION`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT`) and optionally set `TEST_DATABASE_URL` in [`ci.yml`](../.github/workflows/ci.yml) so Postgres concurrency tests run in CI.
- [ ] Remove unused `"@pg/api-client"` from [`apps/web/package.json`](../apps/web/package.json#L12); fix [`visit-form.tsx`](../apps/web/src/components/landing/visit-form.tsx) error handling and [`public.py`](../apps/api/app/api/v1/endpoints/public.py) phone length validator; add WebGL `ErrorBoundary` in [`room-scene.tsx`](../apps/web/src/components/three/room-scene.tsx).
- [ ] Clean [`apps/checkout-web/vercel.json`](../apps/checkout-web/vercel.json) (remove Render proxy & Flutter `/admin/*` rules) and add public Razorpay signature/status polling in [`ResidentCheckoutPage.tsx`](../apps/checkout-web/src/pages/ResidentCheckoutPage.tsx).
- [ ] Remove `EXPO_PUBLIC_DEMO=1` from Vercel and set `EXPO_PUBLIC_API_URL`, `EXPO_PUBLIC_APP_URL`, `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_APP_URL`, and `VITE_API_BASE_URL` to production URLs.

### P3 — Cleanup & Documentation
- [ ] Revert accidental typo on line 11 of [`SECURITY.md`](../SECURITY.md#L11).
- [ ] Regenerate [`docs/openapi.json`](./openapi.json) and `packages/api-client` (or remove `@pg/api-client` if unused); fix [`apps/web/.gitignore`](../apps/web/.gitignore) so `apps/web/.env.example` is tracked and update root [`.env.example`](../.env.example).
- [ ] Remove dead modules/stubs (`announcement.py`, `integrations/{storage,push_notifications,sms}.py`, `room_repository.py`, unused service classes) and decide whether to archive/delete legacy `apps/admin` and `apps/resident`.
- [ ] Update [`docs/database-schema.md`](./database-schema.md), [`docs/api-contract.md`](./api-contract.md), [`docs/architecture.md`](./architecture.md), [`docs/DEPLOY.md`](./DEPLOY.md), and [`apps/api/README.md`](../apps/api/README.md).
