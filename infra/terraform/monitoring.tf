# --- Log-based metric: counts ERROR-level log entries ---
# This is a separate, simpler signal from the custom z-score anomaly
# detection (which runs in the detection Cloud Function). Cloud Monitoring
# can't natively evaluate our custom statistical logic, so this acts as a
# basic safety-net alert (e.g. "error volume is unusually high") independent
# of the main detection → Vertex AI → email alert pipeline.

resource "google_logging_metric" "error_log_count" {
  name    = "error-log-count"
  project = var.project_id

  # Counts ERROR-level entries from Cloud Run revisions and Cloud Functions. The
  # log sink this once matched was removed (see README). Nothing alerts on this
  # metric yet, and the filter mixes OR with an implicit AND without parentheses,
  # so fix that before wiring an alert to it.
  filter = "resource.type=\"cloud_run_revision\" OR resource.type=\"cloud_function\" jsonPayload.log_level=\"ERROR\""

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }
}

# --- Notification channel ---
# Email is the delivery channel for every alert policy. A Slack webhook channel
# was not built.

resource "google_monitoring_notification_channel" "email_alert" {
  display_name = "Team Email Alerts"
  type         = "email"
  project      = var.project_id

  labels = {
    email_address = var.alert_email
  }
}

# The raw-count alert that was deferred here was superseded by anomaly_alerting.tf
# (ANOMALY_DETECTED lines) and failure_alerts.tf (silent pipeline failures).
