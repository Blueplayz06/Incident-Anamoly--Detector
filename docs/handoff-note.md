# Handoff note: what was built, and what to review

For the teammate who owns the app/logic side. Several parts of that side were built
as a working draft by the infra owner during an absence, and have since been reviewed
by that teammate (see "Review outcome" below). The checklist after it is kept as the
record of what was covered.

## Where the project stands

The pipeline runs end to end on GCP: sample app -> Pub/Sub -> ingestion function ->
BigQuery -> a Scheduler-triggered detector -> incidents table -> alert email, plus a
Streamlit dashboard. Forced error/latency bursts are detected and alerted reliably.
See `README.md` for the architecture and `docs/demo-runbook.md` for how to run a demo.

## Review outcome

- **Date:** 2026-10-14
- **Reviewed:** detector logic, dashboard, sample app
- **Result:** No changes requested

## What to review, in priority order

1. **Detection statistics** (`app/detector-service/main.py`). This is where a second
   pair of eyes helps most. Choices to challenge:
   - 1-minute buckets, 30-minute baseline, minimum 5 logs per minute and 10 baseline minutes
   - median/MAD instead of mean/standard deviation (so a recent incident does not
     inflate the threshold; see ADR 003 for the failure that motivated it)
   - an anomaly must hold for 2 consecutive minutes; thresholds are z > 2.5 for
     latency and z > 3.0 for error rate
   - standard-deviation floors (5% of the median for latency, 1 percentage point for
     error rate) so a constant baseline cannot disable detection
   - the thresholds were tuned against the synthetic sample app, not real traffic
2. **Per-service detection.** The detector reports `all-services`. The dashboard
   already shows services failing independently, so per-service baselines are the
   most obvious extension, but a replay of 45 days of logs showed it would raise many false alerts for cart and checkout (ADR 005).
3. **Consistency of definitions.** An "error" is `log_level = 'ERROR'` in both the
   detector and the dashboard. Check that this matches what the sample app emits.
4. **Incident summaries** (`app/detection/vertex_summary.py`). Gemini writes them under `detector-sa`,
   with a rule-based template as a logged fallback. Each incident records `summary_source`.
5. **Sample app realism** (`app/sample-app/main.py`). Random latency spikes are
   injected, which causes occasional one-off alerts; decide whether that is the
   behaviour you want for demos.

## Running and testing

- **Dry run** (no writes): call the detector URL with `?dry_run=1` and an identity
  token; it returns per-minute z-scores. Details in `docs/demo-runbook.md`.
- **Forced burst:** `POST /admin/trigger-error-burst` then `/admin/stop-error-burst`
  on the sample app; wait 4-5 minutes for an incident.
- **Dashboard:** `app/dashboard/app.py` (run command in the README).
- **Tuning without code changes:** environment variables on the detector function
  (`Z_THRESHOLD_LATENCY`, `Z_THRESHOLD_ERROR`, `CONFIRM_MINUTES`, `BASELINE_MINUTES`,
  `MIN_LOGS_PER_BUCKET`, `COOLDOWN_MINUTES`).

## Decisions and where they are recorded

- ADR 001: Pub/Sub + Cloud Functions over GKE + Kafka
- ADR 002: per-component service accounts deferred (superseded by ADR 004)
- ADR 004: Terraform-managed deployments and dedicated service accounts
- ADR 005: keep detection global instead of per service
- ADR 003: detector reads BigQuery on a schedule instead of pulling Pub/Sub

## Known gaps and open items

- Detection is global, not per service.
- There is no CD pipeline: every deploy is a manual `terraform apply` from a clean,
  current `main`.
- Alert delivery is verified to the configured team address and to a personal email
  channel. The personal channel is attached with `gcloud` and ignored by Terraform.
- Vertex AI summaries are live and were verified end to end on 2026-10-26; a failed call falls back to the template and fires the `VERTEX_FALLBACK` alert.
- Worth checking: whether the dead-letter table keeps receiving invalid messages
  while the traffic generator runs (it was cleared once after a logging-sink flood
  in an earlier design).

## Operating notes

- The org policy blocks public access, so service calls need identity tokens scoped
  to the service URL.
- Redeploying a Cloud Run service can drop its invoker grant; re-check after deploys.
- Pause the Scheduler job and stop the traffic generator when idle to save credits;
  after resuming, allow about 15 minutes for the baseline to refill.
- Work runs from Google Cloud Shell; background processes die when the session recycles.