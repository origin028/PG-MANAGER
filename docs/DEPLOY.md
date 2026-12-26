# Going live

## The live setup: Google Cloud Run (API) + Google Firestore (data) + Vercel (websites)

Since 26 Dec 2026 everything runs in the Google Cloud project `originliving-pg` (asia-south1, Mumbai):
API `https://pg-api-313719145314.asia-south1.run.app` (Cloud Run service `pg-api`), daily job `pg-daily`
(Cloud Scheduler, 09:00 IST), secrets in Secret Manager. Deploy: `infra/gcp/deploy_cloudrun_firestore.sh`
("Option A2" below). The old Render service and the old project `originpg` were retired the same day.

Going live for the first time? Follow [LAUNCH_CHECKLIST.md](LAUNCH_CHECKLIST.md): the steps only the owner can do, in order.

The API runs with `DATA_BACKEND=firestore`. There is no database server to run: residents, rooms, payments and the
(encrypted) ID photos are all in one Firestore database in a Google Cloud / Firebase project.

| Piece | Where | Folder / file |
|---|---|---|
| API (always on) and the daily job | Google Cloud Run, project `originliving-pg` | `apps/api`, `infra/gcp/deploy_cloudrun_firestore.sh` |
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

## Option A2: Google Cloud Run (Firestore)

This replaces Render. The API and its data are in one Google Cloud project, `originliving-pg` (region `asia-south1`,
Mumbai). One script, `infra/gcp/deploy_cloudrun_firestore.sh`, sets up the whole thing and is safe to re-run:

| Piece | What the script makes |
|---|---|
| Image | Artifact Registry repo `pg`; Cloud Build builds `apps/api` (`apps/api/.gcloudignore` keeps `.env`, `.venv`, tests and key files out of the upload) |
| API | Cloud Run service `pg-api`: exactly 1 instance (min 1, max 1), 1 vCPU, 512 MiB (`MEMORY=1Gi` to change), CPU always on, 40 requests at once, 120 s timeout, port 8000, public |
| Daily job | Cloud Run job `pg-daily` (`python -m app.tasks.firestore_jobs daily`, same image and settings), started by Cloud Scheduler `pg-daily-0900-ist` at `30 3 * * *` UTC = 09:00 IST |
| Accounts | `pg-api` (runtime): `roles/datastore.user` on the project and `roles/secretmanager.secretAccessor` on each mounted secret only. `pg-scheduler`: `roles/run.invoker` on the `pg-daily` job only. No key files; the default compute account is not used to run anything |

Why exactly one instance, always on: sign-in lockouts, per-IP rate limits and the queue of owner phone alerts
(`app/firestore_db/push.py`) live in the process's memory, and the ID-photo cleanup and owner-invite loops run in
the background. A second instance would split the limits; zero instances (or CPU only during requests) would
stop the background work. Cost: an always-on 1 vCPU instance is roughly US$40-50 a month in `asia-south1` before
the free tier; check cloud.google.com/run/pricing. Firestore uses Application Default Credentials from the
`pg-api` account (`firestore.Client()` with `GOOGLE_CLOUD_PROJECT`, database `(default)`): there is no
`GOOGLE_APPLICATION_CREDENTIALS` and the script refuses one.

**Visitor IP addresses.** Google's front end connects to the container from a link-local address and appends the
visitor's address to `X-Forwarded-For`. The script sets `FORWARDED_ALLOW_IPS=169.254.0.0/16,127.0.0.1` (never `*`):
uvicorn (`--proxy-headers`, 0.54) trusts only that hop and takes the right-most untrusted `X-Forwarded-For` entry,
which a visitor cannot forge. This holds for the `*.run.app` address and Cloud Run domain mappings. If a load
balancer or Firebase Hosting is ever put in front, its addresses must be added, or everyone shares one IP.

### Steps

1. `gcloud auth login <account>` with an account that is Owner of `originliving-pg` (or has Cloud Run Admin,
   Service Account Admin and User, Project IAM Admin, Secret Manager Admin, Artifact Registry Admin, Cloud Build
   Editor and Cloud Scheduler Admin).
2. Secrets, once each (the value is read from stdin, never shown or put on a command line; re-running adds a new
   version). Secret names equal the setting names:
   ```bash
   export ACCOUNT=<account> PROJECT=originliving-pg
   bash infra/gcp/put_secret.sh SECRET_KEY            # same value as Render keeps everyone signed in
   bash infra/gcp/put_secret.sh ENCRYPTION_KEY        # MUST be the same value as Render, or ID photos are lost
   bash infra/gcp/put_secret.sh ADMIN_REGISTRATION_SUPER_KEY   # or ADMIN_REGISTRATION_SUPER_KEY_HASH
   bash infra/gcp/put_secret.sh BREVO_API_KEY         # SMTP_PASSWORD / RESEND_API_KEY / MAILJET_* for other providers
   bash infra/gcp/put_secret.sh HEALTH_CHECK_KEY      # optional; also optional: ATTENDANCE_DEVICE_KEY,
                                                      # UPI_BANK_WEBHOOK_SECRET, SENTRY_DSN
   ```
   The deploy refuses to start if a required one is missing and prints only its name. Optional ones are mounted
   only when they exist. Razorpay keys are not used with Firestore and are not mounted.
