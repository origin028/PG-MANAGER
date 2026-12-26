#!/usr/bin/env bash
# Deploys the API (DATA_BACKEND=firestore) to Google Cloud Run, replacing Render:
#   - Artifact Registry repo "pg" and an image built by Cloud Build from apps/api
#   - Cloud Run service "pg-api" (always one instance, CPU always on)
#   - Cloud Run job "pg-daily" (python -m app.tasks.firestore_jobs daily) + Cloud Scheduler at 09:00 IST
#   - two service accounts without key files: pg-api (runtime) and pg-scheduler (starts the job)
# Safe to re-run: existing resources are kept or updated in place. It never creates or prints secret values;
# put them in Secret Manager first with infra/gcp/put_secret.sh (see docs/DEPLOY.md, "Option A2").
#
#   ACCOUNT=<google account> PROJECT=originliving-pg [REGION=asia-south1] \
#   [ENV_FILE=infra/gcp/cloudrun.env] [DRY_RUN=1] bash infra/gcp/deploy_cloudrun_firestore.sh
#
# DRY_RUN=1 prints every gcloud command instead of running it (and assumes the required secrets exist).
# Firestore rules and indexes are deployed separately with the firebase CLI (see docs/DEPLOY.md).
set -euo pipefail

: "${PROJECT:?Set PROJECT (the Google Cloud project id, e.g. originliving-pg)}"
: "${ACCOUNT:?Set ACCOUNT (the Google account gcloud should use, see: gcloud auth list)}"
REGION="${REGION:-asia-south1}"
DRY_RUN="${DRY_RUN:-0}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/infra/gcp/cloudrun.env}"

SERVICE="pg-api"
JOB="pg-daily"
SCHEDULE_NAME="pg-daily-0900-ist"
SCHEDULE="30 3 * * *" # UTC = 09:00 IST
REPO="pg"
RUN_SA="pg-api@${PROJECT}.iam.gserviceaccount.com"
SCHED_SA="pg-scheduler@${PROJECT}.iam.gserviceaccount.com"
PORT="8000"            # apps/api/Dockerfile: EXPOSE 8000 / uvicorn --port ${PORT}; Cloud Run sets PORT to this
CPU="1"                # 1 vCPU: concurrency > 1 and CPU-always-on both need a whole vCPU
MEMORY="${MEMORY:-512Mi}" # Python + gRPC ~200 MB; a KYC upload is at most 5 photos x 740 KB, request bodies are capped
CONCURRENCY="40"       # = the anyio thread pool size that runs the app's sync endpoints
TIMEOUT="120s"         # slow phone uploads of ID photos
# Plain env var: cloud Run's front end connects from a link-local address, so trust only that and loopback.
# uvicorn then takes the right-most X-Forwarded-For entry not in this list = the visitor's IP as Google saw it.
FORWARDED_ALLOW_IPS="169.254.0.0/16,127.0.0.1"

# Secret settings (Secret Manager secret name = env var name). Never put these in the env file.
REQUIRED_SECRETS=(SECRET_KEY ENCRYPTION_KEY)   # + ADMIN_REGISTRATION_SUPER_KEY (or its _HASH) + the email secret
OPTIONAL_SECRETS=(HEALTH_CHECK_KEY ATTENDANCE_DEVICE_KEY UPI_BANK_WEBHOOK_SECRET SENTRY_DSN)
ALL_SECRET_NAMES=(SECRET_KEY ENCRYPTION_KEY ADMIN_REGISTRATION_SUPER_KEY ADMIN_REGISTRATION_SUPER_KEY_HASH
  HEALTH_CHECK_KEY ATTENDANCE_DEVICE_KEY UPI_BANK_WEBHOOK_SECRET UPI_BANK_API_KEY SENTRY_DSN
  BREVO_API_KEY SMTP_PASSWORD RESEND_API_KEY MAILJET_API_KEY MAILJET_SECRET_KEY
  RAZORPAY_KEY_ID RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET WHATSAPP_ACCESS_TOKEN DATABASE_URL)

