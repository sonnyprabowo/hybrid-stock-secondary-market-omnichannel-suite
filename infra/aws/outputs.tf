# --- signed_updates_cdn.tf ---

output "updater_distribution_id" {
  description = "CloudFront distribution ID for signed Desktop auto-updates."
  value       = aws_cloudfront_distribution.updates_cdn.id
}

output "updater_distribution_domain_name" {
  description = "CloudFront domain name serving signed Desktop auto-updates."
  value       = aws_cloudfront_distribution.updates_cdn.domain_name
}

output "updater_primary_bucket_name" {
  description = "Primary S3 bucket name for signed Desktop release manifests and installers."
  value       = aws_s3_bucket.updates_primary.id
}

output "updater_replica_bucket_name" {
  description = "Failover S3 CRR replica bucket name for signed Desktop releases."
  value       = aws_s3_bucket.updates_replica.id
}

# --- Core AWS Plane Outputs ---

output "global_accelerator_id" {
  description = "ARN/ID of the AWS Global Accelerator Anycast accelerator."
  value       = aws_globalaccelerator_accelerator.anycast.id
}

output "global_accelerator_dns_name" {
  description = "Anycast DNS name for the AWS Global Accelerator endpoint."
  value       = aws_globalaccelerator_accelerator.anycast.dns_name
}

output "primary_transit_gateway_id" {
  description = "Primary AWS Transit Gateway ID (us-east-1)."
  value       = aws_ec2_transit_gateway.primary.id
}

output "failover_transit_gateway_id" {
  description = "Failover AWS Transit Gateway ID (us-west-2)."
  value       = aws_ec2_transit_gateway.failover.id
}

output "worm_primary_bucket_arn" {
  description = "Primary S3 Object Lock COMPLIANCE WORM vault bucket ARN."
  value       = aws_s3_bucket.worm_primary.arn
}

output "worm_failover_bucket_arn" {
  description = "Failover S3 Object Lock COMPLIANCE WORM replica bucket ARN."
  value       = aws_s3_bucket.worm_failover.arn
}

output "worm_shipper_wif_role_arn" {
  description = "Keyless GKE Workload Identity Federation IAM role ARN for WORM audit writes."
  value       = aws_iam_role.worm_shipper_wif.arn
}

output "ephemeral_sessions_table_arn" {
  description = "DynamoDB Global Table ARN for 30-day TTL ephemeral sessions."
  value       = aws_dynamodb_table.ephemeral_sessions.arn
}

output "ephemeral_sessions_cache_arn" {
  description = "ElastiCache replication group ARN for 30-day TTL ephemeral session caching."
  value       = aws_elasticache_replication_group.ephemeral_sessions.arn
}