3. Plain settings: `cp infra/gcp/cloudrun.env.example infra/gcp/cloudrun.env` (git-ignored) and replace every
   `<...>` (`APP_URL`, `STAFF_APP_URL`, `CORS_ORIGINS`, `UPI_PAYEE_VPA`, `UPI_PAYEE_NAME`,
   `RENT_BILLING_START_MONTH` (same as on Render), `OWNER_INVITE_EMAIL`, `EMAIL_PROVIDER` and its sender address).
   The script refuses placeholders, secrets, `CORS_ORIGINS=*` and a `GOOGLE_CLOUD_PROJECT` other than `PROJECT`.
4. Look first, then deploy:
   ```bash
   DRY_RUN=1 bash infra/gcp/deploy_cloudrun_firestore.sh   # prints every gcloud command, changes nothing
   bash infra/gcp/deploy_cloudrun_firestore.sh             # prints the service URL and a health check command
   ```
   If Cloud Build stops with a permission error on a brand-new project, its build account lacks a role: give
   `roles/cloudbuild.builds.builder` to the account named in the error, then re-run.
5. Firestore rules and indexes (from the repository root, firebase CLI):
   `firebase deploy --only firestore:rules,firestore:indexes --project originliving-pg`
6. Check: `curl -fsS <URL>/api/v1/health` (`"database":"firestore"`, `email` ok), then `/api/v1/health/deep` with
   `X-Health-Key`. Run the daily job once by hand: `gcloud run jobs execute pg-daily --region asia-south1 --wait`.
   In Cloud Run → `pg-api` → Logs, request lines show `ip=<visitor address>`, not one `169.254.x` for everyone.
7. Point the web app's `EXPO_PUBLIC_API_URL` at the new URL and redeploy it on Vercel.
8. **Switch off Render the same hour**: suspend the `pg-api` web service and all three Render cron jobs. They still
   read the old project, so leaving them on would send reminders from stale data. Delete them, and the old
   Firestore project, once the new setup has run cleanly for a while.

Re-running the script builds and deploys a new revision; secrets, accounts and the schedule are kept or updated.
Roll back: Cloud Run → `pg-api` → Revisions → send 100% of traffic to the previous one.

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

## Moving to a new Google Cloud project (once: `originpg` → `originliving-pg`)

The two projects belong to different Google accounts. `apps/api/scripts/copy_firestore_project.py` copies the whole
(default) Firestore database: every collection and subcollection, same document IDs, every value exactly (timestamps,
the encrypted ID photo bytes, references, which are rewritten to the new project). It prints collection names and
counts only, never contents. Run `--help` for every option.

**Before the move day**

- The API runs on the new project (Cloud Run, `infra/gcp/`) with the **same `SECRET_KEY` and `ENCRYPTION_KEY`** as
  on Render. Same `SECRET_KEY`: everyone stays signed in (sessions are stored in the `users` documents and are
  copied). Same `ENCRYPTION_KEY`: the copied ID photos can still be opened. A new key on either breaks that.
- The new project has the indexes and rules: `firebase deploy --only firestore:indexes,firestore:rules --project originliving-pg`.
- Phone apps built with `EXPO_PUBLIC_API_URL=https://pg-api-oenp.onrender.com` (`apps/mobile/eas.json`) stop working
  when Render is switched off. Ship a build with the new address first, or put the API behind your own domain.
- Sign in with both accounts on the machine that runs the copy, and rehearse with a dry run (it only reads):

```bash
gcloud auth login OLD_ACCOUNT@gmail.com        # owner (or Cloud Datastore Viewer) of originpg
gcloud auth login NEW_ACCOUNT@gmail.com        # owner (or Cloud Datastore User) of originliving-pg
cd apps/api
unset FIRESTORE_EMULATOR_HOST                  # if set, the script talks to the emulator (it says so in its first lines)
export SOURCE_TOKEN="$(gcloud auth print-access-token --account OLD_ACCOUNT@gmail.com)"
export TARGET_TOKEN="$(gcloud auth print-access-token --account NEW_ACCOUNT@gmail.com)"
python scripts/copy_firestore_project.py --source-project originpg --target-project originliving-pg
```

The tokens stay in environment variables, never on a command line or in the output. They last about an hour; run the
two `export` lines again to get new ones. (`--source-credentials` / `--target-credentials FILE` take a service-account
or authorized-user JSON file instead.)

**Move day** (about 15-30 minutes of downtime; pick a quiet hour and tell the residents)

1. **Freeze** the old API so nothing more is written to `originpg`: Render → `pg-api` → Settings → **Suspend Web
   Service**, and suspend the three cron jobs (`pg-kyc-deadlines`, `pg-kyc-reminders`, `pg-rent-reminders`).
   `https://pg-api-oenp.onrender.com/api/v1/health` must stop answering. Keep the new Cloud Run jobs paused too.
