#!/usr/bin/env bash
# Deploys a STAGING copy of the API next to production, in the same Google Cloud project:
#   - Cloud Run service "pg-api-staging" (scales to zero, at most one instance)
#   - its own Firestore database "staging" (created if missing); production's "(default)" is never used
#   - ENVIRONMENT=staging: every production check still applies, except that EMAIL_PROVIDER=MOCK is allowed.
#     No email is delivered: each one is logged as one line "[mock-mail] {"to","subject","body"}" (codes, links).
#     PUSH_PROVIDER=MOCK sends no phone alerts. Uploads stay on the instance's disk (STORAGE_BACKEND=local).
#   - no daily job and no scheduler
# Same image as production: pass the production image as IMAGE=, or leave it out to build one from this checkout.
#
#   ACCOUNT=<google account> PROJECT=originliving-pg [REGION=asia-south1] \
#   [IMAGE=asia-south1-docker.pkg.dev/originliving-pg/pg/api:<tag>] \
#   [ENV_FILE=infra/gcp/staging.env] [DRY_RUN=1] bash infra/gcp/deploy_staging.sh
#
# Secrets: the same Secret Manager secrets as production (SECRET_KEY, ENCRYPTION_KEY, ADMIN_REGISTRATION_SUPER_KEY
# or its _HASH; HEALTH_CHECK_KEY etc. when present), but no mail secret. For each one a secret named STAGING_<NAME>
# is used instead when it exists (bash infra/gcp/put_secret.sh STAGING_SECRET_KEY), which keeps staging's sign-in
# tokens separate from production's. DRY_RUN=1 prints every gcloud command instead of running it.
# Firestore indexes must be deployed to the staging database too (see docs/DEPLOY.md, "Staging").
set -euo pipefail

: "${PROJECT:?Set PROJECT (the Google Cloud project id, e.g. originliving-pg)}"
: "${ACCOUNT:?Set ACCOUNT (the Google account gcloud should use, see: gcloud auth list)}"
REGION="${REGION:-asia-south1}"
DRY_RUN="${DRY_RUN:-0}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [ -z "${ENV_FILE:-}" ]; then
  ENV_FILE="$ROOT/infra/gcp/staging.env"
  [ -f "$ENV_FILE" ] || ENV_FILE="$ROOT/infra/gcp/staging.env.example"
fi
IMAGE="${IMAGE:-}"

SERVICE="pg-api-staging"
REPO="pg"
RUN_SA="pg-api@${PROJECT}.iam.gserviceaccount.com"   # production's runtime account (Firestore + its secrets)
PORT="8000"
CPU="1"
MEMORY="${MEMORY:-512Mi}"
CONCURRENCY="40"
TIMEOUT="120s"
FORWARDED_ALLOW_IPS="169.254.0.0/16,127.0.0.1"

REQUIRED_SECRETS=(SECRET_KEY ENCRYPTION_KEY)   # + ADMIN_REGISTRATION_SUPER_KEY (or its _HASH); no mail secret
OPTIONAL_SECRETS=(HEALTH_CHECK_KEY ATTENDANCE_DEVICE_KEY UPI_BANK_WEBHOOK_SECRET SENTRY_DSN)
ALL_SECRET_NAMES=(SECRET_KEY ENCRYPTION_KEY ADMIN_REGISTRATION_SUPER_KEY ADMIN_REGISTRATION_SUPER_KEY_HASH
  HEALTH_CHECK_KEY ATTENDANCE_DEVICE_KEY UPI_BANK_WEBHOOK_SECRET UPI_BANK_API_KEY SENTRY_DSN
  BREVO_API_KEY SMTP_PASSWORD RESEND_API_KEY MAILJET_API_KEY MAILJET_SECRET_KEY
  RAZORPAY_KEY_ID RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET WHATSAPP_ACCESS_TOKEN DATABASE_URL)

