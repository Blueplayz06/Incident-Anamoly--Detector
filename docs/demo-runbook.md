# Demo runbook

A ~5 minute walkthrough of the detector for a technical review. Read the
pre-flight section first: most demo failures in this project came from skipping it.

## Pre-flight (start 30-40 minutes before)

Run everything in Google Cloud Shell and keep that tab open and active; if the
session recycles, background processes die with it.

```bash
# 1. Resume detection and start traffic against the REAL app (not localhost)
gcloud scheduler jobs resume detector-job --location=us-west1
cd ~/Incident-Anamoly-Detector/app/sample-app
export TARGET_BASE_URL=$(gcloud run services describe sample-app --region=us-west1 --format='value(status.url)')
nohup python3 traffic_generator.py > ~/tg.log 2>&1 &
```

```bash
# 2. Make sure no burst is left switched on, and only ONE generator is running
APP=$TARGET_BASE_URL
curl -X POST -H "Authorization: Bearer $(gcloud auth print-identity-token --audiences=$APP)" $APP/admin/stop-error-burst
pgrep -af traffic_generator
```

```bash
# 3. After ~15 minutes, check the baseline is ready (status "ok", small z values)
FN=$(gcloud functions describe anomaly-detector --gen2 --region=us-west1 --format='value(serviceConfig.uri)')
curl -H "Authorization: Bearer $(gcloud auth print-identity-token --audiences=$FN)" "$FN?dry_run=1"
```

```bash
# 4. Start the dashboard in a second tab, open it via Web Preview (port 8501)
cd ~/Incident-Anamoly-Detector/app/dashboard
python3 -m streamlit run app.py --server.port=8501 --server.headless=true \
  --server.enableCORS=false --server.enableXsrfProtection=false
```

Checklist before you start:

- [ ] Dry run says `"status":"ok"`, and `z_per_minute` values are roughly between -2 and 2
- [ ] The dashboard caption says `Source: BigQuery` and there is no "No new logs" warning
- [ ] The last incident is more than 6 minutes old (the 5-minute cooldown would swallow the demo alert)
- [ ] Tabs open: architecture diagram, dashboard, Cloud Monitoring > Alerting > Incidents, the alert Terraform file, the alert email inbox
- [ ] A screenshot of a previous clean run is saved as a fallback
- [ ] Alert emails are not landing in Junk (the 2026-10-12 rehearsal alert did)

## Script (about 5 minutes)

| Time | Do | Say |
|---|---|---|
| 0:00 | Architecture diagram | App publishes logs to Pub/Sub, a function writes them to BigQuery, a Scheduler-triggered function detects anomalies, incidents go to BigQuery and an alert policy emails. Infra is Terraform, CI is GitHub Actions |
| 0:30 | Dashboard, normal state | About 40 requests/min, 1-2% errors, ~140 ms latency |
| 1:00 | Trigger the burst (below) | "This forces errors and latency spikes in the cart and checkout flows" |
| 1:20 | Explain while waiting 4-5 minutes | 1-minute buckets, 30-minute baseline using median/MAD, two consecutive minutes above threshold, cooldown read from the incidents table, Gemini-written summaries with a rule-based fallback. Show the Scheduler job and `anomaly_alerting.tf` |
| 4:30 | Refresh the dashboard | The spike, the red X incident markers, the incident rows with summaries |
| 5:00 | Cloud Monitoring incident page, then the email | The alert that fired |
| 5:30 | Stop the burst, then limitations | Global (not per-service) detection, noisy latency baseline, no automated deploy pipeline (deploys are `terraform apply`), default compute account still holds broad roles |

Trigger and stop:

```bash
APP=$(gcloud run services describe sample-app --region=us-west1 --format='value(status.url)')
curl -X POST -H "Authorization: Bearer $(gcloud auth print-identity-token --audiences=$APP)" $APP/admin/trigger-error-burst
curl -X POST -H "Authorization: Bearer $(gcloud auth print-identity-token --audiences=$APP)" $APP/admin/stop-error-burst
```

Incidents appear about 2-3 minutes after the burst starts (two confirming minutes
plus the Scheduler tick), and the email 2-5 minutes after that. Wait at least
4-5 minutes before judging.

## If something goes wrong

| Symptom | Likely cause | Fix |
|---|---|---|
| Dry run says `baseline too small` | Under ~10 usable minutes of traffic | Wait; check the generator is running |
| Dry run says `need 2 consecutive recent minutes` | Generator stalled or just started | `tail ~/tg.log`; check per-minute counts in `app_logs`; restart the generator |
| Dashboard shows "No new logs" | Generator stopped (Cloud Shell recycled) | Restart the generator, wait for fresh minutes |
| Charts spike but no incident | Cooldown (last incident under 5 minutes ago), or traffic too thin | Wait; run the dry run and read `z_per_minute` |
| 403 from a service call | Missing run invoker grant after a redeploy | Re-add `roles/run.invoker` for the calling account |
| No email | Policy fired but delivery failed, or spam | Check the Monitoring incident page first, then spam |

If nothing recovers within a couple of minutes, stop and show the saved screenshots
and the `incidents` table (`SELECT * FROM incident_logs.incidents ORDER BY detected_at DESC LIMIT 5`),
and explain what happened. Do not improvise changes live.

## After the demo

```bash
pkill -f traffic_generator
gcloud scheduler jobs pause detector-job --location=us-west1
```

The personal alert email channel is attached outside Terraform and is kept on purpose;
Terraform ignores it (`ignore_changes` on the alert policy's notification channels).
## Rehearsal log (2026-10-12)

| Step | Time (UTC) | Notes |
|---|---|---|
| Baseline ready | 05:49 | 18 baseline minutes, pre-burst z-scores between -0.7 and 0.5 |
| Burst triggered | about 05:50 | Estimated from the script's 5-minute wait |
| First incident (latency, z 30.4) | 05:52:04 | |
| Second incident (error rate, z 16.0) | 05:53:04 | |
| Alert in team mailbox | 05:58 | Arrived in Junk folder |
| Total rehearsal length | about 6 min | From pressing Enter on the burst script to its last line (excludes the baseline wait) |
