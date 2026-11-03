# Runtime pieces of the anomaly detector that were first created with gcloud
# (app/detector-service/deploy.sh): the Cloud Scheduler job and the IAM grants the
# default compute service account needs. The function itself is still deployed with
# gcloud and is only read here through a data source.

data "google_project" "this" {
  project_id = var.project_id
}

locals {
  compute_sa = "${data.google_project.this.number}-compute@developer.gserviceaccount.com"
}

# Calls the detector every minute with an OIDC token (the org blocks public access).
resource "google_cloud_scheduler_job" "detector" {
  name             = "detector-job"
  region           = var.region
  schedule         = "* * * * *"
  time_zone        = "Etc/UTC"
  attempt_deadline = "180s"

  http_target {
    http_method = "POST"
    uri         = "${google_cloudfunctions2_function.detector.service_config[0].uri}/"

    oidc_token {
      service_account_email = google_service_account.scheduler.email
      audience              = google_cloudfunctions2_function.detector.service_config[0].uri
    }
  }
}

# Running queries needs jobs.create; bigquery.dataEditor alone does not include it.
resource "google_project_iam_member" "detector_bigquery_job_user" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${local.compute_sa}"
}

resource "google_project_iam_member" "runtime_bigquery_data_editor" {
  project = var.project_id
  role    = "roles/bigquery.dataEditor"
  member  = "serviceAccount:${local.compute_sa}"
}

# Scheduler -> detector, and Eventarc -> ingest-log, both authenticate as this account.
resource "google_cloud_run_service_iam_member" "detector_invoker" {
  project  = var.project_id
  location = var.region
  service  = "anomaly-detector"
  role     = "roles/run.invoker"
  member   = "serviceAccount:${local.compute_sa}"
}

resource "google_cloud_run_service_iam_member" "ingest_invoker" {
  project  = var.project_id
  location = var.region
  service  = "ingest-log"
  role     = "roles/run.invoker"
  member   = "serviceAccount:${local.compute_sa}"
}

# The sample app publishes logs straight to Pub/Sub.
resource "google_pubsub_topic_iam_member" "app_publisher" {
  project = var.project_id
  topic   = google_pubsub_topic.log_ingestion.name
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${local.compute_sa}"
}

# The detector calls Gemini on Vertex AI to write incident summaries.
resource "google_project_iam_member" "detector_vertex_user" {
  #checkov:skip=CKV_GCP_46:Pending removal once the rehearsal confirms Gemini works on detector-sa
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${local.compute_sa}"
}
