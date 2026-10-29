# Incident/Log Anomaly Detector

A GCP-based automated incident and log anomaly detection system, built as an internship project. It ingests application logs from a sample
e-commerce app, detects error-rate and latency spikes with a robust statistical
check, records incidents in BigQuery, emails an alert, and shows everything on a
dashboard.

## How it works

1. A sample e-commerce app (FastAPI on Cloud Run) publishes one structured log
   per request directly to Pub/Sub, with injectable error/latency bursts for demos.
2. A Cloud Function (`ingest-log`, triggered by Eventarc) validates each message
   against [`docs/schema.md`](docs/schema.md) and writes it to BigQuery
   (`app_logs`); malformed messages go to `app_logs_dead_letter`.
3. Cloud Scheduler calls the detector (`anomaly-detector`, a Gen 2 HTTP Cloud
   Function) every minute. It reads per-minute stats from BigQuery and flags
   anomalies (see below).
4. A confirmed anomaly is written to the `incidents` table with a Gemini-written
   summary (rule-based fallback), and the function emits a structured `ANOMALY_DETECTED` log line.
5. A log-based metric counts those lines; a Cloud Monitoring alert policy emails
   the notification channel.
6. A Streamlit dashboard reads `app_logs` and `incidents` and overlays incidents
   on the charts.

```
Sample app (Cloud Run) -> Pub/Sub -> ingest-log (Eventarc) -> BigQuery
                                                                |
Cloud Scheduler (1 min) -> anomaly-detector -> incidents table -+-> Streamlit dashboard
                                |
                       ANOMALY_DETECTED log -> log-based metric -> alert policy -> email
```

![Architecture diagram](docs/architecture-diagram.svg)


## How detection works

`app/detector-service/main.py` is stateless, so it runs cleanly under Scheduler:

- **Buckets:** logs are grouped into 1-minute buckets (average latency, error rate).
- **Baseline:** the previous 30 minutes, summarised by **median and MAD**
  (median absolute deviation) rather than mean and standard deviation, so an
  earlier incident inside the window does not inflate the threshold and hide the
  next one. A standard-deviation floor keeps near-constant baselines (for example
  0% errors) from disabling detection.
- **Trigger:** the last **2 consecutive complete minutes** must both exceed the
  threshold (latency z > 2.5, error rate z > 3.0). This filters one-minute
  random spikes without keeping state between runs.
- **Guards:** a minute needs at least 5 logs, and the baseline at least 10 usable
  minutes, otherwise the run is skipped.
- **De-duplication:** the cooldown (5 minutes per anomaly type) is read from the
  `incidents` table instead of memory.
- **Tuning:** `BASELINE_MINUTES`, `MIN_BASELINE_BUCKETS`, `MIN_LOGS_PER_BUCKET`,
  `CONFIRM_MINUTES`, `Z_THRESHOLD_LATENCY`, `Z_THRESHOLD_ERROR`,
  `COOLDOWN_MINUTES` are environment variables on the function.
- **Dry run:** `GET <function-url>?dry_run=1` (with an identity token) returns the
  computed z-scores per minute and writes nothing.

`app/detection/anomaly_detector.py` is the original in-memory prototype that pulls
from a Pub/Sub emulator. It is kept for local development only and is not used in
production (it would compete with the ingestion function for messages and loses
its state between runs). See ADR 003 in [`docs/adr.md`](docs/adr.md).

## Repo structure

```
.github/workflows/    CI (tests, Terraform fmt/validate) and Security (gitleaks, checkov)
app/
  sample-app/         FastAPI sample app + traffic generator
  detection/          ingestion Cloud Function, shared modules (incident store,
                      summary generator), local-only prototype detector
  detector-service/   deployed detector (main.py, requirements.txt; deploy.sh is retired)
  dashboard/          Streamlit dashboard (app.py, Dockerfile)
docs/                 schema, ADRs, demo runbook, architecture diagram
infra/terraform/      infrastructure as code
```

## Infrastructure

**Terraform (`infra/terraform/`)** manages the BigQuery dataset and tables, the log topic,
the log-based metrics and alert policies (`anomaly_alerting.tf`, `failure_alerts.tf`), the
email notification channel, four dedicated service accounts with scoped grants
(`service_accounts.tf`), the `ingest-log` and `anomaly-detector` functions and their source
bucket (`functions.tf`), the detector's Scheduler job (`detector_runtime.tf`) and the
`sample-app` Cloud Run service (`sample_app.tf`). State is in a GCS bucket. Resources are
pinned to `us-west1` by an org-level location policy.

