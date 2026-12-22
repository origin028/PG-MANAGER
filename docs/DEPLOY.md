# Going live

## The live setup: Render (API) + Google Firestore (data) + Vercel (websites)

Going live for the first time? Follow [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md): the steps only the owner can do, in order.

The API runs with `DATA_BACKEND=firestore`. There is no database server to run: residents, rooms, payments and the
(encrypted) ID photos are all in one Firestore database in a Google Cloud / Firebase project.

| Piece | Where | Folder / file |
|---|---|---|
| API (always on) and three daily jobs | Render, company account | `apps/api`, `infra/render/render.firestore.yaml` |
| Data | Google Firestore (Native mode) | - |
| Owner + resident web app | Vercel project 1 | `apps/mobile` |
| Landing site, Privacy Policy, Terms, account deletion form | Vercel project 2 | `apps/web` |
| Phone apps | EAS Build | `apps/mobile/eas.json` |
| Payment-link page | **not deployed** (does not work with Firestore) | `apps/checkout-web` |

### 1. Google Cloud / Firestore

1. In the Firebase/Google Cloud project, create a Firestore database in **Native mode** (region `asia-south1`).
2. IAM → Service accounts → create `pg-api`, role **Cloud Datastore User** only. Keys → Add key → JSON. Keep the file
   in a password manager; it is the only key to the data.

### 2. Render environment group `pg-firestore-secrets`

Dashboard → **Environment Groups** → New group `pg-firestore-secrets`. Add a **Secret File** named
`firestore-service-account.json` with the JSON key from step 1 (the blueprint points `GOOGLE_APPLICATION_CREDENTIALS`
at `/etc/secrets/firestore-service-account.json`), and these variables (generate the secrets as in "Secrets" below):

| Variable | Value |
|---|---|
| `SECRET_KEY` | 32+ random characters |
| `ENCRYPTION_KEY` | Fernet key. Encrypts ID photos: **back it up, never change it** once residents have uploaded |
| `ADMIN_REGISTRATION_SUPER_KEY` | random |
| `ATTENDANCE_DEVICE_KEY` | random (only if the fingerprint bridge is used) |
| `GOOGLE_CLOUD_PROJECT` | the project id from step 1 |
| `BREVO_API_KEY`, `BREVO_FROM_EMAIL` | email (the blueprint sets `EMAIL_PROVIDER=BREVO`; Render blocks SMTP on some plans) |
| `CORS_ORIGINS` | `https://<web app>,https://<landing site>`, exact, comma separated, no `*` |
| `APP_URL` | `https://<web app>` (links in emails) |
| `STAFF_APP_URL` | staff web app address if separate; empty uses `APP_URL` |
| `UPI_PAYEE_VPA`, `UPI_PAYEE_NAME` | the business's one UPI ID and the name residents see. Required, no default |
| `RENT_BILLING_START_MONTH` | `YYYY-MM`, the first month whose unpaid rent stays owed. Required in production |
| `OWNER_INVITE_EMAIL` | the owner's own email (see "the owner's password" below) |
| `HEALTH_CHECK_KEY` | optional: 32+ random characters for an uptime monitor (`/api/v1/health/deep`) |
| `SENTRY_DSN` | optional crash reports; also add `sentry-sdk` to `apps/api/requirements.txt`, or it stays off |
| `SIGNUP_EMAILS_DAILY` | optional, default 200: sign-up code emails per day for everyone together |
| `LOGIN_CODE_EMAILS_DAILY` | optional, default 1000: sign-in and password-reset code emails per day, counted apart from sign-ups so a misused sign-up form cannot stop residents signing in. Keep both together under the email provider's daily quota |
| `REQUIRE_ID_PHOTO_CONSENT` | default `false`. Set `true` once every phone runs the app version that sends the "I agree" consent with ID photos; then photos without it are refused |