# Helpers: the same as in deploy_cloudrun_firestore.sh.
say() { printf '\n==> %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
gc() {
  if [ "$DRY_RUN" = "1" ]; then
    { printf '+ gcloud'; printf ' %q' "$@" --project="$PROJECT" --account="$ACCOUNT" --quiet; printf '\n'; } >&2
    return 0
  fi
  gcloud "$@" --project="$PROJECT" --account="$ACCOUNT" --quiet
}
exists() {
  if [ "$DRY_RUN" = "1" ]; then gc "$@"; return 1; fi
  gc "$@" >/dev/null 2>&1
}
secret_ready() {
  if [ "$DRY_RUN" = "1" ]; then gc secrets versions describe latest --secret="$1" --format='value(state)'; return 0; fi
  [ "$(gc secrets versions describe latest --secret="$1" --format='value(state)' 2>/dev/null || true)" = "ENABLED" ]
}
# In DRY_RUN the STAGING_ copies are shown as checked but taken as missing, so the shared names are shown mounted.
staging_secret_ready() {
  if [ "$DRY_RUN" = "1" ]; then secret_ready "STAGING_$1"; return 1; fi
  secret_ready "STAGING_$1"
}

command -v gcloud >/dev/null 2>&1 || [ "$DRY_RUN" = "1" ] || die "gcloud is not installed"

# ---------------------------------------------------------------------------
# 1. Plain settings
# ---------------------------------------------------------------------------
[ -f "$ENV_FILE" ] || die "No env file at $ENV_FILE"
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
    [ "$key" = "$s" ] && die "$key is a secret: remove it from $ENV_FILE"
  done
  case "$key" in PORT|K_SERVICE|K_REVISION|K_CONFIGURATION|CLOUD_RUN_JOB|CLOUD_RUN_EXECUTION|CLOUD_RUN_TASK_INDEX|CLOUD_RUN_TASK_ATTEMPT|CLOUD_RUN_TASK_COUNT|GOOGLE_APPLICATION_CREDENTIALS|FIRESTORE_EMULATOR_HOST)
    die "$key must not be set in $ENV_FILE";;
  # Production-only ways around the mail and bucket rules make no sense here.
  ALLOW_EMAIL_DISABLED_IN_PRODUCTION|GCS_BUCKET) die "$key must not be set for staging";;
  esac
  [[ "$value" == *"<"*">"* || "$value" == *CHANGE_ME* ]] && die "$key in $ENV_FILE still holds a placeholder"
  env_set "$key" "$value"
done < "$ENV_FILE"

fixed() {
  if env_has "$1" && [ "$(env_get "$1")" != "$2" ]; then die "$1 must be $2 (it is $(env_get "$1") in $ENV_FILE)"; fi
  env_set "$1" "$2"
}
fixed DATA_BACKEND firestore
fixed ENVIRONMENT staging
fixed DEBUG false
fixed GOOGLE_CLOUD_PROJECT "$PROJECT"
fixed FORWARDED_ALLOW_IPS "$FORWARDED_ALLOW_IPS"
fixed EMAIL_PROVIDER MOCK
fixed PUSH_PROVIDER MOCK
fixed STORAGE_BACKEND local
DATABASE="$(env_get FIRESTORE_DATABASE)"
DATABASE="${DATABASE:-staging}"
case "$DATABASE" in "(default)"|default|"") die "FIRESTORE_DATABASE must be staging's own database, never production's (default)";; esac
[[ "$DATABASE" =~ ^[a-z][a-z0-9-]{3,62}$ ]] || die "FIRESTORE_DATABASE must look like: staging"
env_set FIRESTORE_DATABASE "$DATABASE"

need() { [ -n "$(env_get "$1")" ] || die "$1 is required in $ENV_FILE"; }
for k in APP_URL CORS_ORIGINS UPI_PAYEE_VPA UPI_PAYEE_NAME RENT_BILLING_START_MONTH; do need "$k"; done
case "$(env_get CORS_ORIGINS)" in *"*"*) die "CORS_ORIGINS must list exact addresses, never *";; esac
[[ "$(env_get RENT_BILLING_START_MONTH)" =~ ^[0-9]{4}-(0[1-9]|1[0-2])$ ]] || die "RENT_BILLING_START_MONTH must look like 2026-12"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/pg-staging.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
ENV_YAML="$WORK/env.yaml"
: > "$ENV_YAML"
for i in "${!ENV_ORDER[@]}"; do
  v="${ENV_VALS[$i]}"; v="${v//\\/\\\\}"; v="${v//\"/\\\"}"
  printf '%s: "%s"\n' "${ENV_ORDER[$i]}" "$v" >> "$ENV_YAML"
done

if [ "$DRY_RUN" = "1" ]; then
  say "DRY RUN: nothing is changed. Settings that would be set:"
  sed 's/^/  /' "$ENV_YAML" >&2
fi

# ---------------------------------------------------------------------------
# 2. Secrets (only names are ever printed)
# ---------------------------------------------------------------------------
say "Checking Secret Manager"
SECRETS_ARG=""
MOUNTED_SOURCES=()
mount() { # env var name -> its STAGING_ copy when there is one, else the shared secret
  local src="$1"
  if staging_secret_ready "$1"; then src="STAGING_$1"; fi
  SECRETS_ARG+="${SECRETS_ARG:+,}$1=${src}:latest"
  MOUNTED_SOURCES+=("$src")
  printf '  %s <- %s\n' "$1" "$src" >&2
}
missing=()
for s in "${REQUIRED_SECRETS[@]}"; do
  if staging_secret_ready "$s" || secret_ready "$s"; then mount "$s"; else missing+=("$s"); fi
