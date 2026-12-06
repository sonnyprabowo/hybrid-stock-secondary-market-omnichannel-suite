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

resource "google_project_service" "container_api" {
  project            = var.gke_project_id
  service            = "container.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "iamcredentials_api" {
  project            = var.gke_project_id
  service            = "iamcredentials.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "sts_api" {
  project            = var.gke_project_id
  service            = "sts.googleapis.com"
  disable_on_destroy = false
}

resource "google_service_account" "gke_pool_ws_web" {
  project      = var.gke_project_id
  account_id   = "gke-pool-ws-web"
  display_name = "GKE Pool 1 (ws-web) Node Service Account"
}

resource "google_service_account" "gke_pool_grpc_desktop" {
  project      = var.gke_project_id
  account_id   = "gke-pool-grpc-desktop"
  display_name = "GKE Pool 2 (grpc-desktop) Node Service Account"
}

resource "google_service_account" "gke_pool_mobile_delta" {
  project      = var.gke_project_id
  account_id   = "gke-pool-mobile-delta"
  display_name = "GKE Pool 3 (mobile-delta) Node Service Account"
}

resource "google_service_account" "gke_pool_system_auth" {
  project      = var.gke_project_id
  account_id   = "gke-pool-system-auth"
  display_name = "GKE Pool 4 (system-auth) Node Service Account"
}

resource "google_project_iam_member" "gke_pool_ws_web_node" {
  project = var.gke_project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.gke_pool_ws_web.email}"
}

resource "google_project_iam_member" "gke_pool_grpc_desktop_node" {
  project = var.gke_project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.gke_pool_grpc_desktop.email}"
}

resource "google_project_iam_member" "gke_pool_mobile_delta_node" {
  project = var.gke_project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.gke_pool_mobile_delta.email}"
}

resource "google_project_iam_member" "gke_pool_system_auth_node" {
  project = var.gke_project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.gke_pool_system_auth.email}"
}

resource "google_container_cluster" "omnichannel" {
  project                  = var.gke_project_id
  name                     = var.gke_cluster_name
  location                 = var.gke_region
  network                  = var.gke_vpc_network
  subnetwork               = var.gke_subnetwork
  remove_default_node_pool = true
  initial_node_count       = 1
  deletion_protection      = var.gke_deletion_protection

  workload_identity_config {
    workload_pool = "${var.gke_project_id}.svc.id.goog"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = var.gke_enable_private_endpoint
    master_ipv4_cidr_block  = var.gke_master_ipv4_cidr_block
  }

  master_authorized_networks_config {
    cidr_blocks {
      cidr_block   = var.gke_master_authorized_cidr
      display_name = "gcp-vpc-internal"
    }
  }

  # Secondary ranges: 10.16.64.0/18 for Pods, 10.16.128.0/20 for Services
  ip_allocation_policy {
    cluster_secondary_range_name  = var.gke_pods_secondary_range_name
    services_secondary_range_name = var.gke_services_secondary_range_name
  }

  network_policy {
    enabled  = true
    provider = "CALICO"
  }

  addons_config {
    network_policy_config {
      disabled = false
    }
  }

  release_channel {
    channel = "REGULAR"
  }

  resource_labels = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "gke-platform"
    env       = var.gke_environment
  }

  depends_on = [
    google_project_service.container_api,
    google_project_service.iamcredentials_api,
    google_project_service.sts_api,
  ]
}

resource "google_container_node_pool" "ws_web" {
  project  = var.gke_project_id
  name     = "ws-web"
  location = var.gke_region
  cluster  = google_container_cluster.omnichannel.name

  autoscaling {
    min_node_count = 1
    max_node_count = 4
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = "e2-standard-4"
    service_account = google_service_account.gke_pool_ws_web.email

    labels = {
      app             = "hybrid-stock-omnichannel-suite"
      component       = "gke-platform"
      "workload-pool" = "ws-web"
    }

    taint {
      key    = "workload-pool"
      value  = "ws-web"
      effect = "NO_SCHEDULE"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    metadata = {
      disable-legacy-endpoints = "true"
    }
  }
}

resource "google_container_node_pool" "grpc_desktop" {
  project  = var.gke_project_id
  name     = "grpc-desktop"
  location = var.gke_region
  cluster  = google_container_cluster.omnichannel.name

  autoscaling {
    min_node_count = 1
    max_node_count = 4
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = "c3-standard-8"
    service_account = google_service_account.gke_pool_grpc_desktop.email

    labels = {
      app             = "hybrid-stock-omnichannel-suite"
      component       = "gke-platform"
      "workload-pool" = "grpc-desktop"
    }

    taint {
      key    = "workload-pool"
      value  = "grpc-desktop"
      effect = "NO_SCHEDULE"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    metadata = {
      disable-legacy-endpoints = "true"
    }
  }
}

resource "google_container_node_pool" "mobile_delta" {
  project  = var.gke_project_id
  name     = "mobile-delta"
  location = var.gke_region
  cluster  = google_container_cluster.omnichannel.name

  autoscaling {
    min_node_count = 1
    max_node_count = 4
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = "e2-standard-4"
    service_account = google_service_account.gke_pool_mobile_delta.email

    labels = {
      app             = "hybrid-stock-omnichannel-suite"
      component       = "gke-platform"
      "workload-pool" = "mobile-delta"
    }

    taint {
      key    = "workload-pool"
      value  = "mobile-delta"
      effect = "NO_SCHEDULE"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    metadata = {
      disable-legacy-endpoints = "true"
    }
  }
}

resource "google_container_node_pool" "system_auth" {
  project  = var.gke_project_id
  name     = "system-auth"
  location = var.gke_region
  cluster  = google_container_cluster.omnichannel.name

  autoscaling {
    min_node_count = 1
    max_node_count = 3
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = "e2-standard-4"
    service_account = google_service_account.gke_pool_system_auth.email

    labels = {
      app             = "hybrid-stock-omnichannel-suite"
      component       = "gke-platform"
      "workload-pool" = "system-auth"
    }

    taint {
      key    = "workload-pool"
      value  = "system-auth"
      effect = "NO_SCHEDULE"
    }

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    metadata = {
      disable-legacy-endpoints = "true"
    }
  }
}
