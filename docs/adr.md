# ADR 001: Pub/Sub + Cloud Functions over GKE + Kafka

Status: Accepted
Date: 2026-08-18

## Context

The pipeline needs to ingest application logs, move them from Cloud Logging
through to BigQuery, and trigger anomaly detection and alerting. Two
realistic architectural options were considered for the ingestion/messaging
layer:

1. **Pub/Sub + Cloud Functions** — GCP-native, fully managed, serverless
2. **Kafka on GKE** — self-managed messaging on a Kubernetes cluster

The team has hands-on experience with both Kubernetes and Kafka from prior
work, so this wasn't a case of picking the option we knew — both were
genuinely available choices.

## Decision

We chose **Pub/Sub + Cloud Functions**.

## Reasoning

- **Operational overhead.** GKE + Kafka requires managing a cluster —
  node pools, scaling, upgrades, Kafka broker configuration, topic
  partitioning — on top of building the actual anomaly detection logic.
  For a 2-person team on a fixed timeline, that overhead competes directly
  with time spent on the features that make this project demonstrable
  (detection logic, incident summaries, dashboard).
- **Fully managed, serverless fits the project's scale.** This project
  processes logs from a single sample e-commerce app, not production-scale
  traffic. Pub/Sub and Cloud Functions scale to zero when idle and require
  no capacity planning, which matches a demo/portfolio project's actual
  load profile.
- **Cloud-native GCP story.** Part of the goal of this project is
  demonstrating GCP-specific infrastructure skills for a
  cloud/infrastructure-focused career track. Pub/Sub, Cloud Functions,
  Cloud Logging sinks, and BigQuery are all GCP-managed services with
  direct IAM integration — this tells a more GCP-native infrastructure
  story than running Kafka on GKE, which is a portable pattern that
  doesn't showcase GCP's managed service ecosystem specifically.
- **Faster to a working end-to-end pipeline.** Cloud Logging sinks export
  directly to Pub/Sub with a few lines of Terraform. Standing up Kafka on
  GKE (even managed via GKE Autopilot) involves considerably more setup
  before the first log even reaches storage.

## Consequences

- We give up some flexibility Kafka offers (e.g., log replay across
  arbitrary time windows, more granular consumer group control) — not
  needed for this project's scope.
- We are tied more tightly to GCP-specific services, which is an accepted
  tradeoff given the project's explicit goal of demonstrating GCP
  infrastructure skills.
- If traffic or scope grew significantly beyond a demo (e.g., a real
  multi-service production system), Kafka on GKE would likely become the
  stronger choice — noted here as a legitimate future direction, not a
  weakness of the current decision for this project's actual scope.

## Alternatives Considered

**Kafka on GKE** — rejected for this project due to operational overhead
disproportionate to project scale and timeline, despite team familiarity
with both technologies.

**Update:** the Cloud Logging sink was later removed. It exported generic
Cloud Run request logs and flooded the dead-letter table, so the sample app
publishes to Pub/Sub directly (see the README).

---

# ADR 002: Deferred — Per-Component Service Accounts

Status: Superseded by ADR 004
Date: 2026-08-20

## Context

A security best practice for this kind of pipeline is giving each
component (ingestion function, detection logic, dashboard, etc.) its own
dedicated service account with narrowly scoped permissions, rather than
having everything run under a shared/default identity. This was part of
the original permissions plan.

## Decision

Per-component service accounts have **not** been implemented as of this
ADR. All current Terraform resources use default/implicit service
identities.

## Reasoning

This was a deliberate scoping decision under timeline pressure, not an
oversight discovered late. A security audit of the repo (secret scanning,
`.gitignore` coverage, credential file check) was completed and passed —
no secrets or credentials are exposed. Per-component service accounts is
additional IAM/Terraform work (one service account + scoped IAM bindings
per component) that was prioritized below getting the core pipeline
(ingestion, detection, alerting) working end-to-end first.

## Consequences