The blueprint itself sets the non-secret values: `ENVIRONMENT=production`, `DEBUG=false`, `DATA_BACKEND=firestore`,
`EMAIL_PROVIDER=BREVO`, `PUSH_PROVIDER=EXPO`, `PG_TIMEZONE=Asia/Kolkata`, and `FORWARDED_ALLOW_IPS` (Render's private
proxy network only, never `*`, or per-IP rate limits could be dodged).

### 3. Render blueprint

**New → Blueprint** → this repo → `infra/render/render.firestore.yaml`. It creates:

- `pg-api`: web service on the paid **starter** plan (always on; the free plan sleeps), one instance (rate limits are
  kept in memory), health check `/api/v1/health`, `autoDeploy: false` (deploy by hand after CI is green).
- Three cron jobs, daily (times in IST): `pg-kyc-deadlines` 09:00, `pg-kyc-reminders` 09:10, `pg-rent-reminders` 09:20,
  running `python -m app.tasks.firestore_jobs kyc-deadlines|kyc-reminders|rent-reminders`. Each is safe to run twice;
  a resident gets at most one email a day from all three together.

Deploy. The API refuses to start if a secret is missing or weak, and the log names what is missing.

### 4. Check it

- `https://<api>/api/v1/health` shows `"database":"firestore"`, `"email"` and `"owner_invite"`. It never reads
  Firestore, so uptime pings cost nothing.
- `https://<api>/api/v1/health/deep` with header `X-Health-Key: <HEALTH_CHECK_KEY>` (or signed in as the owner) reads
  one Firestore document: `"firestore":"ok"`, or HTTP 503 if Firestore can't be reached (wrong project, key or role).
- Real visitor IPs: see step 6 of the Render (Postgres) section below; the same check applies.
- Logs: every line has `request_id=...`, the same id the app receives in `X-Request-ID`. Crash lines carry the error
  type and stack, never the message, so they hold no phone numbers or emails.

Then follow "the owner's password" and sections 3-5 below (Vercel, landing site, after both are live).

## Option B: Firebase / Google Cloud Run for the API (not the live setup)

Project: Firebase `originpg` (region asia-south1, Mumbai). One script sets up everything:
Cloud Run (API + scheduled jobs), Cloud SQL PostgreSQL 16 (daily backups, 14 kept), a private Storage
bucket for encrypted KYC/photos, Secret Manager (keys generated once, never printed), Cloud Scheduler.

1. Firebase console → Upgrade to **Blaze** (pay as you go). Expected: Cloud SQL ~₹800–1,000/month;
   Cloud Run, Storage, Scheduler mostly within free limits at this size.
2. `gcloud auth login origin.workin@gmail.com`
3. Run (values from your email provider and the website addresses):
   ```bash
   SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USERNAME=... SMTP_PASSWORD=<app password> SMTP_FROM_EMAIL=... \
   CORS_ORIGINS="https://<web app>,https://<landing site>" APP_URL="https://<web app>" \
   OWNER_COMPANY="Origin Living" OWNER_EMAIL=... OWNER_PHONE=... OWNER_NAME=... \
   bash infra/firebase/deploy.sh
   ```
4. The database starts **empty** (no demo data). When OWNER_* are given the script creates the first
   owner and emails them a link to create their own password.
5. Point the web app (`EXPO_PUBLIC_API_URL`) at the printed API address.

Re-running the script deploys a new version; data, secrets and the bucket are kept.

## Option C: Render with PostgreSQL (`infra/render/render.yaml`, not the live setup)

Three pieces, all from this repo:

| Piece | Where | Folder | Address (example) |
|---|---|---|---|
| API + PostgreSQL + monthly bills / reminders | Render (company account) | `apps/api`, `infra/render/render.yaml` | `https://pg-api.onrender.com` |
| Owner + resident web app (same app as the phone) | Vercel project 1 | `apps/mobile` | `https://app.<domain>` |
| Landing website | Vercel project 2 | `apps/web` | `https://www.<domain>` |

Everything below was rehearsed locally on 24 Nov 2026 with the production Docker image,
a brand-new empty database, `ENVIRONMENT=production` and both website builds.

## Before you start (have these ready)

