# Security

The live API runs with `DATA_BACKEND=firestore` (Render + Google Firestore). The Postgres backend is kept and
tested but not deployed; where the two differ, this page says so.

## Controls in place
| Area | Control |
|---|---|
| Config | Production refuses to boot with a default/short `SECRET_KEY`, a missing or invalid `ENCRYPTION_KEY`, wildcard CORS, mock payment provider, `DEBUG`, the published owner key, or (Postgres) a localhost database. `ENVIRONMENT` defaults to production. Release app builds refuse demo mode and missing/local server addresses (`apps/mobile/build-env.js`). |
| Auth | bcrypt; short-lived access tokens; refresh tokens stored hashed and **rotated on every use**; an old one is refused once a short grace period (for parallel tabs) has passed; account lockout after repeated failures; single-use welcome/password links; constant-time login (no user enumeration). |
| Abuse | Per-IP rate limits on login, codes, sign-up, refresh, the website enquiry and deletion-request forms; per-inbox and daily caps on sign-up emails. |
| API | Explicit CORS allow-list, security headers (HSTS in prod, nosniff, frame deny), `Cache-Control: no-store`, a request id on every response (also on crashes), API docs off in production, no internal detail in errors. |
| Logs | One line per request (`request_id`, client IP, method, path, status, time). Crashes log the request id, error type and stack frames only, never the error message or values, which could hold a phone number, email or ID detail. |
| Error reports | Optional (Sentry). Off unless `SENTRY_DSN` is set and `sentry-sdk` is installed; request bodies, headers, user details, local variables and error messages are stripped before sending. |
| Health | `/api/v1/health` never reads Firestore (uptime pings are free and leak nothing). `/api/v1/health/deep` reads one document and needs the owner's sign-in or `X-Health-Key: $HEALTH_CHECK_KEY`. |
| KYC | Magic-byte file validation, size caps, ID photos **encrypted with `ENCRYPTION_KEY`** before they are stored (Firestore `kyc_documents`; Postgres: encrypted files), opened only in memory for the owner. An unticked consent box comes before any ID upload; the server stores `kyc_consent_at` and `kyc_consent_version`. |
| App | Tokens in the OS keychain (web: `sessionStorage`); KYC drafts in the keychain (web: `sessionStorage`) and wiped at sign-out; the session ends only when the server answers 401/403, never on a network error; the owner screens lock with fingerprint/face or the phone PIN, and lock again after 2 minutes in the background. No microphone permission. |
| Privacy | Privacy Policy, Terms and an account deletion form on the landing site (drafts for a lawyer), and "Delete my account" in the app. A request only alerts the owner, who checks it and decides what to delete, since payment records may have to be kept. |
| Supply chain | CI runs `pip-audit`, a gitleaks secret scan on every pull request, and the Firestore launch checks; GitHub Actions are pinned by commit SHA. |

## Operational duties
- Back up `ENCRYPTION_KEY` separately from the data: without it ID photos cannot be read. Never change it once residents have uploaded documents.
- Rotate `SECRET_KEY` (logs everyone out) if it is ever exposed.
- The Google service-account key for Firestore lives only in Render's Secret Files; give it the "Cloud Datastore User" role and nothing more. Rotate it if exposed.
- Secrets live in the host's secret store (Render environment group), never in git.
- Fill in the placeholders in the Privacy Policy and Terms, have a lawyer review them, and agree the retention periods before launch. Act on deletion requests (owner alerts) and delete ID photos after the agreed retention period (DPDP Act 2023).

## Known limitations
- Rate limiting and lockout are in-process: correct for one API instance (`numInstances: 1` in the Render blueprint). Move to a shared store before scaling out.
- Behind a proxy, the client IP comes from `X-Forwarded-For`; `FORWARDED_ALLOW_IPS` must list only the proxy's network.
- `apps/checkout-web` is not deployed and does not work with Firestore.

Report vulnerabilities privately to the repository owner.
