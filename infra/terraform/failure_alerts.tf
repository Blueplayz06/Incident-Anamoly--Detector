# Failures that were previously silent: a failed incident write, a Vertex
# fallback to template text, and any ERROR from ingest-log.

resource "google_logging_metric" "incident_write_failed" {
  name        = "incident-write-failed-count"
  description = "detector raised an incident but the BigQuery write failed"
  filter      = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"anomaly-detector\" AND jsonPayload.message=\"INCIDENT_WRITE_FAILED\""

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }
}

resource "google_logging_metric" "vertex_fallback" {
  name        = "vertex-fallback-count"
  description = "Vertex call failed and the rule-based summary was used"
  filter      = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"anomaly-detector\" AND jsonPayload.message=\"VERTEX_FALLBACK\""

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }
}

resource "google_logging_metric" "ingest_errors" {
  name        = "ingest-log-error-count"
  description = "ERROR-level entries from the ingest-log function"
  filter      = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"ingest-log\" AND severity>=ERROR"

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }
}

locals {
  failure_metrics = {
    "Incident write failed"        = google_logging_metric.incident_write_failed.name
    "Vertex fell back to template" = google_logging_metric.vertex_fallback.name
    "ingest-log errors"            = google_logging_metric.ingest_errors.name
  }
}

resource "google_monitoring_alert_policy" "pipeline_failures" {
  display_name = "Pipeline failure (incident write, Vertex fallback, ingest errors)"
  combiner     = "OR"

  dynamic "conditions" {
    for_each = local.failure_metrics
    content {
      display_name = conditions.key
      condition_threshold {
        filter          = "resource.type=\"cloud_run_revision\" AND metric.type=\"logging.googleapis.com/user/${conditions.value}\""
        comparison      = "COMPARISON_GT"
        threshold_value = 0
        duration        = "0s"

        aggregations {
          alignment_period   = "60s"
          per_series_aligner = "ALIGN_SUM"
        }

        trigger {
          count = 1
        }
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email_alert.id]

  # A personal email channel is attached to this policy outside Terraform (gcloud)
  # and is kept on purpose. Without this, every plan would try to detach it.
  lifecycle {
    ignore_changes = [notification_channels]
  }

  alert_strategy {
    auto_close = "1800s"
  }

  documentation {
    content   = "A pipeline stage failed silently. Check anomaly-detector and ingest-log logs for INCIDENT_WRITE_FAILED, VERTEX_FALLBACK or ERROR entries."
    mime_type = "text/markdown"
  }
}
