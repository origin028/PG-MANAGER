#!/usr/bin/env bash
# Deploys the API in DATA_BACKEND=firestore mode: Cloud Run (API only) + Firestore, no Cloud SQL,
# no Cloud Storage bucket. This is the "₹0" demo deploy. Safe to re-run.
#
#   SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USERNAME=... SMTP_PASSWORD=... SMTP_FROM_EMAIL=... \
#   CORS_ORIGINS="https://<web app>" APP_URL="https://<web app>" [STAFF_APP_URL="https://<staff web app>"] \
#   OWNER_INVITE_EMAIL="<the owner's own email address>" \
#   bash infra/firebase/deploy_firestore.sh
#
# The owner gets an email with a link to create their own password. No password is generated or shown here.
set -euo pipefail

PROJECT="${PROJECT:-originpg}"
REGION="${REGION:-asia-south1}"
SERVICE="pg-api"
SA_NAME="pg-api"
REPO="pg"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TAG="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%s)"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/api:${TAG}"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"

say() { printf "\n==> %s\n" "$*"; }
need() { [ -n "${!1:-}" ] || { echo "Missing $1 (see the top of this script)."; exit 1; }; }
for v in SMTP_HOST SMTP_PORT SMTP_USERNAME SMTP_PASSWORD SMTP_FROM_EMAIL CORS_ORIGINS APP_URL OWNER_INVITE_EMAIL; do need "$v"; done

gcloud config set project "$PROJECT" >/dev/null

say "Enabling Google Cloud services (Firestore already on)"
gcloud services enable run.googleapis.com secretmanager.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com iam.googleapis.com firestore.googleapis.com

say "Container registry"
gcloud artifacts repositories describe "$REPO" --location "$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location "$REGION" --description "PG API images"

say "Service account for the API"
gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "$SA_NAME" --display-name "PG API (Cloud Run)"
for role in roles/datastore.user roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" --role "$role" --condition=None >/dev/null
done

put_secret() { # name value [update]
  if gcloud secrets describe "$1" >/dev/null 2>&1; then
    if [ "${3:-}" = "update" ]; then printf "%s" "$2" | gcloud secrets versions add "$1" --data-file=- >/dev/null; fi
  else
    printf "%s" "$2" | gcloud secrets create "$1" --replication-policy automatic --data-file=- >/dev/null
  fi
}
rand() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
say "Secrets (5 of them: stays inside Secret Manager's free 6-secret tier)"
put_secret SECRET_KEY "$(rand 48)"
put_secret ENCRYPTION_KEY "$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
put_secret ADMIN_REGISTRATION_SUPER_KEY "$(rand 24)"
put_secret ATTENDANCE_DEVICE_KEY "$(rand 24)"
put_secret SMTP_PASSWORD "$SMTP_PASSWORD" update

say "Building the API image (Cloud Build)"
gcloud builds submit "$ROOT/apps/api" --tag "$IMAGE"

ENVS="^|^ENVIRONMENT=production|DEBUG=false|DATA_BACKEND=firestore|STORAGE_BACKEND=local|EMAIL_PROVIDER=SMTP"
ENVS+="|SMTP_HOST=${SMTP_HOST}|SMTP_PORT=${SMTP_PORT}|SMTP_USERNAME=${SMTP_USERNAME}|SMTP_FROM_EMAIL=${SMTP_FROM_EMAIL}"
ENVS+="|SMTP_FROM_NAME=${SMTP_FROM_NAME:-Origin Living}|APP_URL=${APP_URL}|STAFF_APP_URL=${STAFF_APP_URL:-}|CORS_ORIGINS=${CORS_ORIGINS}"
ENVS+="|PUSH_PROVIDER=EXPO|LICENSE_ENFORCED=false|FORWARDED_ALLOW_IPS=169.254.0.0/16,127.0.0.1|GOOGLE_CLOUD_PROJECT=${PROJECT}"
SECRETS="SECRET_KEY=SECRET_KEY:latest,ENCRYPTION_KEY=ENCRYPTION_KEY:latest"
SECRETS+=",ADMIN_REGISTRATION_SUPER_KEY=ADMIN_REGISTRATION_SUPER_KEY:latest,ATTENDANCE_DEVICE_KEY=ATTENDANCE_DEVICE_KEY:latest"
SECRETS+=",SMTP_PASSWORD=SMTP_PASSWORD:latest"
COMMON=(--image "$IMAGE" --region "$REGION" --service-account "$SA"
        --set-env-vars "$ENVS" --set-secrets "$SECRETS" --memory 512Mi)

say "API service (Cloud Run) - scales to zero, so it costs nothing when nobody's using it"
gcloud run deploy "$SERVICE" "${COMMON[@]}" --allow-unauthenticated --min-instances 0 --max-instances 1 \
  --cpu 1 --concurrency 40 --timeout 60 --port 8000

# In a job, not at API startup: Cloud Run only gives the API processor time while it answers requests.
say "Inviting the owner (creates the owner login if there is none; emails each address once)"
gcloud run jobs deploy pg-seed "${COMMON[@]}" \
  --set-env-vars "${ENVS}|OWNER_INVITE_EMAIL=${OWNER_INVITE_EMAIL}|OWNER_INVITE_USER_ID=${OWNER_INVITE_USER_ID:-}|OWNER_INVITE_RESEND=${OWNER_INVITE_RESEND:-}" \
  --command python --args "scripts/bootstrap_firestore.py" --max-retries 1 --task-timeout 300 >/dev/null
gcloud run jobs execute pg-seed --region "$REGION" --wait

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"
say "Done"
echo "API:    ${URL}"
echo "Health: ${URL}/api/v1/health/live"
echo "The owner opens the link in their email and creates their password. No email after a few minutes? Check"
echo "spam and the pg-seed job's log, then run this again with OWNER_INVITE_RESEND=\"$(date +%F)\", or tap"
echo "'Forgot password?' on the staff sign-in page."
echo "Next: set EXPO_PUBLIC_API_URL=${URL} and remove EXPO_PUBLIC_DEMO on Vercel, then redeploy the web app."
