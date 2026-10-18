#!/usr/bin/env bash
# Start-of-session: resume the detector schedule. Start the traffic generator separately.
set -euo pipefail
gcloud scheduler jobs resume detector-job --location=us-west1
echo "Resumed."
