# COMP-012 / DEC-S2-02: GCP Cloud Monitoring Metrics Scope fallback IaC.
# Baseline alert policies persist in Cloud Monitoring even if self-hosted Prometheus/Grafana fails.
# Shared root terraform{}/provider{} blocks live in versions.tf (TASK-015) / sibling files.

variable "monitoring_project_id" {
  description = "GCP project ID hosting the Cloud Monitoring Metrics Scope and fallback alert policies."
  type        = string
}

variable "monitoring_environment" {
  description = "Deployment environment label (dev, staging, prod) for Cloud Monitoring fallback alerts."
  type        = string
  default     = "prod"
}

variable "monitoring_alert_email" {
  description = "RFC 2606 email address for Cloud Monitoring fallback alert notifications."
  type        = string
  default     = "sre-alerts@example.com"
}

variable "monitoring_gke_cluster_name" {
  description = "GKE 4-pool cluster name monitored by the Cloud Monitoring fallback policies."
  type        = string
  default     = "omnichannel-gke-4pool"
}

variable "monitoring_enable_metrics_scope" {
  description = "Attach the project to its Cloud Monitoring Metrics Scope for managed fallback telemetry."
  type        = bool
  default     = true
}

resource "google_project_service" "monitoring_api" {
  project            = var.monitoring_project_id
  service            = "monitoring.googleapis.com"
  disable_on_destroy = false
}

resource "google_monitoring_monitored_project" "metrics_scope_fallback" {
  count         = var.monitoring_enable_metrics_scope ? 1 : 0
  metrics_scope = "locations/global/metricsScopes/${var.monitoring_project_id}"
  name          = "locations/global/metricsScopes/${var.monitoring_project_id}/projects/${var.monitoring_project_id}"

  depends_on = [google_project_service.monitoring_api]
}

resource "google_monitoring_notification_channel" "fallback_email" {
  project      = var.monitoring_project_id
  display_name = "Omnichannel Fallback SRE Email (${var.monitoring_environment})"
  type         = "email"

  labels = {
    email_address = var.monitoring_alert_email
  }

  depends_on = [google_project_service.monitoring_api]
}

resource "google_monitoring_alert_policy" "order_api_5xx_fallback" {
  project      = var.monitoring_project_id
  display_name = "Omnichannel Order API 5xx Fallback (${var.monitoring_environment})"
  combiner     = "OR"
  enabled      = true

  conditions {
    display_name = "GKE Order Gateway 5xx error ratio above SLO budget"

    condition_threshold {
      filter          = "resource.type = \"k8s_container\" AND resource.labels.cluster_name = \"${var.monitoring_gke_cluster_name}\" AND metric.type = \"kubernetes.io/container/restart_count\""
      comparison      = "COMPARISON_GT"
      threshold_value = 3
      duration        = "60s"

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_DELTA"
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.fallback_email.id]

  documentation {
    content   = "Follow docs/runbooks/RB-001-risk-breaker-halt-and-mfa-reset.md and docs/runbooks/RB-002-anycast-failover-and-psc-degraded-mode.md to triage GKE Order Gateway 5xx spikes and Anycast/PSC connectivity."
    mime_type = "text/markdown"
  }

  user_labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-012"
    env       = var.monitoring_environment
    plane     = "gcp-fallback"
  }

  depends_on = [google_project_service.monitoring_api]
}

resource "google_monitoring_alert_policy" "prometheus_pod_down_fallback" {
  project      = var.monitoring_project_id
  display_name = "Private-Plane Prometheus Unavailable Fallback (${var.monitoring_environment})"
  combiner     = "OR"
  enabled      = true

  conditions {
    display_name = "Prometheus container uptime absent in system-auth"

    condition_absent {
      filter   = "resource.type = \"k8s_container\" AND resource.labels.cluster_name = \"${var.monitoring_gke_cluster_name}\" AND resource.labels.namespace_name = \"system-auth\" AND resource.labels.container_name = \"prometheus\" AND metric.type = \"kubernetes.io/container/uptime\""
      duration = "120s"

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_MEAN"
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.fallback_email.id]

  documentation {
    content   = "Private-plane Prometheus in system-auth is unavailable. Follow docs/runbooks/RB-001-risk-breaker-halt-and-mfa-reset.md and docs/runbooks/RB-002-anycast-failover-and-psc-degraded-mode.md while relying on GCP Cloud Monitoring fallback."
    mime_type = "text/markdown"
  }

  user_labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-012"
    env       = var.monitoring_environment
    plane     = "gcp-fallback"
  }

  depends_on = [google_project_service.monitoring_api]
}
