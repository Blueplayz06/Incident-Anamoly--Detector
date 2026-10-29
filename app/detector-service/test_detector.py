"""Unit tests for the anomaly detector (app/detector-service/main.py).

No GCP access needed: BigQuery calls are replaced with in-memory data.
Run:  pip install pytest functions-framework google-cloud-bigquery
      python3 -m pytest app/detector-service/test_detector.py -q
"""

import importlib.util
import random
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("functions_framework")
pytest.importorskip("google.cloud.bigquery")

HERE = Path(__file__).resolve().parent
# incidents_store / vertex_summary live in app/detection (Terraform archive_file packages them with main.py)
sys.path.insert(0, str(HERE.parent / "detection"))

# Load under a unique name: app/detection/main.py (the ingestion function) is also called "main".
_spec = importlib.util.spec_from_file_location("detector_main", HERE / "main.py")
detector = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(detector)

NOW = datetime(2026, 10, 8, 7, 26, tzinfo=timezone.utc)  # start of the current (incomplete) minute
EXPECTED = NOW - timedelta(minutes=1)                     # latest complete minute


def series(lat, err, logs=80, drop_index=None):
    """Per-minute buckets, oldest first; the last one is the latest complete minute."""
    k = len(lat)
    return [
        {"bucket": EXPECTED - timedelta(minutes=k - 1 - i), "n": logs,
         "avg_latency": lat[i], "error_rate": err[i]}
        for i in range(k) if i != drop_index
    ]


@pytest.fixture
def run(monkeypatch):
    incidents = []

    def _run(buckets, dry_run=False, recently_alerted=False):
        incidents.clear()
        monkeypatch.setattr(detector, "minute_boundary", lambda: NOW)
        monkeypatch.setattr(detector, "fetch_buckets", lambda end: buckets)
        monkeypatch.setattr(detector, "recently_alerted", lambda t: recently_alerted)
        monkeypatch.setattr(detector, "write_incident", lambda **kw: incidents.append(kw["anomaly_type"]) or True)
        monkeypatch.setattr(detector, "generate_incident_summary_ex", lambda **kw: ("summary", "test"))
        request = types.SimpleNamespace(args={"dry_run": "1"} if dry_run else {})
        body, status = detector.run_detection(request)
        assert status == 200
        return body, sorted(incidents)

    return _run


@pytest.fixture
def baseline():
    rnd = random.Random(7)
    lat = [rnd.gauss(140, 15) for _ in range(30)]
    err = [max(0.0, rnd.gauss(0.02, 0.012)) for _ in range(30)]
    return lat, err


def test_normal_minutes_do_not_alert(run, baseline):
    lat, err = baseline
    body, fired = run(series(lat + [140, 138], err + [0.02, 0.03]))
    assert body["status"] == "ok" and fired == []


def test_single_minute_spike_does_not_alert(run, baseline):
    lat, err = baseline
    body, fired = run(series(lat + [140, 900], err + [0.02, 0.02]))
    assert body["results"]["latency"]["z_per_minute"][-1] > 5  # the spike is visible...
    assert fired == []                                          # ...but one minute is not enough


def test_two_minute_burst_alerts_both_metrics(run, baseline):
    lat, err = baseline
    _, fired = run(series(lat + [900, 950], err + [0.25, 0.27]))
    assert fired == ["error_rate", "latency"]


def test_error_burst_detected_when_baseline_has_zero_errors(run, baseline):
    lat, _ = baseline
    _, fired = run(series(lat + [140, 140], [0.0] * 30 + [0.25, 0.27]))
    assert fired == ["error_rate"]


def test_second_burst_inside_polluted_baseline_still_fires(run, baseline):
    """Regression: with mean/stdev a 5-minute burst in the window hid the next burst."""
    lat, err = baseline
    lat, err = lat[:], err[:]
    for i in range(18, 23):
        lat[i], err[i] = 1100.0, 0.25
    _, fired = run(series(lat + [1150, 1180], err + [0.26, 0.27]))
    assert fired == ["error_rate", "latency"]


def test_dry_run_writes_nothing(run, baseline):
    lat, err = baseline
    body, fired = run(series(lat + [900, 950], err + [0.25, 0.27]), dry_run=True)
    assert fired == []
    assert body["results"]["latency"]["action"].startswith("would_alert")


def test_cooldown_suppresses_repeat_alert(run, baseline):
    lat, err = baseline
    body, fired = run(series(lat + [900, 950], err + [0.25, 0.27]), recently_alerted=True)
    assert fired == []
    assert body["results"]["error_rate"]["action"] == "suppressed (cooldown)"


def test_missing_minute_skips_and_explains(run, baseline):
    lat, err = baseline
    body, fired = run(series(lat + [140, 900], err + [0.02, 0.02], drop_index=30))
    assert body["status"] == "skipped" and fired == []
    assert body["expected_minute"] == EXPECTED.isoformat()
    assert body["latest_buckets"]  # the skip says which minutes it saw


def test_low_traffic_minute_skips(run, baseline):
    lat, err = baseline
    buckets = series(lat + [140, 140], err + [0.02, 0.02])
    buckets[-1]["n"] = 3
    body, _ = run(buckets)
    assert body["status"] == "skipped"


def test_small_baseline_skips(run, baseline):
    lat, err = baseline
    body, _ = run(series(lat[:5] + [140, 140], err[:5] + [0.02, 0.02]))
    assert body["status"] == "skipped" and "baseline too small" in body["reason"]


def test_minute_boundary_uses_one_clock(monkeypatch):
    """Just before a minute boundary the window must still end at the start of THAT minute."""
    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 10, 8, 7, 25, 59, 900000, tzinfo=timezone.utc)

    monkeypatch.setattr(detector, "datetime", FakeDT)
    assert detector.minute_boundary() == datetime(2026, 10, 8, 7, 25, tzinfo=timezone.utc)