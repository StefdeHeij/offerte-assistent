# Monitoring: hear it from Google when something goes wrong, before a customer notices.
#
# Everything is built on what the app already logs (one JSON object per line, see
# src/offerte_assistent/logs.py) plus Cloud Run's own metrics. Log-based metrics count
# specific log lines; alert policies e-mail you when a count crosses a line.

variable "alert_email" {
  description = "Where alerts go. Kept in terraform.tfvars, which git ignores."
  type        = string

  validation {
    condition     = can(regex("^[^@ ]+@[^@ ]+\\.[^@ ]+$", var.alert_email))
    error_message = "alert_email must be an e-mail address."
  }
}

# Cost: uptime checks and log-based metrics fit in the free tiers. Google has announced it
# will start charging for alert conditions (about $1.50 per condition per month) no sooner
# than September 2027; revisit the four metric-based alerts below before then.

locals {
  # Log lines written by the app on this Cloud Run service.
  app_logs = join(" AND ", [
    "resource.type=\"cloud_run_revision\"",
    "resource.labels.service_name=\"${google_cloud_run_v2_service.app.name}\"",
    "jsonPayload.logger:\"offerte_assistent\"",
  ])
  metric_prefix = "logging.googleapis.com/user"
}

resource "google_monitoring_notification_channel" "email" {
  display_name = "offerte-assistent alerts"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------- log-based metrics

resource "google_logging_metric" "chat_turns" {
  name        = "offerte/chat_turns"
  description = "Chat turns answered, by mode (live or mock)."
  filter      = "${local.app_logs} AND jsonPayload.message=\"chat turn\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key = "mode"
    }
  }
  label_extractors = { mode = "EXTRACT(jsonPayload.mode)" }

  depends_on = [google_project_service.services]
}

resource "google_logging_metric" "claude_calls" {
  name        = "offerte/claude_calls"
  description = "Successful calls to Claude (each costs about $0.02)."
  filter      = "${local.app_logs} AND jsonPayload.message=\"claude call\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.services]
}

resource "google_logging_metric" "claude_failures" {
  name        = "offerte/claude_failures"
  description = "Failed calls to Claude, by error type."
  filter      = "${local.app_logs} AND jsonPayload.message=\"claude call failed\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key = "error"
    }
  }
  label_extractors = { error = "EXTRACT(jsonPayload.error)" }

  depends_on = [google_project_service.services]
}

resource "google_logging_metric" "fallbacks" {
  name        = "offerte/fallbacks"
  description = "Conversations newly switched to the questionnaire without AI (logged as WARNING)."
  filter      = "${local.app_logs} AND jsonPayload.message=\"fallback questionnaire\" AND severity=WARNING"
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.services]
}

resource "google_logging_metric" "rate_limited" {
  name        = "offerte/rate_limited"
  description = "Chat requests refused by the rate limit."
  filter      = "${local.app_logs} AND jsonPayload.message=\"rate limited\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------- uptime check

# Google opens /health every 5 minutes from three places. (/healthz is reserved by Cloud
# Run's front end.) Side effect: the instance mostly stays warm, so visitors wait less and
# the in-memory limits are reset less often.
resource "google_monitoring_uptime_check_config" "health" {
  display_name     = "offerte-assistent /health"
  period           = "300s"
  timeout          = "10s"
  selected_regions = ["EUROPE", "USA_VIRGINIA", "USA_OREGON"] # 3 is the minimum

  http_check {
    path         = "/health"
    port         = 443
    use_ssl      = true
    validate_ssl = true
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = trimprefix(google_cloud_run_v2_service.app.uri, "https://")
    }
  }

  content_matchers {
    content = "\"status\":\"ok\""
    matcher = "CONTAINS_STRING"
  }

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------- alerts

locals {
  alert_defaults = {
    channels   = [google_monitoring_notification_channel.email.id]
    auto_close = "86400s" # an alert closes itself a day after the problem is gone
  }
}

resource "google_monitoring_alert_policy" "down" {
  display_name          = "offerte-assistent is down"
  combiner              = "OR"
  notification_channels = local.alert_defaults.channels
  alert_strategy {
    auto_close = local.alert_defaults.auto_close
  }

  conditions {
    display_name = "/health fails from more than one region"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\"",
        "resource.type=\"uptime_url\"",
        "metric.label.check_id=\"${google_monitoring_uptime_check_config.health.uptime_check_id}\"",
      ])
      comparison      = "COMPARISON_GT"
      threshold_value = 1
      duration        = "600s"
      aggregations {
        alignment_period     = "1200s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.label.*"]
      }
      trigger {
        count = 1
      }
    }
  }

  documentation {
    content = "The public URL doesn't answer /health. Check Cloud Run > offerte-assistent > Revisions and Logs."
  }
}

