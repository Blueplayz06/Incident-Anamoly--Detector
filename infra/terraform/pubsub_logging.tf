# Topic the sample app publishes logs to. The ingest-log function (functions.tf)
# consumes it through an Eventarc trigger, which creates and manages its own
# subscription. Invalid messages are routed to the BigQuery dead-letter table
# (bigquery.tf), not to a Pub/Sub dead-letter topic.

resource "google_pubsub_topic" "log_ingestion" {
  #checkov:skip=CKV_GCP_83:Google-managed encryption accepted, CMEK adds KMS cost and key risk for a training project
  name    = "log-ingestion-topic"
  project = var.project_id

  # Retained for 7 days in case the ingestion function must be redeployed and
  # replay recent messages.
  message_retention_duration = "604800s"
}
