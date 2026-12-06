# --- bigquery_replay.tf ---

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
    error_message = "BigQuery hot replay retention must be between 1 and 90 days (7776000000 ms)."
  }
}

variable "bq_deletion_protection" {
  description = "Protect BigQuery hot replay dataset and partitioned tables against accidental deletion."
  type        = bool
  default     = true
}

# --- firebase_appcheck.tf ---

variable "appcheck_project_id" {
  description = "GCP project ID hosting Firebase App Check and 4-role WIF IAM bindings."
  type        = string
}

variable "appcheck_environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "appcheck_android_app_id" {
  description = "Firebase Android App ID protected by Play Integrity attestation."
  type        = string
  default     = "1:123456789012:android:example00000000000000"
}

variable "appcheck_ios_app_id" {
  description = "Firebase iOS App ID protected by App Attest."
  type        = string
  default     = "1:123456789012:ios:example00000000000000"
}

variable "appcheck_token_ttl" {
  description = "Firebase App Check attestation token TTL."
  type        = string
  default     = "3600s"
}

variable "appcheck_oidc_issuer_uri" {
  description = "Parameterized OIDC issuer URI for keyless CI/CD Workload Identity Federation."
  type        = string
  default     = "https://oidc.example.com/ci"
}

variable "appcheck_oidc_audience" {
  description = "Allowed OIDC audience for Workload Identity Federation token exchange."
  type        = string
  default     = "https://iam.example.com/projects/example/locations/global/workloadIdentityPools/omnichannel-ci-wif-pool/providers/ci-oidc-provider"
}

# --- gke_4pools.tf ---

variable "gke_project_id" {
  description = "GCP project ID hosting the 4-pool private GKE cluster."
  type        = string
}

variable "gke_region" {
  description = "Primary US GCP region for the regional private GKE cluster."
  type        = string
  default     = "us-central1"
}

variable "gke_environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "gke_cluster_name" {
  description = "Name of the 4-pool regional private GKE cluster."
  type        = string
  default     = "prod-omnichannel-trading-gke"
}

variable "gke_deletion_protection" {
  description = "Protect GKE cluster against accidental deletion (true in prod)."
  type        = bool
  default     = true
}

variable "gke_vpc_network" {
  description = "VPC network self-link or name (10.16.0.0/16) hosting GKE."
  type        = string
  default     = "omnichannel-gcp-vpc"
}

variable "gke_subnetwork" {
  description = "Subnetwork self-link or name hosting GKE nodes (10.16.0.0/20)."
  type        = string
  default     = "omnichannel-gke-nodes"
}

variable "gke_pods_secondary_range_name" {
  description = "Secondary IP range name for GKE pods (10.16.64.0/18)."
  type        = string
  default     = "gke-pods"
}

variable "gke_services_secondary_range_name" {
  description = "Secondary IP range name for GKE services (10.16.128.0/20)."
  type        = string
  default     = "gke-services"
}

variable "gke_master_ipv4_cidr_block" {
  description = "Private GKE control plane /28 CIDR block."
  type        = string
  default     = "172.16.0.0/28"
}

variable "gke_enable_private_endpoint" {
  description = "Restrict GKE control plane endpoint to private VPC access only."
  type        = bool
  default     = false
}

variable "gke_master_authorized_cidr" {
  description = "Authorized VPC CIDR allowed to reach GKE control plane."
  type        = string
  default     = "10.16.0.0/16"
}

# --- monitoring.tf ---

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

# --- ncc_network.tf ---

variable "ncc_project_id" {
  description = "GCP project ID hosting the NCC hub, VPC, and HA VPN gateways."
  type        = string
}

variable "ncc_region" {
  description = "Primary GCP region for VPC subnets, Cloud Router, and HA VPN."
  type        = string
  default     = "us-central1"
}

variable "ncc_environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "ncc_gke_nodes_cidr" {
  description = "Primary GCP VPC subnet CIDR for GKE nodes within 10.16.0.0/16."
  type        = string
  default     = "10.16.0.0/20"
}

variable "ncc_gke_pods_cidr" {
  description = "Secondary GCP GKE Pods CIDR within 10.16.0.0/16."
  type        = string
  default     = "10.16.64.0/18"
}

variable "ncc_gke_services_cidr" {
  description = "Secondary GCP GKE Services CIDR within 10.16.0.0/16."
  type        = string
  default     = "10.16.128.0/20"
}

variable "ncc_atlas_psc_cidr" {
  description = "Dedicated GCP Private Service Connect subnet CIDR for MongoDB Atlas."
  type        = string
  default     = "10.16.200.0/24"
}

variable "ncc_bgp_asn" {
  description = "GCP NCC Cloud Router BGP ASN (65010)."
  type        = number
  default     = 65010
}

variable "ncc_aws_peer_asn" {
  description = "AWS Transit Gateway BGP ASN (65020)."
  type        = number
  default     = 65020
}

variable "ncc_onprem_peer_asn" {
  description = "On-premises FRR Risk Core BGP ASN (65000)."
  type        = number
  default     = 65000
}

variable "ncc_aws_peer_ip_a" {
  description = "RFC 5737 documentation IP for AWS VPN Tunnel 1."
  type        = string
  default     = "198.51.100.1"
}

variable "ncc_aws_peer_ip_b" {
  description = "RFC 5737 documentation IP for AWS VPN Tunnel 2."
  type        = string
  default     = "198.51.100.2"
}

variable "ncc_onprem_peer_ip_a" {
  description = "RFC 5737 documentation IP for On-Premises FRR Tunnel 1."
  type        = string
  default     = "203.0.113.1"
}

variable "ncc_onprem_peer_ip_b" {
  description = "RFC 5737 documentation IP for On-Premises FRR Tunnel 2."
  type        = string
  default     = "203.0.113.2"
}

variable "ncc_vpn_shared_secret" {
  description = "IPsec IKEv2 pre-shared key injected at deploy time via secret manager."
  type        = string
  sensitive   = true
}

# --- spanner_ledger.tf ---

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
