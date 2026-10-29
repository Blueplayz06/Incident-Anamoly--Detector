#!/usr/bin/env bash
# Retired. The anomaly-detector function is managed by Terraform
# (infra/terraform/functions.tf) and runs as detector-sa. Running `gcloud functions
# deploy` from here would move it back to the default compute service account and
# put Terraform out of sync, so this script no longer deploys anything.
#
# To ship a code change: merge to main, then from a clean checkout of main run
#   terraform -chdir=infra/terraform plan
#   terraform -chdir=infra/terraform apply
# Test without side effects: <function-url>?dry_run=1
echo "deploy.sh is retired. Deploy with terraform apply from main (see docs/adr.md, ADR 004)." >&2
exit 1