say() { printf '\n==> %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# Every gcloud call goes through here: fixed account and project, no prompts. DRY_RUN prints instead.
gc() {
  if [ "$DRY_RUN" = "1" ]; then
    { printf '+ gcloud'; printf ' %q' "$@" --project="$PROJECT" --account="$ACCOUNT" --quiet; printf '\n'; } >&2
    return 0
  fi
  gcloud "$@" --project="$PROJECT" --account="$ACCOUNT" --quiet
}
# "Does it exist?" checks. In DRY_RUN they print and answer "no", so the create commands are shown too.
exists() {
  if [ "$DRY_RUN" = "1" ]; then gc "$@"; return 1; fi
  gc "$@" >/dev/null 2>&1
}
# Secret with at least one enabled version. In DRY_RUN: required ones "exist", optional ones too (shown mounted).
secret_ready() {
  if [ "$DRY_RUN" = "1" ]; then gc secrets versions describe latest --secret="$1" --format='value(state)'; return 0; fi
  [ "$(gc secrets versions describe latest --secret="$1" --format='value(state)' 2>/dev/null || true)" = "ENABLED" ]
}

command -v gcloud >/dev/null 2>&1 || [ "$DRY_RUN" = "1" ] || die "gcloud is not installed"

# ---------------------------------------------------------------------------
# 1. Plain settings from the env file (KEY=VALUE lines; # comments). Checked before anything is created.
# ---------------------------------------------------------------------------
[ -f "$ENV_FILE" ] || die "No env file at $ENV_FILE. Copy infra/gcp/cloudrun.env.example to infra/gcp/cloudrun.env and fill it in."
# Plain arrays (macOS ships bash 3.2: no associative arrays).
ENV_ORDER=()
ENV_VALS=()
env_index() { local i; [ "${#ENV_ORDER[@]}" -gt 0 ] || return 1; for i in "${!ENV_ORDER[@]}"; do [ "${ENV_ORDER[$i]}" = "$1" ] && { echo "$i"; return 0; }; done; return 1; }
env_has() { env_index "$1" >/dev/null; }
env_get() { local i; if i="$(env_index "$1")"; then printf '%s' "${ENV_VALS[$i]}"; fi; }
env_set() { local i; if i="$(env_index "$1")"; then ENV_VALS[i]="$2"; else ENV_ORDER+=("$1"); ENV_VALS+=("$2"); fi; }
while IFS= read -r line || [ -n "$line" ]; do
  line="${line%$'\r'}"
  [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
  [[ "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]] || die "Bad line in $ENV_FILE (want KEY=VALUE): ${line%%=*}"
  key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
  if [[ "$value" =~ ^\"(.*)\"$ ]] || [[ "$value" =~ ^\'(.*)\'$ ]]; then value="${BASH_REMATCH[1]}"; fi
  for s in "${ALL_SECRET_NAMES[@]}"; do
    [ "$key" = "$s" ] && die "$key is a secret: remove it from $ENV_FILE and use: bash infra/gcp/put_secret.sh $key"
  done
  case "$key" in PORT|K_SERVICE|K_REVISION|K_CONFIGURATION|CLOUD_RUN_JOB|CLOUD_RUN_EXECUTION|CLOUD_RUN_TASK_INDEX|CLOUD_RUN_TASK_ATTEMPT|CLOUD_RUN_TASK_COUNT|GOOGLE_APPLICATION_CREDENTIALS|FIRESTORE_EMULATOR_HOST)
    die "$key must not be set in $ENV_FILE (Cloud Run sets it, or it would bypass the service account)";;
  esac
  [[ "$value" == *"<"*">"* || "$value" == *CHANGE_ME* ]] && die "$key in $ENV_FILE still holds a placeholder"
  env_set "$key" "$value"
done < "$ENV_FILE"

fixed() { # key value: the script decides these; the env file may repeat them but not differ
  if env_has "$1" && [ "$(env_get "$1")" != "$2" ]; then die "$1 must be $2 (it is $(env_get "$1") in $ENV_FILE)"; fi
  env_set "$1" "$2"
}
fixed DATA_BACKEND firestore
fixed ENVIRONMENT production
fixed DEBUG false
fixed GOOGLE_CLOUD_PROJECT "$PROJECT"
fixed FORWARDED_ALLOW_IPS "$FORWARDED_ALLOW_IPS"

need() { [ -n "$(env_get "$1")" ] || die "$1 is required in $ENV_FILE"; }
for k in APP_URL CORS_ORIGINS UPI_PAYEE_VPA UPI_PAYEE_NAME RENT_BILLING_START_MONTH EMAIL_PROVIDER OWNER_INVITE_EMAIL; do need "$k"; done
case "$(env_get CORS_ORIGINS)" in *"*"*) die "CORS_ORIGINS must list exact addresses, never *";; esac
[[ "$(env_get RENT_BILLING_START_MONTH)" =~ ^[0-9]{4}-(0[1-9]|1[0-2])$ ]] || die "RENT_BILLING_START_MONTH must look like 2026-12"

# The email provider decides which extra secret(s) and sender address are needed.
EMAIL_PROVIDER="$(env_get EMAIL_PROVIDER | tr '[:lower:]' '[:upper:]')"
case "$EMAIL_PROVIDER" in
  BREVO)   need BREVO_FROM_EMAIL;   REQUIRED_SECRETS+=(BREVO_API_KEY) ;;
  SMTP)    need SMTP_HOST; need SMTP_USERNAME; need SMTP_FROM_EMAIL; REQUIRED_SECRETS+=(SMTP_PASSWORD) ;;
  RESEND)  need RESEND_FROM_EMAIL;  REQUIRED_SECRETS+=(RESEND_API_KEY) ;;
  MAILJET) need MAILJET_FROM_EMAIL; REQUIRED_SECRETS+=(MAILJET_API_KEY MAILJET_SECRET_KEY) ;;
  *) [ "$(env_get ALLOW_EMAIL_DISABLED_IN_PRODUCTION)" = "true" ] || die "EMAIL_PROVIDER must be BREVO, SMTP, RESEND or MAILJET" ;;
