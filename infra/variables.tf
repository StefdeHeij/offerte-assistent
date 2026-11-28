variable "project_id" {
  description = "Google Cloud project ID."
  type        = string
}

variable "region" {
  description = "Region for Cloud Run and Artifact Registry. europe-west4 is Eemshaven, the Netherlands."
  type        = string
  default     = "europe-west4"
}

variable "billing_account" {
  description = "Billing account ID (gcloud billing accounts list), for the budget alert."
  type        = string
}

variable "monthly_budget" {
  description = "Monthly budget, in whole units of the billing account's currency. E-mail at 50%, 90% and 100%; it warns, it doesn't stop anything."
  type        = number
  default     = 10

  validation {
    condition     = var.monthly_budget > 0 && var.monthly_budget == floor(var.monthly_budget)
    error_message = "monthly_budget must be a positive whole number."
  }
}

variable "app_mode" {
  description = "APP_MODE for the app: mock (fixed scenario, no AI) or live (calls Claude)."
  type        = string
  default     = "mock"

  validation {
    condition     = contains(["mock", "live"], var.app_mode)
    error_message = "app_mode must be mock or live."
  }
}

variable "max_cost_per_day_usd" {
  description = "Daily cap on Claude spend inside the app. Above it the chat falls back to the questionnaire."
  type        = string
  default     = "1.00"
}

# From the Anthropic Console (Workload identity > Google Cloud). IDs, not secrets.
variable "anthropic_federation_rule_id" {
  description = "Anthropic federation rule (fdrl_...) that lets the app's service account sign in."
  type        = string
  default     = ""

  validation {
    condition     = var.anthropic_federation_rule_id == "" || can(regex("^fdrl_", var.anthropic_federation_rule_id))
    error_message = "anthropic_federation_rule_id must start with fdrl_, or be empty."
  }
}

variable "anthropic_organization_id" {
  description = "Anthropic organization ID (UUID)."
  type        = string
  default     = ""

  validation {
    condition     = var.anthropic_organization_id == "" || can(regex("^[0-9a-f-]{36}$", var.anthropic_organization_id))
    error_message = "anthropic_organization_id must be a UUID, or be empty."
  }
}

variable "anthropic_service_account_id" {
  description = "Anthropic service account (svac_...) the rule targets."
  type        = string
  default     = ""

  validation {
    condition     = var.anthropic_service_account_id == "" || can(regex("^svac_", var.anthropic_service_account_id))
    error_message = "anthropic_service_account_id must start with svac_, or be empty."
  }
}
