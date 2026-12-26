# Launch checklist: the steps only you can do

In this order. Each step says how to know it worked. Details for each setting are in `docs/DEPLOY.md`.

## 1. Before anything goes live

1. **Make the GitHub repository private.** GitHub → the repository → Settings → General → Danger zone →
   Change visibility → Private. Worked: opening the repository's address in a private browser window shows 404.
2. **Change the owner password and rotate anything that may have been exposed.** The repository was public,
   so treat as known: the old owner password, `SECRET_KEY`, any SMTP/Brevo password or API key, Razorpay keys,
   and any Google service account key that was ever in a file. Make new ones, put them only in Render's settings,
   and delete the old ones at each provider. (Changing `SECRET_KEY` signs everyone out once and makes old
   password links unusable. That is expected.)
3. **Keep `ENCRYPTION_KEY` safe, separately.** ID photos are encrypted with it. Without it they can never be
   opened again. Store a copy outside Render (a password manager the business controls), and never change it
   without re-encrypting the photos first.

## 2. Firebase / Google Cloud

4. **Deploy the Firestore rules**, from the repository root:
   `firebase deploy --only firestore:rules,firestore:indexes --project <project-id>`.
   The rules deny every app and browser; the server is not affected (it uses a service account).
   Worked: Firebase console → Firestore → Rules → Rules playground: an unauthenticated read of `residents/x` is denied.
5. **Turn on billing with a budget alert** (Google Cloud → Billing → Budgets & alerts), for example ₹1,000 a
   month with alerts at 50% and 90%. The free tier is 50,000 reads a day; at 1,000 residents the app should stay
   well under it, and the alert tells you if it doesn't.
6. **Daily backups, and test one restore.** Firestore → Disaster recovery → a daily backup schedule (keep at
   least 7 days). Then restore one backup into a new, separate database and open a few records there.

## 3. Google Cloud Run (the API)

The API moves from Render to Cloud Run in the project `originliving-pg`. `docs/DEPLOY.md`, "Option A2", has the details.
Render is the old setup: switch it off when the new one works (step 10), delete it later.

7. **Put the secrets in Secret Manager**, one at a time, with `bash infra/gcp/put_secret.sh NAME` (it asks for the
   value without showing it): `SECRET_KEY`, `ENCRYPTION_KEY` (**the same value as on Render**, or ID photos can never
   be opened), `ADMIN_REGISTRATION_SUPER_KEY`, `BREVO_API_KEY`, and optionally `HEALTH_CHECK_KEY`. Never put them in
   a file in the repository.
8. **Fill in the plain settings**: copy `infra/gcp/cloudrun.env.example` to `infra/gcp/cloudrun.env` and replace
   every `<...>`. The server refuses to start in production without these, on purpose:
   - `UPI_PAYEE_VPA` and `UPI_PAYEE_NAME`: the business's own UPI ID and name.
   - `RENT_BILLING_START_MONTH` (`YYYY-MM`): the first month whose unpaid rent the app counts. Keep the value Render
     had. For a first launch use the month the app goes live; an earlier month asks residents for rent they may
     have paid you outside the app.
   - `APP_URL`, `STAFF_APP_URL`, `CORS_ORIGINS`, `OWNER_INVITE_EMAIL`, `EMAIL_PROVIDER=BREVO`, `BREVO_FROM_EMAIL`.
   The script itself sets `DATA_BACKEND=firestore`, `ENVIRONMENT=production` and `FORWARDED_ALLOW_IPS`.
9. **Deploy**: `DRY_RUN=1 bash infra/gcp/deploy_cloudrun_firestore.sh` (shows what it will do), then the same
   without `DRY_RUN=1`, with `ACCOUNT=<your Google account>` and `PROJECT=originliving-pg` set. It makes the API
   (always exactly one copy running, so it never sleeps) and the daily job `pg-daily`, run by Cloud Scheduler at
   9:00 am India time (`30 3 * * *` UTC). The job sends rent and KYC reminders and tells residents whose KYC deadline
   passed; running it twice in a day sends nothing extra. Then deploy the Firestore rules and indexes:
   `firebase deploy --only firestore:rules,firestore:indexes --project originliving-pg`.