- Access to the company Render and Vercel accounts, connected to the company GitHub repo.
- SMTP login for sending email (OTP codes, receipts): host, port, username, password, from-address.
- The owner's name, email and phone for the first login.

## 1. Secrets (generate once, keep in a password manager)

```bash
python -c "import secrets;print(secrets.token_urlsafe(48))"                       # SECRET_KEY
python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"  # ENCRYPTION_KEY
python -c "import secrets;print(secrets.token_urlsafe(24))"                       # ADMIN_REGISTRATION_SUPER_KEY
python -c "import secrets;print(secrets.token_hex(16))"                           # ATTENDANCE_DEVICE_KEY
```

**ENCRYPTION_KEY encrypts the KYC documents. If it is lost, those files cannot be opened again.**
Never change it once residents have uploaded documents.

## 2. Render

1. Dashboard → **Environment Groups** → New group `pg-secrets` with:
   `SECRET_KEY`, `ENCRYPTION_KEY`, `ADMIN_REGISTRATION_SUPER_KEY`, `ATTENDANCE_DEVICE_KEY`,
   `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`,
   `CORS_ORIGINS` = `https://<vercel-app-domain>,https://<vercel-landing-domain>` (exact addresses, comma separated, no `*`),
   `APP_URL` = `https://<vercel-app-domain>` (the "set your password" link in welcome emails points here),
   `STAFF_APP_URL` = address of the staff web app, if it is a separate site (empty: `APP_URL` is used).
2. **New → Blueprint** → this repo → `infra/render/render.yaml`. It creates the database, the API
   (with a 5 GB disk for encrypted KYC files) and two cron jobs (bills on the 1st at 07:30 IST, reminders daily 09:00 IST).
3. Deploy. Migrations run automatically before traffic switches (`preDeployCommand`).
   The API refuses to start if any secret is missing or weak, and the log names what is missing.
4. Open the API service → **Shell** and create the owner login:
   ```bash
   python scripts/create_owner.py --company "Origin Living" --email owner@company.in --phone 98XXXXXXXX --name "Owner Name" --beds 250
   ```
   Nobody types a password here: the owner gets an email with a link to create their own.
5. Check `https://<api>/api/v1/health` shows `"database":"healthy"`.
6. **Check real visitor IPs:** open the app from your phone (mobile data) and from a laptop, then look at the
   API logs. Lines read `... ip=<address> GET /api/v1/...`. You should see your real public IPs.
   If every line shows the same `10.x` address, tell the developer: rate limiting would then treat
   all visitors as one person (FORWARDED_ALLOW_IPS needs adjusting).

### Render with Firestore (`DATA_BACKEND=firestore`): the owner's password

Nobody is told the owner's password. They get an email with a link and choose it themselves. No shell is needed:

