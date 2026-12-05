# COMP-011: BigQuery US Multi-Region 90-Day (7776000000 ms) Hot Tick & Audit Replay IaC.
# Shared GCP root provider blocks live in versions.tf / spanner_ledger.tf coexistence rules.

variable "bq_project_id" {
  description = "GCP project ID hosting the BigQuery US multi-region 90-day hot analytical replay dataset."
  type        = string
}

variable "bq_environment" {
  description = "Deployment environment label (dev, staging, prod) for BigQuery hot replay."
  type        = string
  default     = "prod"
}

variable "bq_hot_retention_days" {
  description = "BigQuery hot analytical replay retention window in days (90 days = 7776000000 ms)."
  type        = number
  default     = 90

  validation {
    condition     = var.bq_hot_retention_days >= 1 && var.bq_hot_retention_days <= 90
    error_message = "BigQuery hot replay retention must be between 1 and 90 days (7776000000 ms) per INV-01."
  }
}

variable "bq_deletion_protection" {
  description = "Protect BigQuery hot replay dataset and partitioned tables against accidental deletion."
  type        = bool
  default     = true
}

resource "google_project_service" "bigquery_api" {
  project            = var.bq_project_id
  service            = "bigquery.googleapis.com"
  disable_on_destroy = false
}

resource "google_bigquery_dataset" "hot_replay" {
  project                         = var.bq_project_id
  dataset_id                      = "omnichannel_hot_replay_${var.bq_environment}"
  friendly_name                   = "Omnichannel 90-Day Hot Tick and Audit Replay"
  description                     = "US multi-region 90-day (7776000000 ms) analytical tick and WORM-mirrored audit replay dataset."
  location                        = "US"
  default_table_expiration_ms     = var.bq_hot_retention_days * 86400000
  default_partition_expiration_ms = var.bq_hot_retention_days * 86400000
  delete_contents_on_destroy      = !var.bq_deletion_protection

  labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.bq_environment
  }

  depends_on = [google_project_service.bigquery_api]
}

resource "google_bigquery_table" "order_events_hot" {
  project             = var.bq_project_id
  dataset_id          = google_bigquery_dataset.hot_replay.dataset_id
  table_id            = "order_events_hot"
  deletion_protection = var.bq_deletion_protection

  time_partitioning {
    type          = "DAY"
    field         = "event_ts"
    expiration_ms = var.bq_hot_retention_days * 86400000
  }

  clustering = ["symbol", "account_seq_id"]

  schema = jsonencode([
    {
      name = "schema_version"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "account_seq_id"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "order_id"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "idempotency_key"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "account_id"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "symbol"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "side"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "quantity"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "limit_price_micros"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "channel"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "event_ts"
      type = "TIMESTAMP"
      mode = "REQUIRED"
    }
  ])

  labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.bq_environment
  }
}

resource "google_bigquery_table" "execution_fills_hot" {
  project             = var.bq_project_id
  dataset_id          = google_bigquery_dataset.hot_replay.dataset_id
  table_id            = "execution_fills_hot"
  deletion_protection = var.bq_deletion_protection

  time_partitioning {
    type          = "DAY"
    field         = "event_ts"
    expiration_ms = var.bq_hot_retention_days * 86400000
  }

  clustering = ["symbol", "account_seq_id"]

  schema = jsonencode([
    {
      name = "schema_version"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "account_seq_id"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "order_id"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "symbol"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "filled_qty"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "fill_price_micros"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "hsm_signature"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "event_ts"
      type = "TIMESTAMP"
      mode = "REQUIRED"
    }
  ])

  labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.bq_environment
  }
}

resource "google_bigquery_table" "risk_breaker_audit_hot" {
  project             = var.bq_project_id
  dataset_id          = google_bigquery_dataset.hot_replay.dataset_id
  table_id            = "risk_breaker_audit_hot"
  deletion_protection = var.bq_deletion_protection

  time_partitioning {
    type          = "DAY"
    field         = "event_ts"
    expiration_ms = var.bq_hot_retention_days * 86400000
  }

  clustering = ["event_type", "account_seq_id"]

  schema = jsonencode([
    {
      name = "schema_version"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "account_seq_id"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "event_type"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "actor_id"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "worm_mode"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "retention_months"
      type = "INT64"
      mode = "REQUIRED"
    },
    {
      name = "hsm_signature"
      type = "STRING"
      mode = "REQUIRED"
    },
    {
      name = "event_ts"
      type = "TIMESTAMP"
      mode = "REQUIRED"
    }
  ])

  labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.bq_environment
  }
}

resource "google_service_account" "bq_replay_writer" {
  project      = var.bq_project_id
  account_id   = "bq-replay-writer"
  display_name = "BigQuery Hot Replay Writer"
}

resource "google_service_account" "bq_replay_auditor" {
  project      = var.bq_project_id
  account_id   = "bq-replay-auditor"
  display_name = "BigQuery Hot Replay Read-Only Auditor"
}

resource "google_bigquery_dataset_iam_member" "bq_replay_writer_role" {
  project    = var.bq_project_id
  dataset_id = google_bigquery_dataset.hot_replay.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.bq_replay_writer.email}"
}

resource "google_bigquery_dataset_iam_member" "bq_replay_auditor_role" {
  project    = var.bq_project_id
  dataset_id = google_bigquery_dataset.hot_replay.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.bq_replay_auditor.email}"
}
