terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }

  # Remote state backend — points at the GCS bucket created for this project.
  # The state bucket exists and is in use (created once with
  # gsutil mb -l us-west1 gs://<project>-tfstate/).
  backend "gcs" {
    bucket = "jio-cloud-training-tfstate"
    prefix = "terraform/state"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
