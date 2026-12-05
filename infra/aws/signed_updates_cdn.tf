# COMP-009: Signed Desktop Auto-Updater CloudFront + OAC + S3 CRR (updates.example.com)
# Shared infra/aws root coexistence: provider "aws", provider "aws.failover", and terraform {}
# are owned by global_accelerator.tf (TASK-005).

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
  description = "Days before non-current installer blobs under installers/ expire (PR-42)."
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

locals {
  updater_common_tags = {
    app         = "hybrid-stock-omnichannel-suite"
    component   = "comp-009"
    environment = var.updater_environment
  }
}

# ------------------------------------------------------------------------------
# Primary S3 Releases Bucket (us-east-1)
# ------------------------------------------------------------------------------

resource "aws_kms_key" "updates_primary" {
  description             = "KMS key for primary signed Desktop auto-updater S3 bucket"
  deletion_window_in_days = 30
  enable_key_rotation     = true
  tags                    = local.updater_common_tags
}

resource "aws_kms_alias" "updates_primary" {
  name          = "alias/${var.updater_bucket_prefix}-${var.updater_environment}-primary"
  target_key_id = aws_kms_key.updates_primary.key_id
}

resource "aws_s3_bucket" "updates_primary" {
  bucket = "${var.updater_bucket_prefix}-${var.updater_environment}-primary"
  tags   = local.updater_common_tags
}

resource "aws_s3_bucket_versioning" "updates_primary" {
  bucket = aws_s3_bucket.updates_primary.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "updates_primary" {
  bucket = aws_s3_bucket.updates_primary.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.updates_primary.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "updates_primary" {
  bucket                  = aws_s3_bucket.updates_primary.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# PR-42: Retire non-current installer blobs under installers/ after 180 days while
# preserving signed manifest hashes under manifests/ for rollback verification.
resource "aws_s3_bucket_lifecycle_configuration" "updates_primary" {
  depends_on = [aws_s3_bucket_versioning.updates_primary]
  bucket     = aws_s3_bucket.updates_primary.id

  rule {
    id     = "retire-noncurrent-installers"
    status = "Enabled"

    filter {
      prefix = "installers/"
    }

    noncurrent_version_expiration {
      noncurrent_days = var.updater_noncurrent_expire_days
    }
  }
}

# ------------------------------------------------------------------------------
# Failover S3 CRR Replica Bucket (aws.failover)
# ------------------------------------------------------------------------------

resource "aws_kms_key" "updates_replica" {
  provider                = aws.failover
  description             = "KMS key for failover CRR signed Desktop auto-updater S3 bucket"
  deletion_window_in_days = 30
  enable_key_rotation     = true
  tags                    = local.updater_common_tags
}

resource "aws_kms_alias" "updates_replica" {
  provider      = aws.failover
  name          = "alias/${var.updater_bucket_prefix}-${var.updater_environment}-replica"
  target_key_id = aws_kms_key.updates_replica.key_id
}

resource "aws_s3_bucket" "updates_replica" {
  provider = aws.failover
  bucket   = "${var.updater_bucket_prefix}-${var.updater_environment}-${var.updater_failover_region}-replica"
  tags     = local.updater_common_tags
}

resource "aws_s3_bucket_versioning" "updates_replica" {
  provider = aws.failover
  bucket   = aws_s3_bucket.updates_replica.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "updates_replica" {
  provider = aws.failover
  bucket   = aws_s3_bucket.updates_replica.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.updates_replica.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "updates_replica" {
  provider                = aws.failover
  bucket                  = aws_s3_bucket.updates_replica.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ------------------------------------------------------------------------------
# Least-Privilege IAM Role & S3 Cross-Region Replication (CRR)
# ------------------------------------------------------------------------------

resource "aws_iam_role" "updates_crr" {
  name = "${var.updater_bucket_prefix}-${var.updater_environment}-crr-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowS3ReplicationAssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "s3.amazonaws.com"
        }
        Action = "sts:AssumeRole"
      }
    ]
  })

  tags = local.updater_common_tags
}

resource "aws_iam_role_policy" "updates_crr" {
  name = "${var.updater_bucket_prefix}-${var.updater_environment}-crr-policy"
  role = aws_iam_role.updates_crr.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadPrimaryBucketConfig"
        Effect = "Allow"
        Action = [
          "s3:GetReplicationConfiguration",
          "s3:ListBucket"
        ]
        Resource = aws_s3_bucket.updates_primary.arn
      },
      {
        Sid    = "ReadPrimaryObjectVersions"
        Effect = "Allow"
        Action = [
          "s3:GetObjectVersionForReplication",
          "s3:GetObjectVersionAcl",
          "s3:GetObjectVersionTagging"
        ]
        Resource = "${aws_s3_bucket.updates_primary.arn}/*"
      },
      {
        Sid    = "ReplicateToFailoverBucket"
        Effect = "Allow"
        Action = [
          "s3:ReplicateObject",
          "s3:ReplicateDelete",
          "s3:ReplicateTags"
        ]
        Resource = "${aws_s3_bucket.updates_replica.arn}/*"
      },
      {
        Sid      = "DecryptPrimaryObjects"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = aws_kms_key.updates_primary.arn
      },
      {
        Sid      = "EncryptReplicaObjects"
        Effect   = "Allow"
        Action   = ["kms:Encrypt"]
        Resource = aws_kms_key.updates_replica.arn
      }
    ]
  })
}

