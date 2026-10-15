"""
Incident summaries: Vertex AI (Gemini) first, deterministic rule-based fallback.

Live Vertex AI is opt-in via USE_LIVE_VERTEX_AI=true. Verified working on
2026-10-15 with gemini-2.5-flash and gemini-2.5-flash-lite in us-west1 (the
earlier gemini-1.5-flash name is retired). Model and region come from
VERTEX_MODEL and VERTEX_AI_REGION, so a model retirement is an env-var change,
not a code change. If the call fails or returns nothing, the rule-based
generator is used and a structured VERTEX_FALLBACK warning is logged, so the
pipeline never breaks and the fallback is never silent.
"""

import json
import os

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "jio-cloud-training")
REGION = os.environ.get("VERTEX_AI_REGION", "us-west1")
MODEL = os.environ.get("VERTEX_MODEL", "gemini-2.5-flash")
USE_LIVE_VERTEX_AI = os.environ.get("USE_LIVE_VERTEX_AI", "false").lower() == "true"

_client = None


def _get_client():
    """Lazy init keeps this importable without GCP credentials or the SDK."""
    global _client
    if _client is None:
        from google import genai
        from google.genai import types

        _client = genai.Client(
            vertexai=True,
            project=PROJECT_ID,
            location=REGION,
            http_options=types.HttpOptions(timeout=15000),  # milliseconds
        )
    return _client


def _build_prompt(service_name: str, anomaly_type: str, current_value: float,
                  baseline_value: float, z_score: float) -> str:
    return (
        f"An anomaly was detected in an application's {anomaly_type} metric.\n\n"
        f"Service: {service_name}\n"
        f"Anomaly type: {anomaly_type}\n"
        f"Current value: {current_value:.2f}\n"
        f"Normal baseline: {baseline_value:.2f}\n"
        f"Z-score: {z_score:.2f}\n\n"
        f"Write a 2-3 sentence incident summary that a site reliability "
        f"engineer could quickly read to understand what's happening and "
        f"what to check next. Be concise and specific, no filler."
    )


def _rule_based_summary(service_name: str, anomaly_type: str, current_value: float,
                        baseline_value: float, z_score: float) -> str:
    if anomaly_type == "latency":
        severity = "significant" if z_score > 5 else "moderate"
        return (
            f"{service_name} is experiencing a {severity} latency spike. "
            f"Current average latency is {current_value:.0f}ms, "
            f"compared to a normal baseline of {baseline_value:.0f}ms "
            f"(z-score: {z_score:.1f}). This may indicate a downstream "
            f"dependency slowdown or resource contention. Recommend "
            f"checking {service_name}'s dependent services and recent "
            f"deploys."
        )

    if anomaly_type == "error_rate":
        severity = "significant" if z_score > 5 else "moderate"
        return (
            f"{service_name} is experiencing a {severity} increase in "
            f"error rate. Current error rate is {current_value:.1%}, "
            f"compared to a normal baseline of {baseline_value:.1%} "
            f"(z-score: {z_score:.1f}). Recommend checking recent "
            f"deploys, dependency health, and application logs for "
            f"{service_name}."
        )

    return (
        f"An anomaly was detected in {service_name} ({anomaly_type}). "
        f"Current value: {current_value:.2f}, baseline: {baseline_value:.2f}, "
        f"z-score: {z_score:.2f}."
    )


def generate_incident_summary_ex(service_name, anomaly_type, current_value,
                                 baseline_value, z_score):
    """Returns (summary, source). source is rule_based, rule_based_fallback
    or vertex:<model>."""
    args = (service_name, anomaly_type, current_value, baseline_value, z_score)
    if not USE_LIVE_VERTEX_AI:
        return _rule_based_summary(*args), "rule_based"
    try:
        resp = _get_client().models.generate_content(
            model=MODEL,
            contents=_build_prompt(*args),
            config={"temperature": 0.2},
        )
        text = (resp.text or "").strip()
        if not text:
            raise ValueError("empty response from model")
        return text, f"vertex:{MODEL}"
    except Exception as e:
        print(json.dumps({
            "severity": "WARNING",
            "message": "VERTEX_FALLBACK",
            "model": MODEL,
            "region": REGION,
            "error": f"{type(e).__name__}: {str(e)[:300]}",
        }))
        return _rule_based_summary(*args), "rule_based_fallback"


def generate_incident_summary(*args, **kwargs) -> str:
    """Backwards-compatible: same signature as before, returns text only."""
    return generate_incident_summary_ex(*args, **kwargs)[0]
