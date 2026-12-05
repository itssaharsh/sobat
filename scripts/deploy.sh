#!/usr/bin/env bash
# Deploy Sobat to Cloud Run. Keys go from a local env file into Secret Manager: never into the repo, the image or the logs.
# usage: scripts/deploy.sh [keys.env]        default keys file: ~/contri/gdgpune/.secrets/sobat.env (see .env.example)
set -euo pipefail
PROJECT=${PROJECT:-gdp-event-53q52r}; REGION=${REGION:-asia-south1}; SERVICE=${SERVICE:-sobat}
KEYS=${1:-$HOME/contri/gdgpune/.secrets/sobat.env}
cd "$(dirname "$0")/.."
g() { gcloud "$@" --project "$PROJECT"; }

URL=$(g run services describe "$SERVICE" --region "$REGION" --format='value(status.url)' 2>/dev/null || true)
ARGS=(--source . --region "$REGION" --quiet)
[[ -n $URL ]] && ARGS+=(--update-env-vars "PUBLIC_BASE_URL=$URL")

if [[ -f $KEYS ]]; then
  g services enable secretmanager.googleapis.com >/dev/null
  SA=$(g run services describe "$SERVICE" --region "$REGION" --format='value(spec.template.spec.serviceAccountName)' 2>/dev/null || true)
  [[ -z $SA ]] && SA="$(g projects describe "$PROJECT" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
  SECRETS=()
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}; [[ -z $line || $line == \#* || $line != *=* ]] && continue
    k=${line%%=*}; v=${line#*=}; [[ -z $v ]] && continue
    name=$(echo "sobat-${k//_/-}" | tr '[:upper:]' '[:lower:]')
    if g secrets describe "$name" >/dev/null 2>&1; then printf %s "$v" | g secrets versions add "$name" --data-file=- >/dev/null
    else printf %s "$v" | g secrets create "$name" --data-file=- --replication-policy=automatic >/dev/null; fi
    g secrets add-iam-policy-binding "$name" --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor >/dev/null
    SECRETS+=("$k=$name:latest"); echo "secret: $k"
  done < "$KEYS"
  [[ ${#SECRETS[@]} -gt 0 ]] && ARGS+=(--update-secrets "$(IFS=,; echo "${SECRETS[*]}")")
else
  echo "no keys file at $KEYS: deploying with integrations off (sandbox mode)"
fi

g run deploy "$SERVICE" "${ARGS[@]}"
URL=$(g run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')
echo; echo "live: $URL"; curl -fsS "$URL/api/health/integrations"; echo
echo "Twilio webhook (WhatsApp sandbox, 'When a message comes in', POST): $URL/api/whatsapp/webhook"
echo "Razorpay webhook (test mode): $URL/api/payments/razorpay/webhook"
