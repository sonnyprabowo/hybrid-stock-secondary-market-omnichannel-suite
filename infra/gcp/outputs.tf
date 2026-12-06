output "ncc_vpc_network_self_link" {
  description = "Self-link of the primary GCP VPC network (10.16.0.0/16)."
  value       = google_compute_network.ncc_vpc.self_link
}

output "ncc_atlas_psc_subnetwork_self_link" {
  description = "Self-link of the dedicated GCP subnetwork (10.16.200.0/24) for MongoDB Atlas PSC."
  value       = google_compute_subnetwork.atlas_psc.self_link
}

output "ncc_hub_id" {
  description = "ID of the Network Connectivity Center hub bridging GCP, AWS, and On-Premises."
  value       = google_network_connectivity_hub.hybrid_hub.id
}

output "gke_cluster_id" {
  description = "ID of the 4-pool private GKE cluster."
  value       = google_container_cluster.omnichannel.id
}

output "spanner_instance_id" {
  description = "ID of the multi-region Cloud Spanner order ledger instance (nam6)."
  value       = google_spanner_instance.order_ledger.id
}

output "spanner_database_id" {
  description = "ID of the Cloud Spanner trading_ledger database."
  value       = google_spanner_database.trading_ledger.id
}

output "bigquery_hot_replay_dataset_id" {
  description = "Dataset ID of the BigQuery US multi-region 90-day hot replay dataset."
  value       = google_bigquery_dataset.hot_replay.dataset_id
}

output "cicd_wif_provider_name" {
  description = "Resource name of the keyless CI/CD OIDC Workload Identity Pool provider."
  value       = google_iam_workload_identity_pool_provider.ci_oidc.name
}

output "fallback_notification_channel_id" {
  description = "ID of the Cloud Monitoring fallback email notification channel."
  value       = google_monitoring_notification_channel.fallback_email.id
}
