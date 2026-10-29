"""Offline replay of the detector rules (median/MAD baseline, 2 confirming minutes, cooldown) over
logged per-minute stats. Compares global detection with per-service detection. Read-only; needs BigQuery
access. Produced the table in ADR 005."""
import statistics
from datetime import timedelta
from google.cloud import bigquery

BQ = bigquery.Client(project="jio-cloud-training", location="us-west1")
DAYS = 45
T = "`jio-cloud-training.incident_logs.app_logs`"
WHERE = f"timestamp > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {DAYS} DAY) AND service_name != 'synthetic-test'"
COLS = "TIMESTAMP_TRUNC(timestamp, MINUTE) AS b, COUNT(*) AS n, AVG(latency_ms) AS lat, COUNTIF(log_level = 'ERROR') AS errs"
MIN = timedelta(minutes=1)
CHECKS = (
    ("latency", 1, 2.5, lambda m: max(m * 0.05, 1.0)),
    ("error_rate", 2, 3.0, lambda m: 0.01),
)


def load(per_service):
    if per_service:
        sql = f"SELECT service_name AS s, {COLS} FROM {T} WHERE {WHERE} GROUP BY s, b"
    else:
        sql = f"SELECT 'all-services' AS s, {COLS} FROM {T} WHERE {WHERE} GROUP BY b"
    out = {}
    for r in BQ.query(sql).result():
        out.setdefault(r.s, {})[r.b] = (r.n, float(r.lat), r.errs / r.n, r.errs)
    return out


def robust(vals, floor):
    med = statistics.median(vals)
    mad = statistics.median([abs(v - med) for v in vals])
    return med, max(1.4826 * mad, floor(med))


def replay(buckets, min_err):
    alerts, last = [], {}
    for e in sorted(buckets):
        rec = [e - MIN, e]
        if any(m not in buckets or buckets[m][0] < 5 for m in rec):
            continue
        base = [buckets[m] for m in buckets if e - 31 * MIN <= m < e - MIN and buckets[m][0] >= 5]
        if len(base) < 10:
            continue
        for name, idx, thr, floor in CHECKS:
            med, sd = robust([float(b[idx]) for b in base], floor)
            if not all((float(buckets[m][idx]) - med) / sd > thr for m in rec):
                continue
            if name == "error_rate" and any(buckets[m][3] < min_err for m in rec):
                continue
            if name in last and e - last[name] < 5 * MIN:
                continue
            last[name] = e
            alerts.append((e, name))
    return alerts


real_sql = f"SELECT detected_at FROM `jio-cloud-training.incident_logs.incidents` WHERE detected_at > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {DAYS} DAY)"
real = [r.detected_at for r in BQ.query(real_sql).result()]
print("real incidents in window:", len(real))


def near(t):
    return any(abs((t - r).total_seconds()) <= 600 for r in real)


for label, per_service, min_err in (
    ("global (current)", False, 0),
    ("per-service, current rules", True, 0),
    ("per-service, min 3 errors", True, 3),
):
    print("==", label)
    for s, b in sorted(load(per_service).items()):
        a = replay(b, min_err)
        hits = sum(1 for e, _ in a if near(e))
        t = {k: sum(1 for _, n in a if n == k) for k in ("latency", "error_rate")}
        print(f"  {s:17} alerts={len(a):3} near_real={hits:3} extra={len(a) - hits:3} lat={t['latency']} err={t['error_rate']}")
