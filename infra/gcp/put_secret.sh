#!/usr/bin/env bash
# Adds a new version of one Secret Manager secret, creating the secret if needed. The value is read from
# stdin (typed with no echo when stdin is a terminal) and never printed or put on a command line.
#
#   ACCOUNT=<google account> PROJECT=originliving-pg bash infra/gcp/put_secret.sh SECRET_KEY
#   python3 -c 'import secrets;print(secrets.token_urlsafe(48))' | ACCOUNT=... PROJECT=... bash infra/gcp/put_secret.sh SECRET_KEY
#
# One trailing newline is removed. Re-running adds a new version; the API reads ":latest" at its next deploy.
# ENCRYPTION_KEY must be the SAME value as the old deployment, or existing ID photos can never be opened.
set -euo pipefail

NAME="${1:-}"
: "${PROJECT:?Set PROJECT}"
: "${ACCOUNT:?Set ACCOUNT}"
[[ "$NAME" =~ ^[A-Z][A-Z0-9_]{1,99}$ ]] || { echo "Usage: put_secret.sh NAME   (NAME like SECRET_KEY)" >&2; exit 2; }

gc() { gcloud "$@" --project="$PROJECT" --account="$ACCOUNT" --quiet; }

if [ -t 0 ]; then
  printf 'Value for %s (not shown): ' "$NAME" >&2
  IFS= read -r -s VALUE
  printf '\n' >&2
else
  VALUE="$(cat; printf x)"; VALUE="${VALUE%x}"   # keep the value exactly, then drop one trailing newline
  VALUE="${VALUE%$'\n'}"
fi
[ -n "$VALUE" ] || { echo "Empty value: nothing stored." >&2; exit 1; }

if ! gc secrets describe "$NAME" >/dev/null 2>&1; then
  gc secrets create "$NAME" --replication-policy=automatic >/dev/null
fi
# printf is a shell builtin, so the value never appears in the process list.
printf '%s' "$VALUE" | gc secrets versions add "$NAME" --data-file=- >/dev/null
unset VALUE
echo "Stored a new version of $NAME." >&2