- Components currently share broader default permissions than strict
  least-privilege would recommend.
- This is safe for the current project scope (a demo/portfolio pipeline,
  not a production system handling real user data), but would need to be
  addressed before any real production use.

## Future Work

If time allows later in the project, or as a documented "what we'd do
differently" item in the final report: create one service account per
Cloud Function (ingestion, and any future detection/alerting functions),
scope each to only the IAM roles it actually needs (e.g. the ingestion
function needs BigQuery write access but not Pub/Sub admin), and update
Terraform accordingly.

## ADR 003: Detector reads BigQuery on a schedule instead of pulling Pub/Sub

**Status:** Accepted

**Context.** The first detector (`app/detection/anomaly_detector.py`) was a long-running
loop. It pulled messages from the `log-ingestion-sub` subscription and kept its rolling
baseline and alert cooldown in memory. That has four problems in production:

- It acknowledges the messages it pulls, so any other consumer of that subscription would
  silently lose them.
- Its state (baseline and cooldown) is lost whenever the process restarts, and a
  Scheduler-triggered function starts fresh on every call.
- A loop needs an always-on process; Cloud Run freezes CPU between requests unless it is
  configured for always-allocated CPU and a minimum instance, which costs money all day.
- Every log is already persisted in BigQuery, so reading from the stream duplicates a
  source of truth the dashboard also uses.

**Decision.** Run the detector as a stateless Gen 2 Cloud Function (`anomaly-detector`)
that Cloud Scheduler calls every minute. Each run queries per-minute stats for the last 30
minutes from BigQuery, evaluates the most recent complete minutes, and reads the alert
cooldown from the `incidents` table. A confirmed anomaly is written to `incidents` and
emitted as a structured `ANOMALY_DETECTED` log line, which a log-based metric and alert
policy turn into an email.

**Refinements made after testing.**

- An anomaly must hold for 2 consecutive complete minutes, which filters one-minute random
  spikes without keeping state.
- The baseline uses median and MAD instead of mean and standard deviation. With the
  original baseline, a burst inside the 30-minute window inflated the spread and hid the
  next burst (second-burst z-scores of about 2.4 instead of above 13); the robust baseline
  fixed this.
- A standard-deviation floor stops a constant baseline (for example 0% errors) from
  disabling detection.

**Alternatives considered.**

- *Always-on Cloud Run service running the original loop:* works, but costs money around
  the clock and keeps the state problem on instance restarts.
- *Keeping the prototype for production:* rejected for the subscription and state problems
  above. It remains in the repo for local development against the Pub/Sub emulator.

**Consequences.**

- (+) Stateless, restartable, cheap, and testable with `?dry_run=1`; the detector and the
  dashboard read the same data.
- (-) Detection takes about 2-3 minutes after an anomaly starts (up to one minute of
  Scheduler delay plus two confirming minutes).
- (-) It depends on BigQuery being queryable shortly after streaming inserts, and the
  runtime service account needs BigQuery job user as well as data editor.
- (-) The function was first deployed with `gcloud`. It is now managed in Terraform
  (`infra/terraform/functions.tf`) and runs as `detector-sa` (ADR 004).
- (-) Detection is global (`all-services`), not per service; per-service detection is
  future work.

---

## ADR 004: Terraform-managed deployments and dedicated service accounts

**Status:** Accepted (supersedes ADR 002)
**Date:** 2026-10-26

**Context.** ADR 002 deferred per-component service accounts. The two Cloud Functions and the
sample app were deployed with `gcloud` and only read by Terraform, so a clean project could not
be rebuilt from the repo, and every runtime ran as the default compute service account, which
holds broad project roles.

**Decision.**

- `ingest-log` and `anomaly-detector` are Terraform resources (`infra/terraform/functions.tf`),
  imported from the live functions. Their source zips are built from the repo with `archive_file`
  and stored in a managed bucket, so a deploy is `terraform apply`. `app/detector-service/deploy.sh`
  is retired.
