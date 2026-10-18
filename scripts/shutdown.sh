#!/usr/bin/env bash
# End-of-session shutdown: stop synthetic traffic and pause the detector schedule.
set -euo pipefail
pkill -f traffic_generator || true
gcloud scheduler jobs pause detector-job --location=us-west1
echo "Paused. Resume with scripts/startup.sh"
