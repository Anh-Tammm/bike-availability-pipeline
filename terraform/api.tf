# ---------- Read-only API, served by Cloud Run ----------

locals {
  api_image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.containers.repository_id}/api"
}

# Dedicated identity, read-only
resource "google_service_account" "api" {
  account_id   = "bike-api"
  display_name = "Bike API (read-only)"
}

# Read the marts only (not raw, not staging)
resource "google_bigquery_dataset_iam_member" "api_marts" {
  dataset_id = google_bigquery_dataset.layers["marts"].dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.api.email}"
}

# Run query jobs (each one capped by maximum_bytes_billed in the code)
resource "google_project_iam_member" "api_job_user" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.api.email}"
}

# Read the raw snapshots, for /now
resource "google_storage_bucket_iam_member" "api_raw_reader" {
  bucket = google_storage_bucket.raw.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.api.email}"
}

resource "google_cloud_run_v2_service" "api" {
  name     = "bike-api"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account                  = google_service_account.api.email
    max_instance_request_concurrency = 40

    scaling {
      min_instance_count = 0 # scale to zero: no cost when idle
      max_instance_count = 1 # hard ceiling on cost and on BigQuery load
    }

    containers {
      image = "${local.api_image}:latest"

      ports {
        container_port = 8080
      }

      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCS_BUCKET"
        value = google_storage_bucket.raw.name
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      startup_probe {
        http_get {
          path = "/health"
        }
      }
    }
  }

  # Terraform owns the service; the CD owns the image version and the traffic split
  lifecycle {
    ignore_changes = [
      template[0].containers[0].image,
      traffic,
      client,
      client_version,
    ]
  }

  depends_on = [
    google_bigquery_dataset_iam_member.api_marts,
    google_project_iam_member.api_job_user,
    google_storage_bucket_iam_member.api_raw_reader,
  ]
}

# Public, read-only API
resource "google_cloud_run_v2_service_iam_member" "api_public" {
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# The CD may deploy new revisions of this service, running as bike-api
resource "google_cloud_run_v2_service_iam_member" "deployer_api" {
  location = google_cloud_run_v2_service.api.location
  name     = google_cloud_run_v2_service.api.name
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_service_account_iam_member" "deployer_actas_api" {
  service_account_id = google_service_account.api.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

output "api_url" {
  value = google_cloud_run_v2_service.api.uri
}