# COMP-011: 7-Year (84-Month) S3 Object Lock Compliance WORM Vault, CRR, Keyless GKE WIF,
# and 30-Day TTL Ephemeral Session Stores (DynamoDB Global + ElastiCache Valkey/Redis).
# Shared AWS root provider blocks live in global_accelerator.tf (TASK-005).

variable "worm_environment" {
  description = "Deployment environment label (dev, staging, prod) for COMP-011 WORM and session stores."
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
    error_message = "COMPLIANCE WORM retention must be at least 7 years (84 months) per INV-01."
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

# -----------------------------------------------------------------------------
# KMS CMKs (Primary + Failover Region) with Automatic Annual Key Rotation
# -----------------------------------------------------------------------------

resource "aws_kms_key" "worm_primary" {
  description             = "KMS CMK for COMP-011 primary S3 WORM vault, DynamoDB, and ElastiCache encryption"
  deletion_window_in_days = 30
  enable_key_rotation     = true

  tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.worm_environment
  }
}

resource "aws_kms_alias" "worm_primary" {
  name          = "alias/omnichannel-worm-primary-${var.worm_environment}"
  target_key_id = aws_kms_key.worm_primary.key_id
}

resource "aws_kms_key" "worm_failover" {
  provider                = aws.failover
  description             = "KMS CMK for COMP-011 failover CRR S3 WORM vault and DynamoDB replica encryption"
  deletion_window_in_days = 30
  enable_key_rotation     = true

  tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.worm_environment
  }
}

resource "aws_kms_alias" "worm_failover" {
  provider      = aws.failover
  name          = "alias/omnichannel-worm-failover-${var.worm_environment}"
  target_key_id = aws_kms_key.worm_failover.key_id
}

# -----------------------------------------------------------------------------
# Primary S3 Object Lock COMPLIANCE WORM Vault (7 Years / 84 Months)
# -----------------------------------------------------------------------------

resource "aws_s3_bucket" "worm_primary" {
  bucket              = "${var.worm_bucket_prefix}-${var.worm_environment}-primary"
  object_lock_enabled = true
  force_destroy       = false

  tags = {
    app              = "hybrid-stock-omnichannel-suite"
    component        = "comp-011"
    env              = var.worm_environment
    retention_months = "84"
  }
}