resource "aws_s3_bucket_replication_configuration" "updates_crr" {
  depends_on = [
    aws_s3_bucket_versioning.updates_primary,
    aws_s3_bucket_versioning.updates_replica
  ]

  bucket = aws_s3_bucket.updates_primary.id
  role   = aws_iam_role.updates_crr.arn

  rule {
    id     = "replicate-signed-updates"
    status = "Enabled"

    filter {}

    delete_marker_replication {
      status = "Disabled"
    }

    source_selection_criteria {
      sse_kms_encrypted_objects {
        status = "Enabled"
      }
    }

    destination {
      bucket        = aws_s3_bucket.updates_replica.arn
      storage_class = "STANDARD"

      encryption_configuration {
        replica_kms_key_id = aws_kms_key.updates_replica.arn
      }
    }
  }
}

# ------------------------------------------------------------------------------
# CloudFront Origin Access Control (OAC), Security Headers & Distribution
# ------------------------------------------------------------------------------

resource "aws_cloudfront_origin_access_control" "updates_oac" {
  name                              = "${var.updater_bucket_prefix}-${var.updater_environment}-oac"
  description                       = "OAC SigV4 access from CloudFront to signed Desktop updates S3 bucket"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_response_headers_policy" "updates_security_headers" {
  name    = "${var.updater_bucket_prefix}-${var.updater_environment}-headers"
  comment = "HSTS and nosniff security headers for signed Desktop auto-updater responses"

  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 63072000
      include_subdomains         = true
      preload                    = true
      override                   = true
    }

    content_type_options {
      override = true
    }
  }
}

resource "aws_cloudfront_distribution" "updates_cdn" {
  enabled             = true
  is_ipv6_enabled     = true
  comment             = "Signed Desktop Auto-Updater CDN (COMP-009)"
  default_root_object = "manifests/latest.json"
  aliases             = [var.updater_domain_name]
  web_acl_id          = var.updater_waf_web_acl_arn

  origin {
    domain_name              = aws_s3_bucket.updates_primary.bucket_regional_domain_name
    origin_id                = "s3-updates-primary"
    origin_access_control_id = aws_cloudfront_origin_access_control.updates_oac.id
  }

  default_cache_behavior {
    target_origin_id           = "s3-updates-primary"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    response_headers_policy_id = aws_cloudfront_response_headers_policy.updates_security_headers.id

    forwarded_values {
      query_string = false

      cookies {
        forward = "none"
      }
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    acm_certificate_arn      = var.updater_acm_certificate_arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.3_2025"
  }

  tags = local.updater_common_tags
}

resource "aws_s3_bucket_policy" "updates_primary_oac" {
  bucket = aws_s3_bucket.updates_primary.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowCloudFrontOACReadOnly"
        Effect = "Allow"
        Principal = {
          Service = "cloudfront.amazonaws.com"
        }
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.updates_primary.arn}/*"
        Condition = {
          StringEquals = {
            "AWS:SourceArn" = aws_cloudfront_distribution.updates_cdn.arn
          }
        }
      },
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.updates_primary.arn,
          "${aws_s3_bucket.updates_primary.arn}/*"
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      }
    ]
  })
}

# ------------------------------------------------------------------------------
# Outputs
# ------------------------------------------------------------------------------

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
