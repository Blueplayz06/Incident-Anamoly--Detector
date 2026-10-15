#!/usr/bin/env bash
# Deploys the anomaly-detector function. Run from app/detector-service/ in Cloud Shell.
# The Scheduler job and the IAM grants it needs are managed by Terraform
# (infra/terraform/detector_runtime.tf); run `terraform apply` there if they go missing.
set -euo pipefail

REGION=us-west1
PROJECT=$(gcloud config get-value project)
NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
SA="${NUMBER}-compute@developer.gserviceaccount.com"

# Reuse the shared modules instead of keeping copies (the copies are git-ignored).
cp ../detection/incidents_store.py ../detection/vertex_summary.py .

gcloud functions deploy anomaly-detector --gen2 --region="$REGION" \
  --runtime=python312 --source=. --entry-point=run_detection \
  --trigger-http --no-allow-unauthenticated --service-account="$SA" \
  --update-env-vars=USE_LIVE_VERTEX_AI=true,VERTEX_MODEL=gemini-2.5-flash,VERTEX_AI_REGION=us-west1

URL=$(gcloud functions describe anomaly-detector --gen2 --region="$REGION" \
  --format='value(serviceConfig.uri)')
echo "Deployed: $URL"
echo "Dry-run test:"
echo "curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token --audiences=$URL)\" \"$URL?dry_run=1\""