resource "google_monitoring_alert_policy" "server_errors" {
  display_name          = "offerte-assistent server errors"
  combiner              = "OR"
  notification_channels = local.alert_defaults.channels
  alert_strategy {
    auto_close = local.alert_defaults.auto_close
  }

  conditions {
    display_name = "More than 3 responses with status 5xx in 5 minutes"
    condition_threshold {
      filter = join(" AND ", [
        "metric.type=\"run.googleapis.com/request_count\"",
        "resource.type=\"cloud_run_revision\"",
        "resource.label.service_name=\"${google_cloud_run_v2_service.app.name}\"",
        "metric.label.response_code_class=\"5xx\"",
      ])
      comparison      = "COMPARISON_GT"
      threshold_value = 3
      duration        = "0s"
      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_DELTA"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }

  documentation {
    content = "The app answers with server errors. Logs: filter on severity>=ERROR and look at the request_id."
  }
}

resource "google_monitoring_alert_policy" "fallbacks" {
  display_name          = "offerte-assistent falls back to the questionnaire"
  combiner              = "OR"
  notification_channels = local.alert_defaults.channels
  alert_strategy {
    auto_close = local.alert_defaults.auto_close
  }

  conditions {
    display_name = "More than 3 conversations switched to the questionnaire in 15 minutes"
    condition_threshold {
      filter          = "metric.type=\"${local.metric_prefix}/${google_logging_metric.fallbacks.name}\" AND resource.type=\"cloud_run_revision\""
      comparison      = "COMPARISON_GT"
      threshold_value = 3
      duration        = "0s"
      aggregations {
        alignment_period     = "900s"
        per_series_aligner   = "ALIGN_DELTA"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }

  documentation {
    content = "Claude is unreachable, the circuit breaker is open, or a cost cap is reached. The `reason` field of the 'fallback questionnaire' log lines says which."
  }
}

resource "google_monitoring_alert_policy" "usage_spike" {
  display_name          = "offerte-assistent unusual AI usage"
  combiner              = "OR"
  notification_channels = local.alert_defaults.channels
  alert_strategy {
    auto_close = local.alert_defaults.auto_close
  }

  conditions {
    display_name = "More than 60 Claude calls in an hour (about $1.20)"
    condition_threshold {
      filter          = "metric.type=\"${local.metric_prefix}/${google_logging_metric.claude_calls.name}\" AND resource.type=\"cloud_run_revision\""
      comparison      = "COMPARISON_GT"
      threshold_value = 60
      duration        = "0s"
      aggregations {
        alignment_period     = "3600s"
        per_series_aligner   = "ALIGN_DELTA"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }

  documentation {
    content = "Much more chat traffic than a demo gets: a bot or abuse? The day cap and the Anthropic spend limit still apply. Check the rate_limited metric and the request logs."
  }
}

resource "google_monitoring_alert_policy" "error_logs" {
  display_name          = "offerte-assistent logged an error"
  combiner              = "OR"
  notification_channels = local.alert_defaults.channels
  alert_strategy {
    auto_close = local.alert_defaults.auto_close
    notification_rate_limit {
      period = "3600s" # at most one e-mail an hour
    }
  }

  conditions {
    display_name = "A log line with severity ERROR or worse (e.g. 'circuit opened', an unhandled error)"
    condition_matched_log {
      # The app's own loggers and uvicorn's (e.g. a failed startup). Not Cloud Run's request
      # log, which marks every 5xx as ERROR: the server_errors alert covers those.
      filter = join(" AND ", [
        "resource.type=\"cloud_run_revision\"",
        "resource.labels.service_name=\"${google_cloud_run_v2_service.app.name}\"",
        "severity>=ERROR",
        "(jsonPayload.logger:\"offerte_assistent\" OR jsonPayload.logger:\"uvicorn\")",
      ])
    }
  }

  documentation {
    content = "Open Logs Explorer with the same filter; every line carries a request_id."
  }
}

# ---------------------------------------------------------------- dashboard

# Fields that are 0 or empty are left out of the JSON: the API drops them, and Terraform would
# otherwise see a difference on every plan.

locals {
  run_filter = "resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${google_cloud_run_v2_service.app.name}\""

  # One chart: a list of (metric filter, aligner, reducer, group by) series.
  charts = [
    {
      title = "Chat turns per hour (by mode)"
      series = [{
        filter = "metric.type=\"${local.metric_prefix}/${google_logging_metric.chat_turns.name}\" AND resource.type=\"cloud_run_revision\""
        group  = ["metric.label.mode"]
      }]
    },
    {
      title = "Claude calls per hour (about $0.02 each)"
      series = [{
        filter = "metric.type=\"${local.metric_prefix}/${google_logging_metric.claude_calls.name}\" AND resource.type=\"cloud_run_revision\""
        group  = []
      }]
    },
    {
      title = "Fallbacks to the questionnaire, failed Claude calls, rate-limited requests"
      series = [
        {
          filter = "metric.type=\"${local.metric_prefix}/${google_logging_metric.fallbacks.name}\" AND resource.type=\"cloud_run_revision\""
          group  = []
        },
        {
          filter = "metric.type=\"${local.metric_prefix}/${google_logging_metric.claude_failures.name}\" AND resource.type=\"cloud_run_revision\""
          group  = ["metric.label.error"]
        },
        {
          filter = "metric.type=\"${local.metric_prefix}/${google_logging_metric.rate_limited.name}\" AND resource.type=\"cloud_run_revision\""
          group  = []
        },
      ]
    },
    {
      title = "Requests per hour by status class (includes the uptime checks, about 36 an hour)"
      series = [{
        filter = "metric.type=\"run.googleapis.com/request_count\" AND ${local.run_filter}"
        group  = ["metric.label.response_code_class"]
      }]
    },
  ]
}

resource "google_monitoring_dashboard" "app" {
  dashboard_json = jsonencode({
    displayName = "offerte-assistent"
    mosaicLayout = {
      columns = 12
      tiles = concat(
        [for i, chart in local.charts : merge(
          (i % 2) == 0 ? {} : { xPos = 6 },
          floor(i / 2) == 0 ? {} : { yPos = floor(i / 2) * 4 },
          {
            width  = 6
            height = 4
            widget = {
              title = chart.title
              xyChart = {
                dataSets = [for s in chart.series : {
                  plotType = "STACKED_BAR"
                  timeSeriesQuery = {
                    timeSeriesFilter = {
                      filter = s.filter
                      aggregation = merge(
                        {
                          alignmentPeriod    = "3600s"
                          perSeriesAligner   = "ALIGN_DELTA"
                          crossSeriesReducer = "REDUCE_SUM"
                        },
                        length(s.group) > 0 ? { groupByFields = s.group } : {},
                      )
                    }
                  }
                }]
              }
            }
        })],
        [{
          yPos   = 8
          width  = 6
          height = 4
          widget = {
            title = "Response time (95th percentile)"
            xyChart = {
              dataSets = [{
                plotType = "LINE"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/request_latencies\" AND ${local.run_filter}"
                    aggregation = {
                      alignmentPeriod    = "300s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MAX"
                    }
                  }
                }
              }]
            }
          }
          }, {
          xPos   = 6
          yPos   = 8
          width  = 6
          height = 4
          widget = {
            title = "Running instances"
            xyChart = {
              dataSets = [{
                plotType = "LINE"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/container/instance_count\" AND ${local.run_filter}"
                    aggregation = {
                      alignmentPeriod    = "300s"
                      perSeriesAligner   = "ALIGN_MAX"
                      crossSeriesReducer = "REDUCE_SUM"
                    }
                  }
                }
              }]
            }
          }
        }]
      )
    }
  })

  depends_on = [google_project_service.services]
}

output "dashboard_url" {
  description = "The monitoring dashboard in the Google Cloud console."
  value       = "https://console.cloud.google.com/monitoring/dashboards/builder/${element(split("/", google_monitoring_dashboard.app.id), length(split("/", google_monitoring_dashboard.app.id)) - 1)}?project=${var.project_id}"
}
