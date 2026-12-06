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

locals {
  ncc_labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "edge-network"
    env       = var.ncc_environment
  }
}

resource "google_project_service" "ncc_compute_api" {
  project            = var.ncc_project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "ncc_api" {
  project            = var.ncc_project_id
  service            = "networkconnectivity.googleapis.com"
  disable_on_destroy = false
}

# GCP Primary VPC: 10.16.0.0/16
resource "google_compute_network" "ncc_vpc" {
  project                 = var.ncc_project_id
  name                    = "omnichannel-gcp-vpc"
  auto_create_subnetworks = false
  routing_mode            = "GLOBAL"

  depends_on = [google_project_service.ncc_compute_api]
}

resource "google_compute_subnetwork" "gke_primary" {
  project                  = var.ncc_project_id
  name                     = "omnichannel-gke-nodes"
  ip_cidr_range            = var.ncc_gke_nodes_cidr
  region                   = var.ncc_region
  network                  = google_compute_network.ncc_vpc.id
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "gke-pods"
    ip_cidr_range = var.ncc_gke_pods_cidr
  }

  secondary_ip_range {
    range_name    = "gke-services"
    ip_cidr_range = var.ncc_gke_services_cidr
  }
}

resource "google_compute_subnetwork" "atlas_psc" {
  project                  = var.ncc_project_id
  name                     = "omnichannel-atlas-psc"
  ip_cidr_range            = var.ncc_atlas_psc_cidr
  region                   = var.ncc_region
  network                  = google_compute_network.ncc_vpc.id
  private_ip_google_access = true
}

# Network Connectivity Center Hub & Spokes
resource "google_network_connectivity_hub" "hybrid_hub" {
  project     = var.ncc_project_id
  name        = "omnichannel-ncc-hub"
  description = "Transitive NCC hub bridging GCP, AWS TGW (65020), and On-Premises (65000)"
  labels      = local.ncc_labels

  depends_on = [google_project_service.ncc_api]
}

resource "google_compute_router" "ncc_router" {
  project = var.ncc_project_id
  name    = "omnichannel-ncc-router"
  region  = var.ncc_region
  network = google_compute_network.ncc_vpc.id

  bgp {
    asn               = var.ncc_bgp_asn
    advertise_mode    = "CUSTOM"
    advertised_groups = ["ALL_SUBNETS"]

    advertised_ip_ranges {
      range       = "10.16.0.0/16"
      description = "GCP Primary Supernet"
    }
  }
}

resource "google_compute_ha_vpn_gateway" "hybrid_ha_gw" {
  project = var.ncc_project_id
  name    = "omnichannel-ha-vpn-gw"
  region  = var.ncc_region
  network = google_compute_network.ncc_vpc.id
}

resource "google_compute_external_vpn_gateway" "aws_tgw_peer" {
  project         = var.ncc_project_id
  name            = "omnichannel-ext-gw-aws"
  redundancy_type = "TWO_IPS_REDUNDANCY"
  labels          = local.ncc_labels

  interface {
    id         = 0
    ip_address = var.ncc_aws_peer_ip_a
  }

  interface {
    id         = 1
    ip_address = var.ncc_aws_peer_ip_b
  }
}

resource "google_compute_external_vpn_gateway" "onprem_frr_peer" {
  project         = var.ncc_project_id
  name            = "omnichannel-ext-gw-onprem"
  redundancy_type = "TWO_IPS_REDUNDANCY"
  labels          = local.ncc_labels

  interface {
    id         = 0
    ip_address = var.ncc_onprem_peer_ip_a
  }

  interface {
    id         = 1
    ip_address = var.ncc_onprem_peer_ip_b
  }
}

# AWS <-> GCP HA VPN Tunnels (169.254.21.0/30, 169.254.22.0/30)
resource "google_compute_vpn_tunnel" "aws_t1" {
  project                         = var.ncc_project_id
  name                            = "omnichannel-vpn-aws-t1"
  region                          = var.ncc_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.hybrid_ha_gw.id
  peer_external_gateway           = google_compute_external_vpn_gateway.aws_tgw_peer.id
  peer_external_gateway_interface = 0
  shared_secret                   = var.ncc_vpn_shared_secret
  router                          = google_compute_router.ncc_router.id
  ike_version                     = 2
  vpn_gateway_interface           = 0
  labels                          = local.ncc_labels
}

resource "google_compute_vpn_tunnel" "aws_t2" {
  project                         = var.ncc_project_id
  name                            = "omnichannel-vpn-aws-t2"
  region                          = var.ncc_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.hybrid_ha_gw.id
  peer_external_gateway           = google_compute_external_vpn_gateway.aws_tgw_peer.id
  peer_external_gateway_interface = 1
  shared_secret                   = var.ncc_vpn_shared_secret
  router                          = google_compute_router.ncc_router.id
  ike_version                     = 2
  vpn_gateway_interface           = 1
  labels                          = local.ncc_labels
}

resource "google_compute_router_interface" "aws_t1" {
  project    = var.ncc_project_id
  name       = "if-aws-t1"
  router     = google_compute_router.ncc_router.name
  region     = var.ncc_region
  ip_range   = "169.254.21.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.aws_t1.name
}