Deploy code changes with `terraform apply` from a clean, current checkout of `main` (ADR 004).
`app/detector-service/deploy.sh` is retired. Terraform ignores the sample app's container
image, so rebuilding it with `gcloud run deploy --source` is not drift. The default compute
service account still holds broad roles that predate this project; no runtime workload runs
as it, but Cloud Build still does.

The Cloud Logging sink from the first design was removed: it captured generic
Cloud Run request logs and flooded the dead-letter table with millions of rows,
and the app publishes to Pub/Sub directly, so it was never needed.

## Dashboard

`app/dashboard/app.py` reads real BigQuery data only (there is no demo mode). It
shows requests, error rate, latency, status codes, per-service errors, a freshness
warning when logs stop arriving, and a table of recent incidents, with detected
incidents marked on the charts.

```bash
cd app/dashboard
pip install -r requirements.txt
python3 -m streamlit run app.py --server.port=8501 --server.headless=true \
  --server.enableCORS=false --server.enableXsrfProtection=false
```

In Cloud Shell, open it with Web Preview on port 8501. (The two CORS/XSRF flags
are needed behind that proxy.) The Dockerfile targets Cloud Run but has not been
built or deployed; the org policy blocks public access, so a deployed copy would
only be reachable through `gcloud run services proxy`. `docs/dashboard-setup.md`
is the original Looker
Studio spec and is kept for history.

## Running a demo

See [`docs/demo-runbook.md`](docs/demo-runbook.md) for the pre-flight checklist,
the script, and troubleshooting.

## Operating notes (lessons from the build)

- **Authentication:** the org blocks `allUsers`, so every service call needs an
  identity token scoped to the service URL
  (`gcloud auth print-identity-token --audiences=<service-url>`).
- **Redeploys can drop IAM grants:** re-check `roles/run.invoker` after
  redeploying a Cloud Run service. For the detector, `terraform apply` in
  `infra/terraform` restores the grant (it is managed in `detector_runtime.tf`).
- **Roles the runtime account needs:** BigQuery data editor (streaming inserts)
  and **BigQuery job user** (running queries; data editor alone does not include
  it), plus run invoker on the functions it calls.
- **Cloud Run freezes CPU after the response:** the sample app waits on
  `future.result()` for every Pub/Sub publish, otherwise messages are lost.
- **BigQuery streaming buffer:** rows can't be deleted or updated for roughly 90
  minutes after insert.
- **Cost:** pause the Scheduler job and stop the traffic generator when idle
  (`gcloud scheduler jobs pause detector-job --location=us-west1`). After
  resuming, allow about 15 minutes for the baseline to refill.

## Incident summaries

`app/detection/vertex_summary.py` writes summaries with Gemini on Vertex AI. The detector
runs with `USE_LIVE_VERTEX_AI=true`, `VERTEX_MODEL=gemini-2.5-flash` and
`VERTEX_AI_REGION=us-west1` (set in `functions.tf`), and `detector-sa` holds
`roles/aiplatform.user`. If the call fails or returns nothing, a rule-based template
is used and a `VERTEX_FALLBACK` warning is logged and alerted on. Each incident records
its `summary_source` (`vertex:<model>`, `rule_based` or `rule_based_fallback`).
Verified end to end on 2026-10-26.

## Security notes

A repo-wide check found no committed secrets. Each runtime has its own service account (see
[ADR 004](docs/adr.md#adr-004-terraform-managed-deployments-and-dedicated-service-accounts)). The default compute service
account still holds broad roles, but no runtime workload uses it.
Some docs and Terraform files contain project-specific identifiers, so review them
before making the repository public.

## Results

In forced-burst tests the detector fired for both metrics each time. First test:
error rate 1.4% to 25.7% (z = 24.3) and latency 144 ms to 1,136 ms (z = 41.2).
Back-to-back bursts inside the same 30-minute window also fired (error rate z up
to 34, latency z up to 42), which the earlier mean/standard-deviation baseline
failed to do.

## Known limitations

- Detection is global (`all-services`), not per service, so it cannot say which
  service is failing (ADR 005 explains why per-service detection was rejected).
- Latency is noisy: the sample app injects random spikes, so thresholds are a
  trade-off between sensitivity and false alerts.
- There is no CD pipeline: code and infrastructure change only through a manual `terraform apply` from a clean, current `main` (ADR 004).
  (the Scheduler job and runtime IAM are in Terraform).
- Summaries come from Gemini; if the call fails the rule-based template is used and the `VERTEX_FALLBACK` alert fires.
- The default compute service account still holds broad roles (ADR 004); removal needs the project owner to approve it.
- CI runs Terraform validate only (no live GCP calls).

## Local development

See [`local-dev-README.md`](local-dev-README.md) to run the sample app, traffic
generator and the prototype detector against a local Pub/Sub emulator, with no
cloud credentials or cost.
