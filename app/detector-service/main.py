"""
Stateless anomaly detector for Cloud Functions (Gen 2, HTTP trigger).

Every invocation reads per-minute stats from BigQuery, compares the most recent
complete minutes against the preceding baseline, and (if anomalous for
CONFIRM_MINUTES in a row and not recently alerted) writes an incident + emits a
structured ERROR log line that a log-based metric turns into an email alert.

Requiring consecutive anomalous minutes filters out one-minute random spikes
(the sample app injects them) without needing in-memory state.

Test without side effects:  <function-url>?dry_run=1
"""

import json
import os
import statistics
from datetime import datetime, timedelta, timezone

import functions_framework
from google.cloud import bigquery

from incidents_store import write_incident
from vertex_summary import generate_incident_summary_ex

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "jio-cloud-training")
DATASET_ID = "incident_logs"
LOGS_TABLE = f"{PROJECT_ID}.{DATASET_ID}.app_logs"
INCIDENTS_TABLE = f"{PROJECT_ID}.{DATASET_ID}.incidents"

BASELINE_MINUTES = int(os.environ.get("BASELINE_MINUTES", "30"))
MIN_BASELINE_BUCKETS = int(os.environ.get("MIN_BASELINE_BUCKETS", "10"))
MIN_LOGS_PER_BUCKET = int(os.environ.get("MIN_LOGS_PER_BUCKET", "5"))
CONFIRM_MINUTES = int(os.environ.get("CONFIRM_MINUTES", "2"))
Z_THRESHOLD_LATENCY = float(os.environ.get("Z_THRESHOLD_LATENCY", "2.5"))
Z_THRESHOLD_ERROR = float(os.environ.get("Z_THRESHOLD_ERROR", "3.0"))
COOLDOWN_MINUTES = int(os.environ.get("COOLDOWN_MINUTES", "5"))

# Floors stop a near-zero-variance baseline from making z explode
# (or, worse, from silently disabling detection when stdev == 0).
LATENCY_SD_FLOOR_FRAC = 0.05   # 5% of baseline mean, at least 1 ms
ERROR_RATE_SD_FLOOR = 0.01     # 1 percentage point

_bq = None


def bq():
    global _bq
    if _bq is None:
        _bq = bigquery.Client(project=PROJECT_ID)
    return _bq


def minute_boundary():
    """Start of the current (still incomplete) minute, UTC. Taken once per run in
    Python, so the query window and the 'latest complete minute' cannot disagree
    when a minute boundary falls between two BigQuery calls."""
    return datetime.now(timezone.utc).replace(second=0, microsecond=0)


def fetch_buckets(end):
    """Complete minutes in [end - (BASELINE_MINUTES + CONFIRM_MINUTES), end), oldest first."""
    start = end - timedelta(minutes=BASELINE_MINUTES + CONFIRM_MINUTES)
    sql = f"""
    SELECT
      TIMESTAMP_TRUNC(timestamp, MINUTE) AS bucket,
      COUNT(*) AS n,
      AVG(latency_ms) AS avg_latency,
      COUNTIF(log_level = 'ERROR') / COUNT(*) AS error_rate
    FROM `{LOGS_TABLE}`
    WHERE timestamp >= @start AND timestamp < @end
    GROUP BY bucket
    ORDER BY bucket
    """
    cfg = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("start", "TIMESTAMP", start),
            bigquery.ScalarQueryParameter("end", "TIMESTAMP", end),
        ]
    )
    return [dict(r) for r in bq().query(sql, job_config=cfg).result()]


def baseline_stats(history, sd_floor, z_threshold):
    """Returns (median, robust sd) of the baseline. Median/MAD instead of mean/stdev,
    so an earlier incident inside the 30-minute window (even several minutes of it)
    does not inflate the threshold and hide the next one."""
    hist = list(history)
    med = statistics.median(hist)
    mad = statistics.median([abs(v - med) for v in hist])
    return med, max(1.4826 * mad, sd_floor(med))


def recently_alerted(anomaly_type):
    sql = f"""
    SELECT COUNT(*) AS c FROM `{INCIDENTS_TABLE}`
    WHERE anomaly_type = @t
      AND detected_at > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @m MINUTE)
    """
    cfg = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("t", "STRING", anomaly_type),
            bigquery.ScalarQueryParameter("m", "INT64", COOLDOWN_MINUTES),
        ]
    )
    return list(bq().query(sql, job_config=cfg).result())[0]["c"] > 0


