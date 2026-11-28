# GitHub Actions deploys to Cloud Run without a stored key (Workload Identity Federation).
#
# On every run GitHub hands the workflow a short-lived signed token that says which repository
# and branch it runs for. Google checks that token against the rules below and, if they match,
# lets the workflow act as the deployer service account for a few minutes. No JSON key exists
# anywhere, so there is nothing to leak or rotate.

variable "github_repository" {
  description = "GitHub repository as OWNER/NAME, for the workflow check."
  type        = string
  default     = "StefdeHeij/offerte-assistent"
}

variable "github_repository_id" {
  description = "Numeric ID of the GitHub repository (gh api repos/OWNER/REPO --jq .id). Unlike the name, it can't be taken over after a rename or delete."
  type        = string
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"

  depends_on = [google_project_service.services]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "GitHub Actions OIDC"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
    "attribute.ref"           = "assertion.ref"
    "attribute.workflow_ref"  = "assertion.workflow_ref"
    "attribute.repository"    = "assertion.repository"
    "attribute.event_name"    = "assertion.event_name"
  }

  # Only this repository, only the main branch, only a push (not a pull request from a fork),
  # only the CI workflow, and only its "production" environment (which GitHub itself limits to
  # main, see infra/README.md). Another workflow added later can't deploy.
  attribute_condition = join(" && ", [
    "assertion.repository_id == '${var.github_repository_id}'",
    "assertion.ref == 'refs/heads/main'",
    "assertion.event_name == 'push'",
    "assertion.environment == 'production'",
    "assertion.workflow_ref.startsWith('${var.github_repository}/.github/workflows/ci.yml@refs/heads/main')",
  ])
}

# The identity GitHub Actions becomes. It can push images and roll out a new revision of this
# one service, and nothing else.
resource "google_service_account" "deployer" {
  account_id   = "github-deployer"
  display_name = "GitHub Actions deployer"

  depends_on = [google_project_service.services]
}

resource "google_service_account_iam_member" "github_can_be_deployer" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository_id/${var.github_repository_id}"
}

# Push images to this repository only.
resource "google_artifact_registry_repository_iam_member" "deployer_push" {
  repository = google_artifact_registry_repository.images.name
  location   = google_artifact_registry_repository.images.location
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.deployer.email}"
}

# Deploy new revisions of this service only.
resource "google_cloud_run_v2_service_iam_member" "deployer_deploy" {
  name     = google_cloud_run_v2_service.app.name
  location = google_cloud_run_v2_service.app.location
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.deployer.email}"
}

# A new revision runs as the app's service account; deploying it requires "acting as" that
# account. Granted on that one account, not project-wide.
resource "google_service_account_iam_member" "deployer_acts_as_app" {
  service_account_id = google_service_account.app.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

output "github_workload_identity_provider" {
  description = "Goes into the deploy workflow (not secret)."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "github_deployer_service_account" {
  description = "Goes into the deploy workflow (not secret)."
  value       = google_service_account.deployer.email
}
