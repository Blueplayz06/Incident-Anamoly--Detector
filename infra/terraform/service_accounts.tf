# Dedicated least-privilege identities (ADR 002). Services keep running as the
# default compute service account until each one is switched over.

resource "google_service_account" "sample_app" {
  account_id   = "sample-app-sa"
  display_name = "Sample app: publishes logs to Pub/Sub"
}

resource "google_service_account" "ingest" {
  account_id   = "ingest-log-sa"
  display_name = "ingest-log function: Pub/Sub to BigQuery"
}

resource "google_service_account" "detector" {
  account_id   = "detector-sa"
  display_name = "anomaly-detector function: reads logs, writes incidents, calls Vertex"
}

resource "google_service_account" "scheduler" {
  account_id   = "detector-scheduler-sa"
  display_name = "Cloud Scheduler: invokes the detector"
}

# Sample app: publish to the log topic only.
resource "google_pubsub_topic_iam_member" "sample_app_publisher" {
  project = var.project_id
  topic   = google_pubsub_topic.log_ingestion.name
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${google_service_account.sample_app.email}"
}

# Ingest: write rows, scoped to the one dataset.
resource "google_bigquery_dataset_iam_member" "ingest_data_editor" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.logs.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.ingest.email}"
}

# Eventarc delivers Pub/Sub events to ingest-log as this account.
resource "google_project_iam_member" "ingest_event_receiver" {
  project = var.project_id
  role    = "roles/eventarc.eventReceiver"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_cloud_run_service_iam_member" "ingest_invoker_dedicated" {
  project  = var.project_id
  location = var.region
  service  = "ingest-log"
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.ingest.email}"
}

# Detector: read and write the one dataset, run query jobs, call Gemini.
resource "google_bigquery_dataset_iam_member" "detector_data_editor" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.logs.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.detector.email}"
}

resource "google_project_iam_member" "detector_job_user_dedicated" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.detector.email}"
}

resource "google_project_iam_member" "detector_vertex_user_dedicated" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.detector.email}"
}

# Scheduler may call the detector and nothing else.
resource "google_cloud_run_service_iam_member" "scheduler_invoker_detector" {
  project  = var.project_id
  location = var.region
  service  = "anomaly-detector"
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}