esac

# Env vars as YAML for --env-vars-file (it replaces ALL env vars, so the deploy is declarative).
WORK="$(mktemp -d "${TMPDIR:-/tmp}/pg-cloudrun.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
ENV_YAML="$WORK/env.yaml"
: > "$ENV_YAML"
for i in "${!ENV_ORDER[@]}"; do
  v="${ENV_VALS[$i]}"; v="${v//\\/\\\\}"; v="${v//\"/\\\"}"
  printf '%s: "%s"\n' "${ENV_ORDER[$i]}" "$v" >> "$ENV_YAML"
done

TAG="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo manual)"
if [ -n "$(git -C "$ROOT" status --porcelain -- apps/api 2>/dev/null || true)" ]; then TAG="${TAG}-dirty-$(date +%Y%m%d%H%M%S)"; fi
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/api:${TAG}"

if [ "$DRY_RUN" = "1" ]; then
  say "DRY RUN: nothing is changed. Plain settings that would be set (names only):"
  printf '  %s\n' "${ENV_ORDER[@]}" >&2
fi

# ---------------------------------------------------------------------------
# 2. Secrets must already exist (only names are ever printed)
# ---------------------------------------------------------------------------
say "Checking Secret Manager"
missing=()
for s in "${REQUIRED_SECRETS[@]}"; do secret_ready "$s" || missing+=("$s"); done
# The owner sign-up gate: the plain key, or only its SHA-256 hash (production refuses to start without one).
if secret_ready ADMIN_REGISTRATION_SUPER_KEY; then REQUIRED_SECRETS+=(ADMIN_REGISTRATION_SUPER_KEY)
elif secret_ready ADMIN_REGISTRATION_SUPER_KEY_HASH; then REQUIRED_SECRETS+=(ADMIN_REGISTRATION_SUPER_KEY_HASH)
else missing+=(ADMIN_REGISTRATION_SUPER_KEY); fi
if [ "${#missing[@]}" -gt 0 ]; then
  printf 'Missing secrets (no enabled version): %s\n' "${missing[*]}" >&2
  printf 'Add each with:  ACCOUNT=%s PROJECT=%s bash infra/gcp/put_secret.sh NAME   (value on stdin)\n' "$ACCOUNT" "$PROJECT" >&2
  exit 1
fi
MOUNTED=("${REQUIRED_SECRETS[@]}")
for s in "${OPTIONAL_SECRETS[@]}"; do secret_ready "$s" && MOUNTED+=("$s"); done
SECRETS_ARG=""
for s in "${MOUNTED[@]}"; do SECRETS_ARG+="${SECRETS_ARG:+,}${s}=${s}:latest"; done

