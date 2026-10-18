# Function source lives in a managed bucket. Zips are built from the repo, so
# there is no more copy-then-deploy step and a rebuild needs only `terraform apply`.

resource "google_storage_bucket" "function_source" {
  name                        = "${var.project_id}-function-source"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
}

# Cloud Build runs as the default compute account and must read the source zips.
resource "google_storage_bucket_iam_member" "build_reads_source" {
  bucket = google_storage_bucket.function_source.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${local.compute_sa}"
}

data "archive_file" "ingest_log" {
  type        = "zip"
  output_path = "${path.module}/.build/ingest-log.zip"

  source {
    content  = file("${path.module}/../../app/detection/main.py")
    filename = "main.py"
  }
  source {
    content  = file("${path.module}/ingest-requirements.txt")
    filename = "requirements.txt"
  }
}

resource "google_storage_bucket_object" "ingest_log" {
  name   = "ingest-log/${data.archive_file.ingest_log.output_md5}.zip"
  bucket = google_storage_bucket.function_source.name
  source = data.archive_file.ingest_log.output_path
}

# Remove this import block after the first successful apply.
import {
  to = google_cloudfunctions2_function.ingest_log
  id = "projects/jio-cloud-training/locations/us-west1/functions/ingest-log"
}

resource "google_cloudfunctions2_function" "ingest_log" {
  name     = "ingest-log"
  location = var.region

  build_config {
    runtime         = "python311"
    entry_point     = "process_log_message"
    service_account = "projects/${var.project_id}/serviceAccounts/${local.compute_sa}"

    source {
      storage_source {
        bucket = google_storage_bucket.function_source.name
        object = google_storage_bucket_object.ingest_log.name
      }
    }
  }

  service_config {
    available_memory                 = "256Mi"
    available_cpu                    = "0.1666"
    timeout_seconds                  = 60
    max_instance_count               = 5
    max_instance_request_concurrency = 1
    ingress_settings                 = "ALLOW_ALL"
    service_account_email            = google_service_account.ingest.email

    environment_variables = {
      GOOGLE_CLOUD_PROJECT = var.project_id
      LOG_EXECUTION_ID     = "true"
    }
  }

  event_trigger {
    trigger_region        = var.region
    event_type            = "google.cloud.pubsub.topic.v1.messagePublished"
    pubsub_topic          = google_pubsub_topic.log_ingestion.id
    retry_policy          = "RETRY_POLICY_DO_NOT_RETRY"
    service_account_email = google_service_account.ingest.email
  }
}

data "archive_file" "detector" {
  type        = "zip"
  output_path = "${path.module}/.build/anomaly-detector.zip"

  source {
    content  = file("${path.module}/../../app/detector-service/main.py")
    filename = "main.py"
  }
  source {
    content  = file("${path.module}/../../app/detection/incidents_store.py")
    filename = "incidents_store.py"
  }
  source {
    content  = file("${path.module}/../../app/detection/vertex_summary.py")
    filename = "vertex_summary.py"
  }
  source {
    content  = file("${path.module}/../../app/detector-service/requirements.txt")
    filename = "requirements.txt"
  }
}

resource "google_storage_bucket_object" "detector" {
  name   = "anomaly-detector/${data.archive_file.detector.output_md5}.zip"
  bucket = google_storage_bucket.function_source.name
  source = data.archive_file.detector.output_path
}

# Remove this import block after the first successful apply.
import {
  to = google_cloudfunctions2_function.detector
  id = "projects/jio-cloud-training/locations/us-west1/functions/anomaly-detector"
}

resource "google_cloudfunctions2_function" "detector" {
  name     = "anomaly-detector"
  location = var.region

  build_config {
    runtime         = "python312"
    entry_point     = "run_detection"
    service_account = "projects/${var.project_id}/serviceAccounts/${local.compute_sa}"

    source {
      storage_source {
        bucket = google_storage_bucket.function_source.name
        object = google_storage_bucket_object.detector.name
      }
    }
  }

  service_config {
    available_memory                 = "256M"
    available_cpu                    = "0.1666"
    timeout_seconds                  = 60
    max_instance_count               = 3
    max_instance_request_concurrency = 1
    ingress_settings                 = "ALLOW_ALL"
    service_account_email            = google_service_account.detector.email

    environment_variables = {
      GOOGLE_CLOUD_PROJECT = var.project_id
      LOG_EXECUTION_ID     = "true"
      USE_LIVE_VERTEX_AI   = "true"
      VERTEX_MODEL         = "gemini-2.5-flash"
      VERTEX_AI_REGION     = var.region
    }
  }
}