10. **Check the server, then switch Render off.** `<URL>/api/v1/health` (the script prints the URL): `email` should
    be `ok`. Then `<URL>/api/v1/health/deep` with header `X-Health-Key: <HEALTH_CHECK_KEY>` should say Firestore is
    reachable. In Cloud Run → `pg-api` → Logs, request lines should show real visitor IP addresses (`ip=...`), not
    the same `169.254.x` for everyone (if they do, tell the developer: rate limits would then treat everyone as one
    person). Point the web app at the new URL (`EXPO_PUBLIC_API_URL` on Vercel). Then, the same hour, suspend the
    Render API and its three cron jobs: they still read the old database and would send reminders from old data.
    Delete them, and the old Firebase project, after a week or two of the new setup running cleanly.
11. **Confirm the UPI ID with a ₹1 payment.** Sign in as a test resident, pay ₹1 with UPI, and check that it
    arrives in the business's bank account under the right name. Then confirm it in the app.

## 4. Vercel (the web app and the website)

12. **`EXPO_PUBLIC_DEMO` must not be set** in the web app's production environment. Builds now fail on purpose
    if it is `1`, or if `EXPO_PUBLIC_API_URL`, `EXPO_PUBLIC_APP_URL` or `EXPO_PUBLIC_WEBSITE_URL` is missing or local.
13. **Fill in the legal pages.** `/privacy` and `/terms` on the website are drafts with `[PLACEHOLDER]`s (company
    name, address, contact, grievance officer, how long data is kept). Have a lawyer review them before launch.

## 5. Moving existing data (once)

14. **Back up first** (step 6), then run the migration as a dry run. It changes nothing and prints counts only:
    `python scripts/migrate_launch_hardening.py`
15. **Read the dry run.** Especially: passwords still equal to the phone number, duplicate sign-in names
    (resolve those by hand), beds with two people, and the unpaid rent it would store per home. If the rent
    total looks wrong, `RENT_BILLING_START_MONTH` is wrong: fix it before going on.
16. **Apply it:** `python scripts/migrate_launch_hardening.py --apply --project <project-id>`. It is safe to run
    again if it stops halfway. To email residents whose phone-number password was replaced a link to choose
    their own, add `--send-links` (at most 50 per run by default).
17. **Check the totals.** `python -m app.tasks.firestore_summaries rebuild` (a dry run) must report no mismatches.

## 6. Real phones

18. **Test on a real Android phone and a real iPhone**, as owner and as a resident: sign-in, sign-out, UPI
    payment (opens the UPI app with the right payee and amount), camera for KYC and complaints, owner alerts
    arriving as notifications, and the fingerprint/face lock (phone PIN as fallback). Android alerts need
    `google-services.json` from the Firebase console in the app build.
    Once every resident's phone runs the new app (the one that asks "I agree" before ID photos), turn on
    `REQUIRE_ID_PHOTO_CONSENT=true` on Render, so ID photos sent without that consent are refused.

## 7. Open gradually

19. **Pilot with one PG and 20 to 50 residents for one full rent cycle.** Compare the app's "Who owes" and
    Finance with your own records at the end of the month.
20. **Then open the other PGs in groups**, watching the Firebase usage page and Render logs after each group.

## 8. Rolling back

- **Code:** Render → the API → Events → the previous deploy → Rollback. Screens added in this release
  (expenses, paging) then show an error; everything else keeps working.
- **Data:** the migration only adds data (stored rent bills, opening deposit entries, encrypted photo copies,
  summaries) and replaces phone-number passwords. To undo it completely, restore the backup from step 14.
  Anything residents did after that backup is then lost, so prefer rolling back code only.
- **Unpaid rent wrong for everyone:** set `RENT_BILLING_START_MONTH` correctly. Bills already stored for earlier
  months stay, so cancel them in the app, or restore the backup.
