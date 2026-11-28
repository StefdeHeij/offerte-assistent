terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # The state (what Terraform has created) lives in a versioned bucket, not on a laptop.
  # The bucket is created once by hand, see infra/README.md.
  backend "gcs" {
    prefix = "offerte-assistent"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  # Needed for the billing budget when Terraform runs with your own gcloud login:
  # API calls are billed to (and quota-checked against) this project.
  billing_project       = var.project_id
  user_project_override = true
}