- Four dedicated service accounts (`service_accounts.tf`): `sample-app-sa` (publish to the log
  topic), `ingest-log-sa` (write to the `incident_logs` dataset, receive Pub/Sub events),
  `detector-sa` (read and write the dataset, run query jobs, call Vertex AI) and
  `detector-scheduler-sa` (invoke the detector only).
- `sample-app` is a Terraform resource (`sample_app.tf`) that runs as `sample-app-sa`. Terraform
  ignores its container image, so `gcloud run deploy --source` rebuilds are not drift.
- The functions and the sample app have explicit instance caps.
- The detector calls Gemini (`USE_LIVE_VERTEX_AI`, `VERTEX_MODEL`) and falls back to the rule-based
  template, logging a `VERTEX_FALLBACK` warning. Each incident records its `summary_source`.
- Failure alerts (`failure_alerts.tf`) cover a failed incident write, a Vertex fallback and
  ingest errors.
- The unused Pub/Sub pull subscription and dead-letter topic were removed. Ingestion is triggered
  by Eventarc, and invalid messages go to the BigQuery `app_logs_dead_letter` table.

**Consequences.**

- (+) The pipeline can be rebuilt from the repo, and each runtime has only the roles it needs.
- (-) Terraform zips the working tree. Apply only from a clean, current checkout of `main`.
- (-) No workload runs as the default compute service account any more, but it still holds broad
  roles (for example compute and IAM administration) and remains the Cloud Build identity. Removing
  roles needs the project owner's approval.
- (-) The `ingest-log` trigger does not retry, so a transient failure drops that message. The
  ingest error alert is the only safety net.
- (-) `alert_sent` in the incidents table is set when the alert log line is emitted. It does not
  record email delivery, which is Cloud Monitoring's job.
- (-) There is no CD pipeline. CI runs tests, Terraform fmt/validate, gitleaks and checkov;
  applies are manual.
- (-) Checkov runs in soft-fail mode and its findings have not been triaged.
- (-) Detection is global (`all-services`), as in ADR 003.

---

## ADR 005: Keep detection global instead of per service

**Status:** Accepted
**Date:** 2026-10-29

**Context.** The detector evaluates all services together (`all-services`), so an incident cannot say
which service is failing. Per-service detection was the obvious extension. A 45-day replay
(`scripts/replay_detection.py`) ran the detector's real rules (30-minute median/MAD baseline, two
consecutive minutes, 5-minute cooldown, 5-log minimum) over the logged per-minute stats. The window
held 26 real incidents. An alert counts as "near a real incident" if it falls within 10 minutes of one.

| Mode | Alerts | Near a real incident | Extra |
|---|---|---|---|
| Global (current) | 35 | 33 | 2 |
| Per-service, current rules | 186 | 89 | 97 |
| Per-service, at least 3 errors per confirming minute | 117 | 75 | 42 |

**Decision.** Keep detection global. Per-service detection stays future work.

**Reasoning.**

- The sample app logs errors in roughly 55% of cart-service minutes and 34% of checkout-service
  minutes, at about 20 and 10 logs per minute. A single error in a small minute is a large error rate
  against a baseline median of 0, so two consecutive minutes with one or two errors trip the alert.
  Even with a minimum error count, cart and checkout produced 12 and 28 extra alerts.
- Browse-service has almost no errors, and the global rate dilutes the small services, which is why
  the global detector produced only 2 extra alerts.

**Consequences.**

- (+) Few false alerts, and the detector stays simple and testable.
- (-) An incident says that something is failing, not which service. Reading the per-service
  breakdown in the dashboard is a manual step.
- (-) The replay evaluates every logged minute, including periods when the Scheduler was paused, so
  its counts are a direction, not a prediction. The traffic is synthetic.

**Future work.** Add the worst-affected service to the incident summary when the global detector
fires. Alerts would not change, so false alerts would not increase.
