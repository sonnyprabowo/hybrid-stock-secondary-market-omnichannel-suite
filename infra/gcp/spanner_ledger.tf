variable "spanner_project_id" {
  description = "GCP project ID hosting the Cloud Spanner multi-region order ledger."
  type        = string
}

variable "spanner_environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "dev"
}

variable "spanner_instance_name" {
  description = "Cloud Spanner instance identifier."
  type        = string
  default     = "omnichannel-order-ledger"
}

variable "spanner_database_name" {
  description = "Cloud Spanner database identifier."
  type        = string
  default     = "trading_ledger"
}

variable "spanner_processing_units" {
  description = "Spanner compute capacity in processing units (100 for dev drill <= $50/mo, 4000 for 4-node prod)."
  type        = number
  default     = 100
}

variable "spanner_deletion_protection" {
  description = "Protect Spanner instance and database against accidental destruction (false for dev drill; set true in prod)."
  type        = bool
  default     = false
}

resource "google_project_service" "spanner_api" {
  project            = var.spanner_project_id
  service            = "spanner.googleapis.com"
  disable_on_destroy = false
}

resource "google_spanner_instance" "order_ledger" {
  project          = var.spanner_project_id
  name             = var.spanner_instance_name
  config           = "nam6"
  display_name     = "Omnichannel Order Ledger"
  processing_units = var.spanner_processing_units
  force_destroy    = !var.spanner_deletion_protection

  labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "order-ledger"
    env       = var.spanner_environment
  }

  depends_on = [google_project_service.spanner_api]
}

resource "google_spanner_database" "trading_ledger" {
  project                  = var.spanner_project_id
  instance                 = google_spanner_instance.order_ledger.name
  name                     = var.spanner_database_name
  version_retention_period = "7d"
  deletion_protection      = var.spanner_deletion_protection
  enable_drop_protection   = var.spanner_deletion_protection

  ddl = [
    for stmt in split(";", file("${path.module}/migrations/001_init_order_ledger.sql")) :
    trimspace(stmt)
    if trimspace(stmt) != ""
  ]
}

resource "google_service_account" "ledger_writer" {
  project      = var.spanner_project_id
  account_id   = "spanner-ledger-writer"
  display_name = "Cloud Spanner Order Ledger Writer"
}

resource "google_service_account" "ledger_auditor" {
  project      = var.spanner_project_id
  account_id   = "spanner-ledger-auditor"
  display_name = "Cloud Spanner Order Ledger Read-Only Auditor"
}

resource "google_spanner_database_iam_member" "ledger_writer_role" {
  project  = var.spanner_project_id
  instance = google_spanner_instance.order_ledger.name
  database = google_spanner_database.trading_ledger.name
  role     = "roles/spanner.databaseUser"
  member   = "serviceAccount:${google_service_account.ledger_writer.email}"
}

resource "google_spanner_database_iam_member" "auditor_reader_role" {
  project  = var.spanner_project_id
  instance = google_spanner_instance.order_ledger.name
  database = google_spanner_database.trading_ledger.name
  role     = "roles/spanner.databaseReader"
  member   = "serviceAccount:${google_service_account.ledger_auditor.email}"
}
