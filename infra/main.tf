# Everything the app needs in Google Cloud, as code.

locals {
  name = "offerte-assistent"
  services = [
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "iam.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "serviceusage.googleapis.com",
    "monitoring.googleapis.com",
    "logging.googleapis.com",
    # For the GitHub Actions link without keys (step 6b):
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
  ]
}

data "google_project" "this" {}

locals {
  anthropic_federation = {
    ANTHROPIC_FEDERATION_RULE_ID = var.anthropic_federation_rule_id
    ANTHROPIC_ORGANIZATION_ID    = var.anthropic_organization_id
    ANTHROPIC_SERVICE_ACCOUNT_ID = var.anthropic_service_account_id
  }
}

# ---------------------------------------------------------------- APIs

resource "google_project_service" "services" {
  for_each = toset(local.services)

  service            = each.value
  disable_on_destroy = false # switching an API off can break things outside this config
}

# ---------------------------------------------------------------- image storage

resource "google_artifact_registry_repository" "images" {
  repository_id = local.name
  location      = var.region
  format        = "DOCKER"
  description   = "Docker images of the offerte-assistent app"

  # A tag can't be moved to another image once pushed.
  docker_config {
    immutable_tags = true
  }

  # Delete images older than 30 days, except the 10 newest: storage costs stay near zero.
  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-newest-10"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }
  cleanup_policies {
    id     = "delete-older"
    action = "DELETE"
    condition {
      older_than = "2592000s" # 30 days; the KEEP policy above wins for the newest 10
    }
  }

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------- the app's own identity

# The app runs as this service account, not as the project's default account (which has
# broad rights). It needs no project roles: it only serves requests and, in step 6c, proves
# who it is to Anthropic.
resource "google_service_account" "app" {
  account_id   = "${local.name}-app"
  display_name = "offerte-assistent app (Cloud Run)"

  depends_on = [google_project_service.services] # the IAM API must be on first
}

# ---------------------------------------------------------------- Cloud Run

resource "google_cloud_run_v2_service" "app" {
  name                = local.name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true # set to false first if you really want `terraform destroy` to remove it

  # Anyone on the internet may open the app: it's a public website chat. This switches off the
  # invoker check instead of granting a role to "allUsers", which organisation policies
  # (domain restricted sharing) often forbid.
  invoker_iam_disabled = true

  template {
    service_account                  = google_service_account.app.email
    timeout                          = "180s" # a Claude turn: at most ~91 s, plus a token renewal
    max_instance_request_concurrency = 20

    scaling {
      min_instance_count = 0 # scale to zero: no cost when nobody uses it
      # One instance on purpose: rate limits, cost caps and the circuit breaker are kept in
      # memory, so a second instance would have its own counters and double the limits.
      # Those counters also start at zero after a restart or scale-to-zero (Cloud Run keeps an
      # idle instance at most about 15 minutes, possibly less), so the app's day cap is not a hard
      # limit. The hard limit is the spend limit set in the Anthropic Console.
      max_instance_count = 1
    }

    containers {
      # Placeholder for the very first apply. After that, deployments set the image
      # (see lifecycle below), so Terraform doesn't roll the app back.
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true # CPU only while handling a request: cheapest for low traffic
      }

      env {
        name  = "APP_MODE"
        value = var.app_mode
      }
      env {
        name  = "MAX_COST_PER_DAY_USD"
        value = var.max_cost_per_day_usd
      }

      # Sign-in at Anthropic without a key (see src/offerte_assistent/federation.py).
      # None of these is secret; only set once the federation rule exists.
      dynamic "env" {
        for_each = { for name, value in local.anthropic_federation : name => value if value != "" }
        content {
          name  = env.key
          value = env.value
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 0
        period_seconds        = 2
        failure_threshold     = 15
      }
      liveness_probe {
        http_get {
          path = "/healthz"
        }
        period_seconds    = 30
        timeout_seconds   = 3
        failure_threshold = 3
      }
    }
  }

  # Not ignored: template.revision. A deployment that tags its revision ("candidate") gives it a
  # name, and `terraform plan` then shows that name going back to null. Applying that is
  # harmless: Cloud Run creates a revision with a new generated name and the same image. Ignoring
  # the field instead makes Terraform resend the old name with new settings, which Cloud Run
  # refuses ("revision ... with different configuration already exists").
  lifecycle {
    ignore_changes = [
      template[0].containers[0].image, # set by deployments (gcloud run deploy / GitHub Actions)
      client,
      client_version,
    ]
  }

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------- budget alert

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account
  display_name    = "${local.name} monthly"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      # No currency_code: it then follows the billing account's own currency.
      units = tostring(var.monthly_budget)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }

  depends_on = [google_project_service.services]
}
