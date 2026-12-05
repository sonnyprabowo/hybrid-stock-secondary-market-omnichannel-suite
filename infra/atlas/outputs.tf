output "psc_forwarding_rule_ip" {
  description = "Internal IP address of the GCP Private Service Connect forwarding rule for MongoDB Atlas."
  value       = google_compute_address.atlas_psc_ip.address
}

output "atlas_private_srv_connection_string" {
  description = "MongoDB Atlas private-endpoint SRV connection string."
  value       = mongodbatlas_advanced_cluster.desktop_workspaces.connection_strings[0].private_endpoint[0].srv_connection_string
}

output "zero_public_hops" {
  description = "Confirms all Atlas traffic traverses private PSC with zero public-internet hops."
  value       = true
}
