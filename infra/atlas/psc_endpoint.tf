resource "google_project_service" "compute_api" {
  project            = var.gcp_project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}

resource "mongodbatlas_privatelink_endpoint" "gcp_psc" {
  project_id    = mongodbatlas_project.workspaces.id
  provider_name = "GCP"
  region        = var.gcp_region
}

resource "google_compute_address" "atlas_psc_ip" {
  project      = var.gcp_project_id
  name         = "${var.environment}-atlas-psc-ip"
  region       = var.gcp_region
  subnetwork   = var.gcp_psc_subnetwork_self_link
  address_type = "INTERNAL"
  purpose      = "GCE_ENDPOINT"

  depends_on = [google_project_service.compute_api]
}

resource "google_compute_forwarding_rule" "atlas_psc_rule" {
  project               = var.gcp_project_id
  name                  = "${var.environment}-atlas-psc-rule"
  region                = var.gcp_region
  network               = var.gcp_vpc_network_self_link
  ip_address            = google_compute_address.atlas_psc_ip.self_link
  target                = mongodbatlas_privatelink_endpoint.gcp_psc.service_attachment_names[0]
  load_balancing_scheme = ""

  labels = {
    app         = "hybrid-stock-omnichannel-suite"
    plane       = "atlas-psc"
    environment = var.environment
  }
}

resource "mongodbatlas_privatelink_endpoint_service" "gcp_psc_service" {
  project_id          = mongodbatlas_project.workspaces.id
  private_link_id     = mongodbatlas_privatelink_endpoint.gcp_psc.private_link_id
  provider_name       = "GCP"
  endpoint_service_id = google_compute_forwarding_rule.atlas_psc_rule.name
  gcp_project_id      = var.gcp_project_id

  endpoints {
    ip_address    = google_compute_address.atlas_psc_ip.address
    endpoint_name = google_compute_forwarding_rule.atlas_psc_rule.name
  }
}

resource "google_compute_firewall" "allow_gke_to_atlas_psc" {
  project     = var.gcp_project_id
  name        = "${var.environment}-allow-gke-to-atlas-psc"
  network     = var.gcp_vpc_network_self_link
  direction   = "EGRESS"
  priority    = 1000
  description = "Allow TCP 27017 egress only from GKE pod CIDR 10.16.64.0/18 to Atlas PSC subnet 10.16.200.0/24."

  allow {
    protocol = "tcp"
    ports    = ["27017"]
  }

  source_ranges      = ["10.16.64.0/18"]
  destination_ranges = [var.psc_cidr]

  depends_on = [google_project_service.compute_api]
}
