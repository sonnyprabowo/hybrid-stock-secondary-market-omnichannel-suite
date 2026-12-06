# --- global_accelerator.tf ---

variable "aws_primary_region" {
  description = "Primary AWS region for Global Accelerator Anycast edge (us-east-1)."
  type        = string
  default     = "us-east-1"
}

variable "aws_failover_region" {
  description = "Failover AWS region for Global Accelerator Anycast edge (us-west-2)."
  type        = string
  default     = "us-west-2"
}

variable "aws_ga_environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "aws_ga_domain_name" {
  description = "RFC 2606 root domain for Route 53 Anycast and web/gRPC endpoints."
  type        = string
  default     = "example.com"
}

variable "aws_ga_primary_vpc_cidr" {
  description = "RFC 1918 CIDR for AWS Primary VPC (us-east-1)."
  type        = string
  default     = "10.26.0.0/16"
}

variable "aws_ga_failover_vpc_cidr" {
  description = "RFC 1918 CIDR for AWS Failover VPC (us-west-2)."
  type        = string
  default     = "10.27.0.0/16"
}

variable "aws_ga_envoy_image" {
  description = "Pinned immutable digest for the ECS Fargate Envoy Anycast proxy."
  type        = string
  default     = "public.ecr.aws/envoyproxy/envoy@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
}

# --- signed_updates_cdn.tf ---

variable "updater_environment" {
  description = "Deployment environment identifier for Desktop auto-updater resources."
  type        = string
  default     = "prod"
}

variable "updater_domain_name" {
  description = "Custom CNAME alias for the signed Desktop auto-updater CloudFront distribution."
  type        = string
  default     = "updates.example.com"
}

variable "updater_acm_certificate_arn" {
  description = "ACM certificate ARN in us-east-1 covering updater_domain_name."
  type        = string
  default     = "arn:aws:acm:us-east-1:123456789012:certificate/11111111-1111-1111-1111-111111111111"
}

variable "updater_waf_web_acl_arn" {
  description = "Optional AWS WAFv2 Web ACL ARN attached to the CloudFront distribution."
  type        = string
  default     = null
}

variable "updater_failover_region" {
  description = "Secondary AWS region for S3 Cross-Region Replication (CRR) of signed releases."
  type        = string
  default     = "us-west-2"
}

variable "updater_noncurrent_expire_days" {
  description = "Days before non-current installer blobs under installers/ expire."
  type        = number
  default     = 180

  validation {
    condition     = var.updater_noncurrent_expire_days >= 1
    error_message = "updater_noncurrent_expire_days must be at least 1 day."
  }
}

variable "updater_bucket_prefix" {
  description = "Prefix for primary and replica S3 buckets holding signed Desktop releases."
  type        = string
  default     = "hybrid-stock-desktop-updates"
}

# --- tgw_vpn.tf ---

variable "aws_tgw_environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "aws_tgw_asn" {
  description = "AWS Transit Gateway BGP Autonomous System Number (ASN 65020)."
  type        = number
  default     = 65020
}

variable "aws_tgw_gcp_asn" {
  description = "GCP Network Connectivity Center Cloud Router BGP ASN (ASN 65010)."
  type        = number
  default     = 65010
}

variable "aws_tgw_gcp_peer_ip" {
  description = "RFC 5737 documentation IP representing the GCP HA VPN gateway peer."
  type        = string
  default     = "198.51.100.10"
}

# --- worm_vault.tf ---

variable "worm_environment" {
  description = "Deployment environment label (dev, staging, prod) for WORM audit vault and session stores."
  type        = string
  default     = "prod"
}

variable "worm_failover_region" {
  description = "Secondary AWS region for CRR WORM replica and DynamoDB Global Table replica."
  type        = string
  default     = "us-west-2"
}

variable "worm_retention_years" {
  description = "Immutable S3 Object Lock COMPLIANCE retention period in years (minimum 7 years = 84 months)."
  type        = number
  default     = 7

  validation {
    condition     = var.worm_retention_years >= 7
    error_message = "COMPLIANCE WORM retention must be at least 7 years (84 months)."
  }
}

variable "worm_deletion_protection" {
  description = "Enable deletion protection on DynamoDB Global ephemeral session table (true in prod)."
  type        = bool
  default     = true
}

variable "worm_oidc_issuer_url" {
  description = "Keyless GKE Workload Identity OIDC issuer URL federated into AWS STS for WORM log shipping."
  type        = string
  default     = "https://oidc.example.com/gke-pool4"
}

variable "worm_gke_namespace" {
  description = "GKE Pool 4 namespace authorized to assume the keyless WORM shipper IAM role."
  type        = string
  default     = "system-auth"
}

variable "worm_gke_service_account" {
  description = "Kubernetes ServiceAccount authorized to assume the keyless WORM shipper IAM role."
  type        = string
  default     = "worm-shipper"
}

variable "worm_bucket_prefix" {
  description = "Globally unique prefix for primary and failover S3 Object Lock COMPLIANCE buckets."
  type        = string
  default     = "omnichannel-worm-vault"
}

variable "cache_session_ttl_seconds" {
  description = "Automated ephemeral session TTL purge window in seconds (30 days = 2592000 seconds)."
  type        = number
  default     = 2592000

  validation {
    condition     = var.cache_session_ttl_seconds > 0 && var.cache_session_ttl_seconds <= 2592000
    error_message = "Ephemeral session TTL must be positive and <= 30 days (2592000 seconds)."
  }
}

variable "cache_redis_node_type" {
  description = "ElastiCache Valkey/Redis node instance type for ephemeral session cache."
  type        = string
  default     = "cache.t4g.small"
}

variable "cache_num_cache_clusters" {
  description = "Number of cache nodes in the Multi-AZ ElastiCache replication group."
  type        = number
  default     = 2
}