done
if staging_secret_ready ADMIN_REGISTRATION_SUPER_KEY || secret_ready ADMIN_REGISTRATION_SUPER_KEY; then mount ADMIN_REGISTRATION_SUPER_KEY
elif staging_secret_ready ADMIN_REGISTRATION_SUPER_KEY_HASH || secret_ready ADMIN_REGISTRATION_SUPER_KEY_HASH; then mount ADMIN_REGISTRATION_SUPER_KEY_HASH
else missing+=(ADMIN_REGISTRATION_SUPER_KEY); fi
[ "${#missing[@]}" -eq 0 ] || die "Missing secrets (no enabled version): ${missing[*]}"
for s in "${OPTIONAL_SECRETS[@]}"; do
  if staging_secret_ready "$s" || secret_ready "$s"; then mount "$s"; fi
done

# ---------------------------------------------------------------------------
# 3. Runtime account: production's pg-api (Firestore access covers every database of the project)
# ---------------------------------------------------------------------------
say "Service account"
exists iam service-accounts describe "$RUN_SA" ||
  [ "$DRY_RUN" = "1" ] || die "$RUN_SA does not exist: run infra/gcp/deploy_cloudrun_firestore.sh first"
for s in "${MOUNTED_SOURCES[@]}"; do
  gc secrets add-iam-policy-binding "$s" --member="serviceAccount:$RUN_SA" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done

# ---------------------------------------------------------------------------
# 4. Staging's own Firestore database
# ---------------------------------------------------------------------------
say "Firestore database $DATABASE"
exists firestore databases describe --database="$DATABASE" ||
  gc firestore databases create --database="$DATABASE" --location="$REGION" --type=firestore-native

# ---------------------------------------------------------------------------
# 5. Image: production's, or a new build of this checkout
# ---------------------------------------------------------------------------
if [ -n "$IMAGE" ]; then
  say "Using image $IMAGE"
  [[ "$IMAGE" == "${REGION}-docker.pkg.dev/${PROJECT}/"* ]] || die "IMAGE must be in ${REGION}-docker.pkg.dev/${PROJECT}/"
  if [ "$DRY_RUN" = "1" ]; then gc artifacts docker images describe "$IMAGE"
  else gc artifacts docker images describe "$IMAGE" >/dev/null || die "No such image: $IMAGE"; fi
else
  TAG="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo manual)"
  if [ -n "$(git -C "$ROOT" status --porcelain -- apps/api 2>/dev/null || true)" ]; then TAG="${TAG}-dirty-$(date +%Y%m%d%H%M%S)"; fi
  IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/api:${TAG}"
  say "Building the API image with Cloud Build ($TAG)"
  exists artifacts repositories describe "$REPO" --location="$REGION" ||
    gc artifacts repositories create "$REPO" --repository-format=docker --location="$REGION" --description="PG API images"
  gc builds submit "$ROOT/apps/api" --tag="$IMAGE"
fi

# ---------------------------------------------------------------------------
# 6. Staging service
# ---------------------------------------------------------------------------
say "Cloud Run service $SERVICE"
# Zero to one instance: nobody depends on it, so it may sleep; one at most keeps the in-memory limits whole.
gc run deploy "$SERVICE" --image="$IMAGE" --region="$REGION" \
  --service-account="$RUN_SA" \
  --env-vars-file="$ENV_YAML" --set-secrets="$SECRETS_ARG" \
  --port="$PORT" --cpu="$CPU" --memory="$MEMORY" --concurrency="$CONCURRENCY" --timeout="$TIMEOUT" \
  --min-instances=0 --max-instances=1 --cpu-boost --execution-environment=gen2 \
  --ingress=all --allow-unauthenticated \
  --labels=environment=staging

if [ "$DRY_RUN" = "1" ]; then
  gc run services describe "$SERVICE" --region="$REGION" --format='value(status.url)'
  URL="https://pg-api-staging-XXXXXXXXXX.${REGION}.run.app"
else
  URL="$(gc run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')"
fi
echo
echo "Staging URL:  $URL"
echo "Health check: curl -fsS $URL/api/v1/health"
echo "Emails:       gcloud logging read 'resource.labels.service_name=\"$SERVICE\" AND textPayload:\"[mock-mail]\"' --project=$PROJECT --account=$ACCOUNT --limit=20 --format='value(textPayload)'"
