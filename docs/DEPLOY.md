# Going live

## Option A (chosen): Firebase / Google Cloud for the API, Vercel for the websites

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

## Option B: Render (API + database) and Vercel (websites)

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
Environment variable (Production): `EXPO_PUBLIC_API_URL` = `https://<api>` (no trailing slash).
Deploy, then the owner opens the link from their email (step 2.4).

## 4. Vercel: landing website

New Project → same repo → **Root Directory `apps/web`** (framework: Next.js).
Environment variables: `NEXT_PUBLIC_API_URL` = `https://<api>`, `NEXT_PUBLIC_APP_URL` = `https://<app domain>`.

## 5. After both are live

- Put both final Vercel addresses into `CORS_ORIGINS` on Render if they changed, and redeploy the API.
- In the app: **More → Properties** add the home(s), then **Rooms** add rooms (beds are created automatically).
- **Adding residents:** the owner enters only name, mobile and email (bed optional). The resident gets a
  welcome email with a code (valid 48 hours) to set their own password, signs in with email or mobile, and
  fills in their own details and KYC. If the owner hasn't verified their KYC within the deadline
  (Settings, default 7 days), their app access pauses automatically; the owner can switch it back on.
  The daily `pg-kyc-deadlines` cron sends a reminder 2 days before and the "access paused" email. New people can also
  apply themselves ("Join a home" in the app, or the enquiry form on the website).
- **More → Kitchen & meal passes** stays **off** unless the owner wants the food scan.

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
Build with `npx eas-cli build -p android` / `-p ios` from `apps/mobile` with `EXPO_PUBLIC_API_URL` set.
`npx eas-cli init` links the app to an Expo project; that project id also switches on phone alerts for owners.
Until then, residents and the owner can use the web app on their phones. It is the same app.

## Not switched on yet (on purpose)

- **Online payment gateway:** residents pay by UPI to the owner's account and the owner confirms with the UTR.
  Razorpay can be added later (`PAYMENT_GATEWAY_PROVIDER`, keys, webhook secret).
- **Demo logins** (`admin/admin`, `0000000000`, `kitchen/kitchen`) exist only in the local demo database.
  The demo seed scripts refuse to run in production, and "demo pay" is disabled there.

## If something goes wrong

- API logs: Render → service → Logs. Every request line has a `request_id` that is also returned to the app.
- Roll back: Render → service → Deploys → pick the previous deploy → Rollback (the database is not rolled back).
- Database backups: Render takes daily backups on paid database plans. Check the plan before go-live.
