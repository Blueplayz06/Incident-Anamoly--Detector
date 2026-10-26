# sample-app is built and deployed with `gcloud run deploy --source`, which
# produces a new image on every deploy. Terraform owns the service's identity,
# scaling and settings and ignores the image, so a source deploy is not drift.

# Remove this import block after the first successful apply.
import {
  to = google_cloud_run_v2_service.sample_app
  id = "projects/jio-cloud-training/locations/us-west1/services/sample-app"
}

resource "google_cloud_run_v2_service" "sample_app" {
  name     = "sample-app"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account                  = google_service_account.sample_app.email
    timeout                          = "300s"
    max_instance_request_concurrency = 80

    scaling {
      max_instance_count = 5
    }

    containers {
      image = "us-west1-docker.pkg.dev/jio-cloud-training/cloud-run-source-deploy/sample-app@sha256:17e10fd484968db6d46e4112871c0377548f825e15a58ea1445445c803f6f780"

      ports {
        container_port = 8080
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }

      resources {
        limits = {
          cpu    = "1000m"
          memory = "512Mi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
      template[0].labels,
      template[0].annotations,
      template[0].containers[0].image,
    ]
  }
}

resource "google_cloud_run_v2_service_iam_member" "sample_app_demo_invoker" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.sample_app.name
  role     = "roles/run.invoker"
  member   = "user:${var.demo_user_email}"
}
