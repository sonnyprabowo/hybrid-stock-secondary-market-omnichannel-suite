resource "google_project_service" "firebaseappcheck_api" {
  project            = var.appcheck_project_id
  service            = "firebaseappcheck.googleapis.com"
  disable_on_destroy = false
}

resource "google_firebase_app_check_service_config" "mobile_api" {
  project          = var.appcheck_project_id
  service_id       = "firebaseappcheck.googleapis.com"
  enforcement_mode = "ENFORCED"

  depends_on = [google_project_service.firebaseappcheck_api]
}

resource "google_firebase_app_check_play_integrity_config" "android_mobile" {
  project   = var.appcheck_project_id
  app_id    = var.appcheck_android_app_id
  token_ttl = var.appcheck_token_ttl

  depends_on = [google_project_service.firebaseappcheck_api]
}

resource "google_firebase_app_check_app_attest_config" "ios_mobile" {
  project   = var.appcheck_project_id
  app_id    = var.appcheck_ios_app_id
  token_ttl = var.appcheck_token_ttl

  depends_on = [google_project_service.firebaseappcheck_api]
}

resource "google_service_account" "role_trader" {
  project      = var.appcheck_project_id
  account_id   = "role-trader"
  display_name = "Omnichannel Trader Least-Privilege Service Account"
}

resource "google_service_account" "role_auditor" {
  project      = var.appcheck_project_id
  account_id   = "role-read-only-auditor"
  display_name = "Omnichannel Read-Only Auditor Service Account"
}

resource "google_service_account" "role_operator" {
  project      = var.appcheck_project_id
  account_id   = "role-risk-platform-operator"
  display_name = "Omnichannel Risk Platform Operator Service Account"
}

resource "google_service_account" "role_cicd" {
  project      = var.appcheck_project_id
  account_id   = "role-cicd-workload-identity"
  display_name = "Omnichannel CI/CD Keyless Workload Identity Service Account"
}

resource "google_project_iam_custom_role" "trader_least_priv" {
  project     = var.appcheck_project_id
  role_id     = "omnichannelTraderRole"
  title       = "Omnichannel Trader Role"
  description = "Least-privilege runtime permissions for attested Trader sessions."
  permissions = [
    "firebaseappcheck.appCheckTokens.verify",
    "pubsub.subscriptions.consume",
  ]
}

resource "google_project_iam_custom_role" "auditor_least_priv" {
  project     = var.appcheck_project_id
  role_id     = "omnichannelReadOnlyAuditorRole"
  title       = "Omnichannel Read-Only Auditor Role"
  description = "Read-only bounded audit permissions with zero write or trade rights."
  permissions = [
    "bigquery.jobs.create",
    "bigquery.tables.getData",
    "spanner.databases.beginReadOnlyTransaction",
    "logging.logEntries.list",
  ]
}

resource "google_project_iam_custom_role" "operator_least_priv" {
  project     = var.appcheck_project_id
  role_id     = "omnichannelRiskOperatorRole"
  title       = "Omnichannel Risk Platform Operator Role"
  description = "MFA-gated risk breaker and observability operator permissions with zero order rights."
  permissions = [
    "monitoring.alertPolicies.get",
    "monitoring.timeSeries.list",
    "container.clusters.get",
  ]
}

resource "google_project_iam_custom_role" "cicd_least_priv" {
  project     = var.appcheck_project_id
  role_id     = "omnichannelCicdWorkloadIdentityRole"
  title       = "Omnichannel CI/CD Workload Identity Role"
  description = "Keyless OIDC deployment permissions with zero runtime order or ledger read rights."
  permissions = [
    "container.deployments.update",
    "iam.serviceAccounts.get",
    "compute.networks.get",
  ]
}

resource "google_project_iam_member" "bind_trader" {
  project = var.appcheck_project_id
  role    = google_project_iam_custom_role.trader_least_priv.name
  member  = "serviceAccount:${google_service_account.role_trader.email}"
}

resource "google_project_iam_member" "bind_auditor" {
  project = var.appcheck_project_id
  role    = google_project_iam_custom_role.auditor_least_priv.name
  member  = "serviceAccount:${google_service_account.role_auditor.email}"
}

resource "google_project_iam_member" "bind_operator" {
  project = var.appcheck_project_id
  role    = google_project_iam_custom_role.operator_least_priv.name
  member  = "serviceAccount:${google_service_account.role_operator.email}"
}

resource "google_project_iam_member" "bind_cicd" {
  project = var.appcheck_project_id
  role    = google_project_iam_custom_role.cicd_least_priv.name
  member  = "serviceAccount:${google_service_account.role_cicd.email}"
}

resource "google_iam_workload_identity_pool" "ci_pool" {
  project                   = var.appcheck_project_id
  workload_identity_pool_id = "omnichannel-ci-wif-pool"
  display_name              = "Omnichannel Keyless CI/CD WIF Pool"
  description               = "Workload Identity Pool for keyless OIDC CI/CD (${var.appcheck_environment})."
}

resource "google_iam_workload_identity_pool_provider" "ci_oidc" {
  project                            = var.appcheck_project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.ci_pool.workload_identity_pool_id
  workload_identity_pool_provider_id = "ci-oidc-provider"
  display_name                       = "Keyless OIDC Provider"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }

  attribute_condition = "assertion.sub != ''"

  oidc {
    issuer_uri        = var.appcheck_oidc_issuer_uri
    allowed_audiences = [var.appcheck_oidc_audience]
  }
}

resource "google_service_account_iam_member" "cicd_wif_binding" {
  service_account_id = google_service_account.role_cicd.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.ci_pool.name}/*"
}
