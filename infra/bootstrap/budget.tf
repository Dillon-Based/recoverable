# Account-wide monthly spend alert, not filtered to Recoverable: anything left
# running counts, tagged or not.

variable "budget_limit_usd" {
  description = "Monthly cost limit in USD."
  type        = number
  default     = 50
  validation {
    condition     = var.budget_limit_usd > 0
    error_message = "budget_limit_usd must be positive."
  }
}

# No default: the address never goes in the repository (use TF_VAR_budget_email).
variable "budget_email" {
  description = "Address that receives the budget alerts."
  type        = string
  sensitive   = true
}

resource "aws_budgets_budget" "monthly" {
  name         = "recoverable-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.budget_limit_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_email]
  }
}