def raise_incident(anomaly_type, current, baseline, z):
    summary, source = generate_incident_summary_ex(
        service_name="all-services",
        anomaly_type=anomaly_type,
        current_value=current,
        baseline_value=baseline,
        z_score=z,
    )
    # Structured line -> Cloud Logging jsonPayload -> log-based metric -> email.
    print(json.dumps({
        "severity": "ERROR",
        "message": "ANOMALY_DETECTED",
        "anomaly_type": anomaly_type,
        "current_value": current,
        "baseline_value": baseline,
        "z_score": z,
        "summary": summary,
        "summary_source": source,
    }))
    persisted = write_incident(
        anomaly_type=anomaly_type,
        service_name="all-services",
        current_value=current,
        baseline_value=baseline,
        z_score=z,
        summary=summary,
        alert_sent=True,  # alert log line emitted; email delivery is Monitoring's job
        summary_source=source,
    )
    if not persisted:
        print(json.dumps({
            "severity": "ERROR",
            "message": "INCIDENT_WRITE_FAILED",
            "anomaly_type": anomaly_type,
        }))


@functions_framework.http
def run_detection(request):
    dry_run = request.args.get("dry_run") == "1"
    if request.args.get("summary_test") == "1":
        text, source = generate_incident_summary_ex("all-services", "latency", 1170.0, 122.0, 30.4)
        return {"summary_source": source, "summary": text}, 200
    end = minute_boundary()
    buckets = fetch_buckets(end)
    expected = end - timedelta(minutes=1)

    # The last CONFIRM_MINUTES minutes must all exist, be consecutive, and have
    # enough traffic; otherwise there is nothing trustworthy to evaluate.
    recent = buckets[-CONFIRM_MINUTES:]
    wanted = [expected - timedelta(minutes=i) for i in range(CONFIRM_MINUTES - 1, -1, -1)]
    if (len(recent) < CONFIRM_MINUTES
            or [b["bucket"] for b in recent] != wanted
            or any(b["n"] < MIN_LOGS_PER_BUCKET for b in recent)):
        return {"status": "skipped",
                "reason": f"need {CONFIRM_MINUTES} consecutive recent minutes with >= {MIN_LOGS_PER_BUCKET} logs",
                "expected_minute": expected.isoformat(),
                "latest_buckets": [{"minute": b["bucket"].isoformat(), "logs": b["n"]}
                                   for b in buckets[-(CONFIRM_MINUTES + 2):]]}, 200

    baseline = [b for b in buckets[:-CONFIRM_MINUTES] if b["n"] >= MIN_LOGS_PER_BUCKET]
    if len(baseline) < MIN_BASELINE_BUCKETS:
        return {"status": "skipped",
                "reason": f"baseline too small ({len(baseline)}/{MIN_BASELINE_BUCKETS} usable minutes)"}, 200

    checks = {
        "latency": ("avg_latency", Z_THRESHOLD_LATENCY, lambda m: max(m * LATENCY_SD_FLOOR_FRAC, 1.0)),
        "error_rate": ("error_rate", Z_THRESHOLD_ERROR, lambda m: ERROR_RATE_SD_FLOOR),
    }

    results = {}
    for name, (col, threshold, floor) in checks.items():
        mean, sd = baseline_stats([float(b[col]) for b in baseline], floor, threshold)
        values = [float(b[col]) for b in recent]
        zs = [(v - mean) / sd for v in values]
        is_anomaly = all(z > threshold for z in zs)  # every recent minute must exceed
        action = "none"
        if is_anomaly:
            if dry_run:
                action = "would_alert (dry run)"
            elif recently_alerted(name):
                action = "suppressed (cooldown)"
            else:
                raise_incident(name, values[-1], mean, zs[-1])
                action = "alerted"
        results[name] = {"recent_values": [round(v, 4) for v in values],
                         "baseline_median": round(mean, 4),
                         "z_per_minute": [round(z, 2) for z in zs],
                         "threshold": threshold,
                         "anomaly": is_anomaly, "action": action}

    return {"status": "ok", "minute": expected.isoformat(),
            "confirm_minutes": CONFIRM_MINUTES, "baseline_minutes": len(baseline),
            "results": results}, 200