resource "google_compute_router_peer" "aws_t1" {
  project                   = var.ncc_project_id
  name                      = "bgp-aws-t1"
  router                    = google_compute_router.ncc_router.name
  region                    = var.ncc_region
  peer_ip_address           = "169.254.21.2"
  peer_asn                  = var.ncc_aws_peer_asn
  advertised_route_priority = 100
  interface                 = google_compute_router_interface.aws_t1.name

  bfd {
    session_initialization_mode = "ACTIVE"
    min_transmit_interval       = 300
    min_receive_interval        = 300
    multiplier                  = 3
  }
}

resource "google_compute_router_interface" "aws_t2" {
  project    = var.ncc_project_id
  name       = "if-aws-t2"
  router     = google_compute_router.ncc_router.name
  region     = var.ncc_region
  ip_range   = "169.254.22.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.aws_t2.name
}

resource "google_compute_router_peer" "aws_t2" {
  project                   = var.ncc_project_id
  name                      = "bgp-aws-t2"
  router                    = google_compute_router.ncc_router.name
  region                    = var.ncc_region
  peer_ip_address           = "169.254.22.2"
  peer_asn                  = var.ncc_aws_peer_asn
  advertised_route_priority = 100
  interface                 = google_compute_router_interface.aws_t2.name

  bfd {
    session_initialization_mode = "ACTIVE"
    min_transmit_interval       = 300
    min_receive_interval        = 300
    multiplier                  = 3
  }
}

# GCP <-> On-Premises (10.106.0.0/16, ASN 65000) HA VPN Tunnels (169.254.23.0/30, 169.254.24.0/30)
resource "google_compute_vpn_tunnel" "onprem_t1" {
  project                         = var.ncc_project_id
  name                            = "omnichannel-vpn-onprem-t1"
  region                          = var.ncc_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.hybrid_ha_gw.id
  peer_external_gateway           = google_compute_external_vpn_gateway.onprem_frr_peer.id
  peer_external_gateway_interface = 0
  shared_secret                   = var.ncc_vpn_shared_secret
  router                          = google_compute_router.ncc_router.id
  ike_version                     = 2
  vpn_gateway_interface           = 0
  labels                          = local.ncc_labels
}

resource "google_compute_vpn_tunnel" "onprem_t2" {
  project                         = var.ncc_project_id
  name                            = "omnichannel-vpn-onprem-t2"
  region                          = var.ncc_region
  vpn_gateway                     = google_compute_ha_vpn_gateway.hybrid_ha_gw.id
  peer_external_gateway           = google_compute_external_vpn_gateway.onprem_frr_peer.id
  peer_external_gateway_interface = 1
  shared_secret                   = var.ncc_vpn_shared_secret
  router                          = google_compute_router.ncc_router.id
  ike_version                     = 2
  vpn_gateway_interface           = 1
  labels                          = local.ncc_labels
}

resource "google_compute_router_interface" "onprem_t1" {
  project    = var.ncc_project_id
  name       = "if-onprem-t1"
  router     = google_compute_router.ncc_router.name
  region     = var.ncc_region
  ip_range   = "169.254.23.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.onprem_t1.name
}

resource "google_compute_router_peer" "onprem_t1" {
  project                   = var.ncc_project_id
  name                      = "bgp-onprem-t1"
  router                    = google_compute_router.ncc_router.name
  region                    = var.ncc_region
  peer_ip_address           = "169.254.23.2"
  peer_asn                  = var.ncc_onprem_peer_asn
  advertised_route_priority = 100
  interface                 = google_compute_router_interface.onprem_t1.name

  bfd {
    session_initialization_mode = "ACTIVE"
    min_transmit_interval       = 300
    min_receive_interval        = 300
    multiplier                  = 3
  }
}

resource "google_compute_router_interface" "onprem_t2" {
  project    = var.ncc_project_id
  name       = "if-onprem-t2"
  router     = google_compute_router.ncc_router.name
  region     = var.ncc_region
  ip_range   = "169.254.24.1/30"
  vpn_tunnel = google_compute_vpn_tunnel.onprem_t2.name
}

resource "google_compute_router_peer" "onprem_t2" {
  project                   = var.ncc_project_id
  name                      = "bgp-onprem-t2"
  router                    = google_compute_router.ncc_router.name
  region                    = var.ncc_region
  peer_ip_address           = "169.254.24.2"
  peer_asn                  = var.ncc_onprem_peer_asn
  advertised_route_priority = 100
  interface                 = google_compute_router_interface.onprem_t2.name

  bfd {
    session_initialization_mode = "ACTIVE"
    min_transmit_interval       = 300
    min_receive_interval        = 300
    multiplier                  = 3
  }
}

resource "google_network_connectivity_spoke" "hybrid_vpn_spoke" {
  project  = var.ncc_project_id
  name     = "omnichannel-vpn-spoke"
  location = var.ncc_region
  hub      = google_network_connectivity_hub.hybrid_hub.id
  labels   = local.ncc_labels

  linked_vpn_tunnels {
    uris = [
      google_compute_vpn_tunnel.aws_t1.self_link,
      google_compute_vpn_tunnel.aws_t2.self_link,
      google_compute_vpn_tunnel.onprem_t1.self_link,
      google_compute_vpn_tunnel.onprem_t2.self_link,
    ]
    site_to_site_data_transfer = true
  }
}
