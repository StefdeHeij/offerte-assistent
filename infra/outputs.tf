output "url" {
  description = "Public URL of the app."
  value       = google_cloud_run_v2_service.app.uri
}

output "image_repository" {
  description = "Where images are pushed: <this>/app:<tag>."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "app_service_account" {
  description = "The app's identity. Step 6c links it to Anthropic (Console > Workload identity > Google Cloud)."
  value       = google_service_account.app.email
}

output "app_service_account_unique_id" {
  description = "Numeric ID of that service account: the `sub` claim the Anthropic federation rule must match."
  value       = google_service_account.app.unique_id
}
