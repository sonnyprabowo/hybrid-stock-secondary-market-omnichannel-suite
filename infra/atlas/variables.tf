variable "atlas_org_id" {
  type        = string
  description = "MongoDB Atlas organization ID."
}

variable "atlas_project_name" {
  type        = string
  description = "MongoDB Atlas project name."
}

variable "gcp_project_id" {
  type        = string
  description = "GCP project ID hosting the PSC endpoint and VPC."
}

variable "gcp_vpc_network_self_link" {
  type        = string
  description = "Self-link of the GCP VPC network for Atlas Private Service Connect."
}

variable "gcp_psc_subnetwork_self_link" {
  type        = string
  description = "Self-link of the 10.16.200.0/24 GCP subnetwork for Atlas PSC."
}

variable "gcp_region" {
  type        = string
  description = "GCP region for Atlas cluster and PSC endpoint."
  default     = "us-central1"
}

variable "psc_cidr" {
  type        = string
  description = "Dedicated RFC 1918 CIDR block reserved for Atlas Private Service Connect."
  default     = "10.16.200.0/24"

  validation {
    condition     = var.psc_cidr == "10.16.200.0/24"
    error_message = "psc_cidr must be 10.16.200.0/24 to match the GCP PSC subnet allocation."
  }
}

variable "atlas_deletion_protection" {
  type        = bool
  description = "Enable termination protection on the Atlas cluster."
  default     = true
}

variable "atlas_instance_size" {
  type        = string
  description = "MongoDB Atlas dedicated cluster tier."
  default     = "M30"
}

variable "environment" {
  type        = string
  description = "Deployment environment label."
  default     = "prod"
}
