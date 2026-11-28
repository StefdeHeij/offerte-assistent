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
