output "service_url" {
  description = "Cloud Run HTTPS URL for the Mythic+ Coach API."
  value       = google_cloud_run_v2_service.coach_api.uri
}

output "runtime_service_account" {
  description = "Least-privilege runtime service account email."
  value       = google_service_account.runtime.email
}

output "cloud_sql_connection_name" {
  description = "Cloud SQL PostgreSQL connection name backing DatabaseSessionService."
  value       = google_sql_database_instance.sessions.connection_name
}

output "artifact_registry_repo" {
  description = "Artifact Registry repository path for container builds."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.containers.repository_id}"
}