2. **Copy** (refreshing the tokens first):
   ```bash
   python scripts/copy_firestore_project.py --source-project originpg --target-project originliving-pg --apply
   ```
   It refuses when both projects are the same, or when the target already has documents. If it stops half way
   (exit code 3: expired token, network), get new tokens and run the same command with `--allow-nonempty`: it
   overwrites what was already copied, by ID, and carries on.
3. **Verify** every document (exit code 0 and `0 mismatches`):
   ```bash
   python scripts/copy_firestore_project.py --source-project originpg --target-project originliving-pg --verify-all
   ```
   Differences are listed by collection and document ID only (IDs that look like an email or phone are shown as a
   short hash). Fix the cause, run `--apply --allow-nonempty` again, then verify again.
4. **Switch the app addresses** to the Cloud Run URL: Vercel web app `EXPO_PUBLIC_API_URL` → redeploy; `CORS_ORIGINS`
   and `APP_URL` on the new API; `apps/mobile/eas.json` for the next phone builds. Resume the Cloud Run jobs. Check
   `/api/v1/health/deep` says `"firestore":"ok"`, sign in as the owner, and open a resident with an ID photo.
5. **Keep the old project read-only for a week**: leave Render suspended (resuming it would write to the old data),
   and in `originpg` → IAM remove the role of the service account the Render API used (or delete its key). The data
   stays readable by the owner account if something has to be compared or copied again.
6. **Then delete**: Render → delete `pg-api` and the cron jobs; and
   `gcloud projects delete originpg --account OLD_ACCOUNT@gmail.com` (Google keeps it restorable for 30 days). This
   removes everything else in that Firebase project too: check it holds nothing else you need. Turn on backups or
   point-in-time recovery for `originliving-pg` (Firestore → Disaster recovery).
7. `unset SOURCE_TOKEN TARGET_TOKEN`.

**What to copy.** Everything is copied by default. `--skip a,b` leaves out top-level collections (use the same
`--skip` with `--verify`). Only these are safe to leave out, and leaving them out gains little:

| Collection | What it is | Skipping it |
|---|---|---|
| `auth_counters` | sign-in attempt counters (rate limits) | safe: counters start again from zero |
| `health_checks` | the `/health/deep` ping document | safe |
| `enquiry_days` | per-day counters of website enquiries | safe: today's limit starts again |
| `password_otps`, `pending_registrations`, `pending_registration_photos` | one-time codes and unfinished sign-ups, valid minutes | safe after a freeze longer than 15 minutes; otherwise someone mid sign-up starts again |

Never skip: `users` (logins and their sessions), `login_index`, `reminder_log` (or reminders are sent twice),
`processed_webhook_events` and `expense_keys` (stop double processing), `summaries` and `payment_log`,
`resident_limits`, `device_tokens` (push notifications), or any business data (`residents`, `payments`,
`kyc_documents`, `rooms`, `beds`, ...).

## Staging: `pg-api-staging` next to production (same project, separate data, no real email)

`infra/gcp/deploy_staging.sh` runs the production image as a second Cloud Run service for testing, with
`ENVIRONMENT=staging` (all production checks still apply) and `infra/gcp/staging.env.example` (test values only):

- **Its own Firestore database** `staging` (`FIRESTORE_DATABASE`, created by the script if missing). The app, the
  daily job and every script get their client from `app/firestore_db/client.py`, so nothing on staging reads or
  writes production's `(default)` database. The script refuses `FIRESTORE_DATABASE=(default)`.
- **No email leaves it.** `EMAIL_PROVIDER=MOCK` is allowed only with `ENVIRONMENT=staging` (and in development):
  each email is written to the log as one line `[mock-mail] {"to": ..., "subject": ..., "body": ...}`, so a test
  can read sign-in codes and password links from Cloud Logging. Production refuses `MOCK` unless
  `ALLOW_EMAIL_DISABLED_IN_PRODUCTION=true`, and then mail is off and no email is ever logged.
- **No phone alerts** (`PUSH_PROVIDER=MOCK`), uploads on the instance's own disk (`STORAGE_BACKEND=local`), a UPI ID
  that is not a real account (`staging-test@upi`), zero to one instance, no daily job or scheduler.
- Secrets: production's, except no mail secret. To keep staging's sign-in tokens apart from production's, add
  `STAGING_SECRET_KEY` (and optionally `STAGING_ENCRYPTION_KEY`, `STAGING_ADMIN_REGISTRATION_SUPER_KEY`, ...) with
  `infra/gcp/put_secret.sh`; the script uses a `STAGING_<NAME>` secret instead of `<NAME>` whenever it exists.

```bash
# once: indexes and rules on the staging database (after the first deploy has created it)
firebase deploy --config firebase.staging.json --only firestore --project originliving-pg
# deploy (IMAGE = the tag production runs; leave it out to build this checkout); DRY_RUN=1 to preview
ACCOUNT=<google account> PROJECT=originliving-pg \
  IMAGE=asia-south1-docker.pkg.dev/originliving-pg/pg/api:<tag> bash infra/gcp/deploy_staging.sh
```

At its first start an empty staging database gets the owner login `staging-owner@example.com`; the "create your
password" link for it is in the log (`[mock-mail]`), as are all later codes and links.
