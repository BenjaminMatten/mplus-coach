terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com",
  ])

  sa_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudsql.client",
    "roles/cloudtrace.agent",
    "roles/dlp.user",
    "roles/logging.logWriter",
    "roles/secretmanager.secretAccessor",
  ])
}

resource "google_project_service" "apis" {
  for_each           = local.required_apis
  service            = each.value
  disable_on_destroy = false
}

resource "google_service_account" "runtime" {
  account_id   = "${var.service_name}-sa"
  display_name = "Mythic+ Coach ADK Runtime Service Account"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "runtime_roles" {
  for_each = local.sa_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_artifact_registry_repository" "containers" {
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for Mythic+ Warcraft Logs Coach ADK agent."
  format        = "DOCKER"
  depends_on    = [google_project_service.apis]
}

# Secret Manager shells (populate secret versions out-of-band; never commit secret values).
resource "google_secret_manager_secret" "wcl_client_id" {
  secret_id = "wcl-client-id"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret" "wcl_client_secret" {
  secret_id = "wcl-client-secret"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret" "session_db_url" {
  secret_id = "mplus-session-db-url"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

# Persistent PostgreSQL instance backing ADK DatabaseSessionService in GCP.
resource "random_password" "db_password" {
  length  = 24
  special = false
}

resource "google_sql_database_instance" "sessions" {
  name                = "${var.service_name}-sessions"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = true

  settings {
    tier = "db-f1-micro"
    backup_configuration {
      enabled = true
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_sql_database" "sessions_db" {
  name     = "mplus_coach"
  instance = google_sql_database_instance.sessions.name
}

resource "google_sql_user" "sessions_user" {
  name     = "mplus_coach"
  instance = google_sql_database_instance.sessions.name
  password = random_password.db_password.result
}

resource "google_secret_manager_secret_version" "session_db_url_v1" {
  secret      = google_secret_manager_secret.session_db_url.id
  secret_data = "postgresql+asyncpg://mplus_coach:${random_password.db_password.result}@/mplus_coach?host=/cloudsql/${google_sql_database_instance.sessions.connection_name}"
}

resource "google_cloud_run_v2_service" "coach_api" {
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.runtime.email

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.sessions.connection_name]
      }
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "MPLUS_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "MPLUS_REASONING_MODEL"
        value = var.reasoning_model
      }
      env {
        name  = "USE_SECRET_MANAGER"
        value = "TRUE"
      }
      env {
        name  = "ENABLE_CLOUD_LOGGING"
        value = "TRUE"
      }
      env {
        name  = "ENABLE_CLOUD_TRACE"
        value = "TRUE"
      }
      env {
        name  = "ENABLE_CLOUD_DLP"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY"
        value = "TRUE"
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE"
        value = var.model_armor_template
      }
      env {
        name  = "AGENT_ENGINE_ID"
        value = var.agent_engine_id
      }

      env {
        name = "WCL_CLIENT_ID"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.wcl_client_id.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "WCL_CLIENT_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.wcl_client_secret.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "SESSION_DB_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_url.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_iam_member.runtime_roles,
    google_secret_manager_secret_version.session_db_url_v1,
  ]
}