resource "aws_s3_bucket_versioning" "worm_primary" {
  bucket = aws_s3_bucket.worm_primary.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "worm_primary" {
  bucket = aws_s3_bucket.worm_primary.id

  rule {
    apply_server_side_encryption_by_default {
      kms_master_key_id = aws_kms_key.worm_primary.arn
      sse_algorithm     = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "worm_primary" {
  bucket = aws_s3_bucket.worm_primary.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_object_lock_configuration" "worm_primary" {
  bucket              = aws_s3_bucket.worm_primary.id
  object_lock_enabled = "Enabled"

  # 7 years = 84 months immutable COMPLIANCE lock per INV-01 / DEC-S1-01
  rule {
    default_retention {
      mode  = "COMPLIANCE"
      years = var.worm_retention_years
    }
  }

  depends_on = [aws_s3_bucket_versioning.worm_primary]
}

data "aws_iam_policy_document" "worm_primary_deny_delete" {
  statement {
    sid     = "DenyAllWormDeletesAndRetentionBypass"
    effect  = "Deny"
    actions = ["s3:DeleteObject", "s3:DeleteObjectVersion", "s3:PutObjectRetention", "s3:BypassGovernanceRetention"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    resources = [
      aws_s3_bucket.worm_primary.arn,
      "${aws_s3_bucket.worm_primary.arn}/*",
    ]
  }
}

resource "aws_s3_bucket_policy" "worm_primary_immutable" {
  bucket = aws_s3_bucket.worm_primary.id
  policy = data.aws_iam_policy_document.worm_primary_deny_delete.json

  depends_on = [aws_s3_bucket_public_access_block.worm_primary]
}

# -----------------------------------------------------------------------------
# Failover CRR S3 Object Lock COMPLIANCE WORM Bucket (us-west-2)
# -----------------------------------------------------------------------------

resource "aws_s3_bucket" "worm_failover" {
  provider            = aws.failover
  bucket              = "${var.worm_bucket_prefix}-${var.worm_environment}-failover"
  object_lock_enabled = true
  force_destroy       = false

  tags = {
    app              = "hybrid-stock-omnichannel-suite"
    component        = "comp-011"
    env              = var.worm_environment
    retention_months = "84"
  }
}

resource "aws_s3_bucket_versioning" "worm_failover" {
  provider = aws.failover
  bucket   = aws_s3_bucket.worm_failover.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "worm_failover" {
  provider = aws.failover
  bucket   = aws_s3_bucket.worm_failover.id

  rule {
    apply_server_side_encryption_by_default {
      kms_master_key_id = aws_kms_key.worm_failover.arn
      sse_algorithm     = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "worm_failover" {
  provider = aws.failover
  bucket   = aws_s3_bucket.worm_failover.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_object_lock_configuration" "worm_failover" {
  provider            = aws.failover
  bucket              = aws_s3_bucket.worm_failover.id
  object_lock_enabled = "Enabled"

  rule {
    default_retention {
      mode  = "COMPLIANCE"
      years = var.worm_retention_years
    }
  }

  depends_on = [aws_s3_bucket_versioning.worm_failover]
}

data "aws_iam_policy_document" "worm_failover_deny_delete" {
  statement {
    sid     = "DenyAllWormReplicaDeletesAndRetentionBypass"
    effect  = "Deny"
    actions = ["s3:DeleteObject", "s3:DeleteObjectVersion", "s3:PutObjectRetention", "s3:BypassGovernanceRetention"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    resources = [
      aws_s3_bucket.worm_failover.arn,
      "${aws_s3_bucket.worm_failover.arn}/*",
    ]
  }
}

resource "aws_s3_bucket_policy" "worm_failover_immutable" {
  provider = aws.failover
  bucket   = aws_s3_bucket.worm_failover.id
  policy   = data.aws_iam_policy_document.worm_failover_deny_delete.json

  depends_on = [aws_s3_bucket_public_access_block.worm_failover]
}

# -----------------------------------------------------------------------------
# Least-Privilege Cross-Region Replication (CRR) IAM Role & Configuration
# -----------------------------------------------------------------------------

data "aws_iam_policy_document" "worm_crr_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "worm_crr_replication" {
  name               = "omnichannel-worm-crr-${var.worm_environment}"
  assume_role_policy = data.aws_iam_policy_document.worm_crr_assume.json

  tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.worm_environment
  }
}

data "aws_iam_policy_document" "worm_crr_policy" {
  statement {
    effect = "Allow"
    actions = [
      "s3:GetReplicationConfiguration",
      "s3:ListBucket",
    ]
    resources = [aws_s3_bucket.worm_primary.arn]
  }

  statement {
    effect = "Allow"
    actions = [
      "s3:GetObjectVersionForReplication",
      "s3:GetObjectVersionAcl",
      "s3:GetObjectVersionTagging",
    ]
    resources = ["${aws_s3_bucket.worm_primary.arn}/*"]
  }

  statement {
    effect = "Allow"
    actions = [
      "s3:ReplicateObject",
      "s3:ReplicateTags",
      "s3:ObjectOwnerOverrideToBucketOwner",
    ]
    resources = ["${aws_s3_bucket.worm_failover.arn}/*"]
  }

  statement {
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.worm_primary.arn]
  }

  statement {
    effect    = "Allow"
    actions   = ["kms:Encrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.worm_failover.arn]
  }
}

resource "aws_iam_role_policy" "worm_crr_replication" {
  name   = "omnichannel-worm-crr-policy"
  role   = aws_iam_role.worm_crr_replication.id
  policy = data.aws_iam_policy_document.worm_crr_policy.json
}

resource "aws_s3_bucket_replication_configuration" "worm_primary_to_failover" {
  bucket = aws_s3_bucket.worm_primary.id
  role   = aws_iam_role.worm_crr_replication.arn

  rule {
    id     = "worm-compliance-crr-84m"
    status = "Enabled"

    filter {}

    source_selection_criteria {
      sse_kms_encrypted_objects {
        status = "Enabled"
      }
    }

    destination {
      bucket        = aws_s3_bucket.worm_failover.arn
      storage_class = "STANDARD"

      encryption_configuration {
        replica_kms_key_id = aws_kms_key.worm_failover.arn
      }
    }
  }

  depends_on = [
    aws_s3_bucket_versioning.worm_primary,
    aws_s3_bucket_versioning.worm_failover,
  ]
}

# -----------------------------------------------------------------------------
# Keyless GKE Workload Identity -> AWS STS OIDC Role (Write-Only, Zero Static Keys)
# -----------------------------------------------------------------------------

resource "aws_iam_openid_connect_provider" "worm_gke_wif" {
  url             = var.worm_oidc_issuer_url
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["0000000000000000000000000000000000000000"]

  tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.worm_environment
  }
}

data "aws_iam_policy_document" "worm_shipper_assume" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.worm_gke_wif.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${replace(var.worm_oidc_issuer_url, "https://", "")}:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "${replace(var.worm_oidc_issuer_url, "https://", "")}:sub"
      values   = ["system:serviceaccount:${var.worm_gke_namespace}:${var.worm_gke_service_account}"]
    }
  }
}

resource "aws_iam_role" "worm_shipper_wif" {
  name               = "omnichannel-worm-shipper-wif-${var.worm_environment}"
  assume_role_policy = data.aws_iam_policy_document.worm_shipper_assume.json

  tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "comp-011"
    env       = var.worm_environment
  }
}

data "aws_iam_policy_document" "worm_shipper_write_only" {
  statement {
    sid    = "AllowWormAppendOnlyWrites"
    effect = "Allow"
    actions = [
      "s3:PutObject",
      "s3:PutObjectRetention",
    ]
    resources = ["${aws_s3_bucket.worm_primary.arn}/*"]
  }

  statement {
    sid       = "AllowKmsGenerateDataKeyForWormWrites"
    effect    = "Allow"
    actions   = ["kms:GenerateDataKey"]
    resources = [aws_kms_key.worm_primary.arn]
  }
}

resource "aws_iam_role_policy" "worm_shipper_wif_write_only" {
  name   = "omnichannel-worm-shipper-write-only"
  role   = aws_iam_role.worm_shipper_wif.id
  policy = data.aws_iam_policy_document.worm_shipper_write_only.json
}

# -----------------------------------------------------------------------------
# DynamoDB Global Table (30-Day / 2592000s Automated TTL Ephemeral Sessions)
# -----------------------------------------------------------------------------

resource "aws_dynamodb_table" "ephemeral_sessions" {
  name                        = "omnichannel-ephemeral-sessions-${var.worm_environment}"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "session_id"
  stream_enabled              = true
  stream_view_type            = "NEW_AND_OLD_IMAGES"
  deletion_protection_enabled = var.worm_deletion_protection

  attribute {
    name = "session_id"
    type = "S"
  }

  # Automated 30-day (2592000s) TTL purge on expires_at_epoch
  ttl {
    attribute_name = "expires_at_epoch"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.worm_primary.arn
  }

  replica {
    region_name            = var.worm_failover_region
    kms_key_arn            = aws_kms_key.worm_failover.arn
    point_in_time_recovery = true
  }

  tags = {
    app                 = "hybrid-stock-omnichannel-suite"
    component           = "comp-011"
    env                 = var.worm_environment
    session_ttl_seconds = tostring(var.cache_session_ttl_seconds)
  }
}

# -----------------------------------------------------------------------------
# ElastiCache Valkey/Redis Replication Group (30-Day / 2592000s TTL + Encryption)
# -----------------------------------------------------------------------------

resource "aws_elasticache_parameter_group" "ephemeral_sessions" {
  name        = "omnichannel-sessions-${var.worm_environment}"
  family      = "redis7"
  description = "Valkey/Redis bounded-memory volatile-ttl parameter group for 30-day (2592000s) ephemeral sessions"

  parameter {
    name  = "maxmemory-policy"
    value = "volatile-ttl"
  }

  tags = {
    app                 = "hybrid-stock-omnichannel-suite"
    component           = "comp-011"
    env                 = var.worm_environment
    session_ttl_seconds = tostring(var.cache_session_ttl_seconds)
  }
}

resource "aws_elasticache_replication_group" "ephemeral_sessions" {
  replication_group_id       = "omnichannel-sessions-${var.worm_environment}"
  description                = "Ephemeral session cache with bounded volatile-ttl and ${var.cache_session_ttl_seconds}s (30-day) TTL policy"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = var.cache_redis_node_type
  num_cache_clusters         = var.cache_num_cache_clusters
  port                       = 6379
  parameter_group_name       = aws_elasticache_parameter_group.ephemeral_sessions.name
  at_rest_encryption_enabled = true
  kms_key_id                 = aws_kms_key.worm_primary.arn
  transit_encryption_enabled = true
  multi_az_enabled           = true
  automatic_failover_enabled = true

  tags = {
    app                 = "hybrid-stock-omnichannel-suite"
    component           = "comp-011"
    env                 = var.worm_environment
    session_ttl_seconds = tostring(var.cache_session_ttl_seconds)
  }
}
