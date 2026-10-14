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

---

# ADR 002: Deferred — Per-Component Service Accounts

Status: Deferred (known limitation)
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
- (-) The function is deployed with `gcloud` (`deploy.sh`), not Terraform; the Scheduler
  job and runtime IAM grants have since moved into Terraform
  (`infra/terraform/detector_runtime.tf`).
- (-) Detection is global (`all-services`), not per service; per-service detection is
  future work.
