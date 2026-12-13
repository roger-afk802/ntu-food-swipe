#!/usr/bin/env bash
# Build from the local source folder with Cloud Build and deploy to Cloud Run.
# .gcloudignore limits the upload to the code, frontend, catalog JSON and walking graph.
# Only the public Supabase URL and publishable key are read from the env file.
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE="${ENV_FILE:-.env.supabase.production}"
SERVICE="${SERVICE:-ntu-food-swipe}"
REGION="${REGION:-asia-east1}"

supabase_url="$(grep '^SUPABASE_URL=' "$ENV_FILE" | cut -d= -f2-)"
publishable_key="$(grep '^SUPABASE_PUBLISHABLE_KEY=' "$ENV_FILE" | cut -d= -f2-)"
[[ "$supabase_url" == https://*.supabase.co ]] || { echo "SUPABASE_URL missing in $ENV_FILE" >&2; exit 1; }
[[ "$publishable_key" == sb_publishable_* ]] || { echo "publishable key missing in $ENV_FILE" >&2; exit 1; }
for asset in data/routing/production-restaurant-enrichment/ai-merged/restaurants_real.json \
             data/routing/direction-validation/default-walk.compact.json; do
  [[ -f "$asset" ]] || { echo "missing private asset: $asset" >&2; exit 1; }
done

gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --port 8000 \
  --cpu 1 --memory 512Mi --cpu-boost \
  --min-instances 0 --max-instances 2 \
  --allow-unauthenticated \
  --set-env-vars "SUPABASE_URL=${supabase_url},SUPABASE_PUBLISHABLE_KEY=${publishable_key},GOOGLE_PLACES_ENABLED=0"