# ---------------------------------------------------------------------------
# 3. Service accounts (no key files) and least-privilege roles
# ---------------------------------------------------------------------------
say "Service accounts"
exists iam service-accounts describe "$RUN_SA" ||
  gc iam service-accounts create pg-api --display-name="PG API (Cloud Run runtime)"
exists iam service-accounts describe "$SCHED_SA" ||
  gc iam service-accounts create pg-scheduler --display-name="PG daily job trigger (Cloud Scheduler)"
# Firestore read/write only. Project level is the narrowest scope Firestore IAM offers.
gc projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$RUN_SA" \
  --role=roles/datastore.user --condition=None >/dev/null
# Secret access per secret, not project-wide.
for s in "${MOUNTED[@]}"; do
  gc secrets add-iam-policy-binding "$s" --member="serviceAccount:$RUN_SA" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done

# ---------------------------------------------------------------------------
# 4. Image
# ---------------------------------------------------------------------------
say "Container registry"
exists artifacts repositories describe "$REPO" --location="$REGION" ||
  gc artifacts repositories create "$REPO" --repository-format=docker --location="$REGION" \
    --description="PG API images"

say "Building the API image with Cloud Build ($TAG)"
# apps/api/.gcloudignore keeps .env, .venv, tests and key files out of the upload.
gc builds submit "$ROOT/apps/api" --tag="$IMAGE"

# ---------------------------------------------------------------------------
# 5. API service
# ---------------------------------------------------------------------------
say "Cloud Run service $SERVICE"
# Exactly one instance, always: login lockouts, per-IP rate limits and the queue of owner phone alerts
# (app/firestore_db/push.py) live in the process's memory, and the KYC cleanup and owner-invite loops run
# in the background. A second instance would split the limits; zero would stop the background work.
# --no-cpu-throttling keeps CPU on between requests so those background threads and loops actually run.
gc run deploy "$SERVICE" --image="$IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --env-vars-file="$ENV_YAML" --set-secrets="$SECRETS_ARG" \
  --port="$PORT" --cpu="$CPU" --memory="$MEMORY" --concurrency="$CONCURRENCY" --timeout="$TIMEOUT" \
  --min-instances=1 --max-instances=1 --no-cpu-throttling --cpu-boost --execution-environment=gen2 \
  --ingress=all --allow-unauthenticated

# ---------------------------------------------------------------------------
# 6. Daily job + scheduler
# ---------------------------------------------------------------------------
say "Cloud Run job $JOB"
gc run jobs deploy "$JOB" --image="$IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --env-vars-file="$ENV_YAML" --set-secrets="$SECRETS_ARG" \
  --command=python --args=-m,app.tasks.firestore_jobs,daily \
  --cpu=1 --memory="$MEMORY" --tasks=1 --max-retries=1 --task-timeout=1800s
# Only the scheduler's account may start this one job.
gc run jobs add-iam-policy-binding "$JOB" --region="$REGION" \
  --member="serviceAccount:$SCHED_SA" --role=roles/run.invoker >/dev/null

say "Cloud Scheduler $SCHEDULE_NAME ($SCHEDULE UTC = 09:00 IST)"
RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT}/locations/${REGION}/jobs/${JOB}:run"
verb=create
exists scheduler jobs describe "$SCHEDULE_NAME" --location="$REGION" && verb=update
gc scheduler jobs "$verb" http "$SCHEDULE_NAME" --location="$REGION" \
  --schedule="$SCHEDULE" --time-zone="Etc/UTC" --uri="$RUN_URI" --http-method=POST \
  --oauth-service-account-email="$SCHED_SA" --attempt-deadline=180s >/dev/null

# ---------------------------------------------------------------------------
# 7. Result
# ---------------------------------------------------------------------------
if [ "$DRY_RUN" = "1" ]; then
  gc run services describe "$SERVICE" --region="$REGION" --format='value(status.url)'
  URL="https://pg-api-XXXXXXXXXX.${REGION}.run.app"
else
  URL="$(gc run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
fi
echo
echo "Service URL:  $URL"
echo "Health check: curl -fsS $URL/api/v1/health"