1. Email must work. Some Render plans block SMTP, so use a service with an HTTPS API. With [Brevo](https://brevo.com)
   (free): add and confirm the sender address, create an API key, then set `EMAIL_PROVIDER=BREVO`, `BREVO_API_KEY`
   and `BREVO_FROM_EMAIL`. Remove `ALLOW_EMAIL_DISABLED_IN_PRODUCTION`.
2. Set `STAFF_APP_URL` to the address where the owner signs in (`https://...`). If it is empty, `APP_URL` is used.
3. Set `OWNER_INVITE_EMAIL` to the owner's own email address. Check the spelling: whoever reads that inbox gets the account.
4. Save and redeploy. The API moves the owner's login to that address (or creates the login if the database is empty)
   and sends the link once. `https://<api>/api/v1/health` shows `"email"` and `"owner_invite"`:

   | `owner_invite` | Meaning |
   |---|---|
   | `sent` | Done. The link works once, for 48 hours. |
   | `pending` | Not sent yet; it is tried again by itself. |
   | `needs_attention` | A setting is missing or wrong. The log line starting `OWNER INVITE NOT SENT` says which. |
   | `not_requested` | `OWNER_INVITE_EMAIL` is empty. |

   With several owner logins nothing is changed; the log lists them. Set `OWNER_INVITE_USER_ID` to the right one's id.
5. The old password stops working when the owner sets theirs, and after 48 hours in any case.

Link expired or email lost? Staff sign-in page → **Forgot password?**, or set `OWNER_INVITE_RESEND` to any new value
(today's date) and redeploy. Wrong address? Correct `OWNER_INVITE_EMAIL` and redeploy; the earlier link stops working.

## 3. Vercel: owner and resident web app

New Project → same repo → **Root Directory `apps/mobile`**. Settings come from `apps/mobile/vercel.json`.
Environment variables (Production): `EXPO_PUBLIC_API_URL` = `https://<api>` (no trailing slash),
`EXPO_PUBLIC_WEBSITE_URL` = `https://<landing site>` (Privacy Policy, Terms and account deletion links).
Do **not** set `EXPO_PUBLIC_DEMO`: a production deploy with it, or without a public https API address, stops with an
error (`apps/mobile/build-env.js`).
Deploy, then the owner opens the link from their email (step 2.4).

## 4. Vercel: landing website

New Project → same repo → **Root Directory `apps/web`** (framework: Next.js).
Environment variables: `NEXT_PUBLIC_API_URL` = `https://<api>`, `NEXT_PUBLIC_APP_URL` = `https://<app domain>`.
The site serves `/privacy`, `/terms` and `/delete-account`. **The Privacy Policy and Terms are drafts:** fill in every
highlighted `[PLACEHOLDER]` (company name, address, contact, grievance officer, retention periods) and have a lawyer
review them before launch. When either page changes, bump `POLICY_VERSION` in `apps/web/src/lib/legal.ts` and
`apps/mobile/src/lib/legal.ts` together; the server stores that version with each resident's consent.

## 5. After both are live

- Put both final Vercel addresses into `CORS_ORIGINS` on Render if they changed, and redeploy the API.
- In the app: **More → Properties** add the home(s), then **Rooms** add rooms (beds are created automatically).
- **Deletion requests:** a resident's "Delete my account" (app) or the website form arrives as an owner alert
  ("Account deletion request"). Call them to confirm, then remove their data; keep the payment records the law requires.
- **Adding residents:** the owner enters only name, mobile and email (bed optional). The resident gets a
  welcome email with a single-use link (valid 48 hours) to set their own password, signs in with email or mobile, and
  fills in their own details and KYC. If the owner hasn't verified their KYC within the deadline
  (Settings, default 7 days), their app access pauses automatically; the owner can switch it back on.
  The daily `pg-kyc-reminders` and `pg-kyc-deadlines` crons send a reminder 2 days before and the "access paused" email. New people can also
  apply themselves ("Join a home" in the app, or the enquiry form on the website).
- **More → Kitchen & meal passes** stays **off** unless the owner wants the food scan.

## Moving existing data to this release (once)

After the API with these changes is deployed, run `apps/api/scripts/migrate_launch_hardening.py` once, from the
**Render shell** of the API service (it must use the API's own `SECRET_KEY`, `ENCRYPTION_KEY`,
`RENT_BILLING_START_MONTH`, `APP_URL` and mail settings). It prints counts per home code only, never names,
numbers or emails.

```bash
cd apps/api
python scripts/migrate_launch_hardening.py                                   # dry run: changes nothing; read the counts
python scripts/migrate_launch_hardening.py --apply --project <gcp-project-id>   # make the changes
python scripts/migrate_launch_hardening.py --apply --project <gcp-project-id>   # again: should report nothing to do
python scripts/migrate_launch_hardening.py --apply --project <gcp-project-id> --only passwords --send-links
```

- `--project` must be typed and match `GOOGLE_CLOUD_PROJECT`, or nothing happens. `--only login-index,beds,...` runs some steps.
- What it does: logins whose password is still their mobile number get a random one and are signed out; the
  sign-in index is rebuilt; unencrypted ID photos are encrypted (each read back first); old one-time codes and
  unfinished sign-ups are deleted; a current resident's deposit becomes one opening entry; bed status is repaired;
  past months' unpaid rent (from `RENT_BILLING_START_MONTH`, which must be set) is stored as bills and the arrears printed.
- It never decides for you: identifiers shared by two accounts and beds with two people are only counted. Fix those by
  hand (`scripts/reset_firestore_password.py --user-id`, or the app), then run it again.
- `--send-links` emails a "set a new password" link to the logins it reset that have an email: at most
  `--max-links` (default 50) per run and 60 an hour, so repeat it hourly until it reports none left. Logins without an
  email (it counts them) need the owner to set a password in the app.
- Safe to stop and run again; the second run changes nothing. Run `--help` for every option.

## Multiple PGs, sign-ups and alerts

- One company runs all its PGs (4 now). Total capacity is shared: 250 beds across all PGs
  (company `bed_limit`). Add each PG under **More → Your PGs**, then its rooms.
- **Join QR code** (More → Join QR code): one poster per PG. New residents scan it, sign up with their
  details (ID photos now or later), and the owner gets an alert: in the app (bell), by email, and as a
  phone notification once the phone app is built with EAS.
- Set `EXPO_PUBLIC_APP_URL` on the web app's Vercel project to its public address (used in the QR link).

## Licence key ("super key"), built but OFF

- `LICENSE_ENFORCED=false` (default): nothing is blocked. Keep it off while testing.
- To sell to another customer later: `python scripts/license_keys.py genkeys` once (keep the private key
  offline), put the public key in `LICENSE_PUBLIC_KEY`, issue a key with
  `LICENSE_PRIVATE_KEY=... python scripts/license_keys.py issue --beds 250 --to "Customer" --company-id <id>`
  (the owner sees the id as `company_id` in `GET /api/v1/settings/license`; only that company can use the key), set
  `LICENSE_ENFORCED=true`. The owner enters the key once (API: `POST /api/v1/settings/license/activate`);
  the key fixes the maximum number of beds and cannot be edited or forged.

## Phone apps (iPhone / Android)

Needs an Expo account (free) and, for the stores, Apple Developer (₹ yearly) and Google Play accounts.
Build from `apps/mobile` with a profile from `eas.json`: `npx eas-cli build -p android --profile production`
(or `admin-production`, `preview`, `admin-preview`). Those profiles set `EXPO_PUBLIC_API_URL` and `EXPO_PUBLIC_APP_URL`;
also set `EXPO_PUBLIC_WEBSITE_URL` (EAS → Environment variables, or in `eas.json`). Any profile except `demo` and
`development` refuses to build if one of these is missing, not https or local, or if `EXPO_PUBLIC_DEMO=1`.
The `demo` profile is the only one that runs on built-in sample data. The Android app asks for no microphone permission.
`npx eas-cli init` links the app to an Expo project; that project id also switches on phone alerts for owners.
Until then, residents and the owner can use the web app on their phones. It is the same app.

## Not switched on yet (on purpose)

- **Online payment gateway:** residents pay by UPI to the owner's account and the owner confirms with the UTR.
  Razorpay can be added later (`PAYMENT_GATEWAY_PROVIDER`, keys, webhook secret).
- **Demo logins** (`admin/admin`, `0000000000`, `kitchen/kitchen`) exist only in the local demo database.
  The demo seed scripts refuse to run in production, and "demo pay" is disabled there.

## If something goes wrong

- API logs: Render → service → Logs. Every request line has a `request_id` that is also returned to the app
  (`X-Request-ID`), including on errors, so a resident can read it out to you.
- Is Firestore reachable? `GET /api/v1/health/deep` (owner sign-in or `X-Health-Key`).
- Roll back: Render → service → Deploys → pick the previous deploy → Rollback (the database is not rolled back).
- Database backups: Firestore: turn on scheduled backups or point-in-time recovery in the Google Cloud console
  (Firestore → Disaster recovery) before go-live. Postgres option: Render takes daily backups on paid database plans.
