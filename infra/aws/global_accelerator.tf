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

provider "aws" {
  region = var.aws_primary_region

  default_tags {
    tags = {
      app       = "hybrid-stock-omnichannel-suite"
      component = "edge-network"
      env       = var.aws_ga_environment
    }
  }
}

provider "aws" {
  alias  = "failover"
  region = var.aws_failover_region

  default_tags {
    tags = {
      app       = "hybrid-stock-omnichannel-suite"
      component = "edge-network"
      env       = var.aws_ga_environment
    }
  }
}

locals {
  aws_ga_common_tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "edge-network"
    env       = var.aws_ga_environment
  }
}

# Primary Region (us-east-1): 10.26.0.0/16
resource "aws_vpc" "ga_primary" {
  cidr_block           = var.aws_ga_primary_vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = merge(local.aws_ga_common_tags, {
    Name = "omnichannel-aws-primary-vpc"
  })
}

resource "aws_subnet" "ga_primary_nlb" {
  vpc_id            = aws_vpc.ga_primary.id
  cidr_block        = "10.26.1.0/24"
  availability_zone = "${var.aws_primary_region}a"

  tags = merge(local.aws_ga_common_tags, {
    Name = "omnichannel-aws-primary-nlb-subnet"
  })
}

resource "aws_subnet" "ga_primary_envoy" {
  vpc_id            = aws_vpc.ga_primary.id
  cidr_block        = "10.26.16.0/20"
  availability_zone = "${var.aws_primary_region}a"

  tags = merge(local.aws_ga_common_tags, {
    Name = "omnichannel-aws-primary-envoy-subnet"
  })
}

resource "aws_lb" "ga_primary_nlb" {
  name               = "omnichannel-primary-nlb"
  internal           = false
  load_balancer_type = "network"
  subnets            = [aws_subnet.ga_primary_nlb.id]

  tags = local.aws_ga_common_tags
}

resource "aws_ecs_cluster" "ga_primary" {
  name = "omnichannel-anycast-primary"

  tags = local.aws_ga_common_tags
}

resource "aws_ecs_task_definition" "ga_primary_envoy" {
  family                   = "omnichannel-envoy-anycast-primary"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"

  container_definitions = jsonencode([
    {
      name                   = "envoy-anycast-proxy"
      image                  = var.aws_ga_envoy_image
      essential              = true
      user                   = "10001:10001"
      readonlyRootFilesystem = true
      portMappings = [
        {
          containerPort = 8443
          hostPort      = 8443
          protocol      = "tcp"
        }
      ]
    }
  ])

  tags = local.aws_ga_common_tags
}

resource "aws_ecs_service" "ga_primary_envoy" {
  name            = "omnichannel-envoy-primary"
  cluster         = aws_ecs_cluster.ga_primary.id
  task_definition = aws_ecs_task_definition.ga_primary_envoy.arn
  desired_count   = 2
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = [aws_subnet.ga_primary_envoy.id]
    assign_public_ip = false
  }

  tags = local.aws_ga_common_tags
}

# Failover Region (us-west-2): 10.27.0.0/16
resource "aws_vpc" "ga_failover" {
  provider             = aws.failover
  cidr_block           = var.aws_ga_failover_vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = merge(local.aws_ga_common_tags, {
    Name = "omnichannel-aws-failover-vpc"
  })
}

resource "aws_subnet" "ga_failover_nlb" {
  provider          = aws.failover
  vpc_id            = aws_vpc.ga_failover.id
  cidr_block        = "10.27.1.0/24"
  availability_zone = "${var.aws_failover_region}a"

  tags = merge(local.aws_ga_common_tags, {
    Name = "omnichannel-aws-failover-nlb-subnet"
  })
}

resource "aws_subnet" "ga_failover_envoy" {
  provider          = aws.failover
  vpc_id            = aws_vpc.ga_failover.id
  cidr_block        = "10.27.16.0/20"
  availability_zone = "${var.aws_failover_region}a"

  tags = merge(local.aws_ga_common_tags, {
    Name = "omnichannel-aws-failover-envoy-subnet"
  })
}

resource "aws_lb" "ga_failover_nlb" {
  provider           = aws.failover
  name               = "omnichannel-failover-nlb"
  internal           = false
  load_balancer_type = "network"
  subnets            = [aws_subnet.ga_failover_nlb.id]

  tags = local.aws_ga_common_tags
}

resource "aws_ecs_cluster" "ga_failover" {
  provider = aws.failover
  name     = "omnichannel-anycast-failover"

  tags = local.aws_ga_common_tags
}

resource "aws_ecs_task_definition" "ga_failover_envoy" {
  provider                 = aws.failover
  family                   = "omnichannel-envoy-anycast-failover"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"

  container_definitions = jsonencode([
    {
      name                   = "envoy-anycast-proxy"
      image                  = var.aws_ga_envoy_image
      essential              = true
      user                   = "10001:10001"
      readonlyRootFilesystem = true
      portMappings = [
        {
          containerPort = 8443
          hostPort      = 8443
          protocol      = "tcp"
        }
      ]
    }
  ])

  tags = local.aws_ga_common_tags
}

resource "aws_ecs_service" "ga_failover_envoy" {
  provider        = aws.failover
  name            = "omnichannel-envoy-failover"
  cluster         = aws_ecs_cluster.ga_failover.id
  task_definition = aws_ecs_task_definition.ga_failover_envoy.arn
  desired_count   = 2
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = [aws_subnet.ga_failover_envoy.id]
    assign_public_ip = false
  }

  tags = local.aws_ga_common_tags
}

# AWS Global Accelerator Anycast (RTO = 10s * 2 = 20s < 30s)
resource "aws_globalaccelerator_accelerator" "anycast" {
  name            = "omnichannel-trading-anycast"
  ip_address_type = "IPV4"
  enabled         = true

  tags = local.aws_ga_common_tags
}

resource "aws_globalaccelerator_listener" "grpc_tls" {
  accelerator_arn = aws_globalaccelerator_accelerator.anycast.id
  client_affinity = "SOURCE_IP"
  protocol        = "TCP"

  port_range {
    from_port = 443
    to_port   = 443
  }
}

resource "aws_globalaccelerator_endpoint_group" "primary" {
  listener_arn                  = aws_globalaccelerator_listener.grpc_tls.id
  endpoint_group_region         = var.aws_primary_region
  health_check_interval_seconds = 10
  health_check_port             = 443
  health_check_protocol         = "TCP"
  threshold_count               = 2
  traffic_dial_percentage       = 100

  endpoint_configuration {
    endpoint_id                    = aws_lb.ga_primary_nlb.arn
    weight                         = 100
    client_ip_preservation_enabled = true
  }
}

resource "aws_globalaccelerator_endpoint_group" "failover" {
  listener_arn                  = aws_globalaccelerator_listener.grpc_tls.id
  endpoint_group_region         = var.aws_failover_region
  health_check_interval_seconds = 10
  health_check_port             = 443
  health_check_protocol         = "TCP"
  threshold_count               = 2
  traffic_dial_percentage       = 100

  endpoint_configuration {
    endpoint_id                    = aws_lb.ga_failover_nlb.arn
    weight                         = 10
    client_ip_preservation_enabled = true
  }
}

# Route 53, WAFv2 & Shield Advanced
resource "aws_route53_zone" "primary" {
  name = var.aws_ga_domain_name

  tags = local.aws_ga_common_tags
}

resource "aws_route53_record" "trade_web" {
  zone_id = aws_route53_zone.primary.zone_id
  name    = "trade.example.com"
  type    = "A"

  alias {
    name                   = aws_globalaccelerator_accelerator.anycast.dns_name
    zone_id                = aws_globalaccelerator_accelerator.anycast.hosted_zone_id
    evaluate_target_health = true
  }
}

resource "aws_route53_record" "grpc_desktop" {
  zone_id = aws_route53_zone.primary.zone_id
  name    = "grpc.example.com"
  type    = "A"

  alias {
    name                   = aws_globalaccelerator_accelerator.anycast.dns_name
    zone_id                = aws_globalaccelerator_accelerator.anycast.hosted_zone_id
    evaluate_target_health = true
  }
}

resource "aws_wafv2_web_acl" "edge_waf" {
  name        = "omnichannel-edge-waf"
  description = "Regional WAFv2 protection for omnichannel trading edge"
  scope       = "REGIONAL"

  default_action {
    allow {}
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "omnichannel-edge-waf"
    sampled_requests_enabled   = true
  }

  tags = local.aws_ga_common_tags
}

resource "aws_shield_protection" "anycast_shield" {
  name         = "omnichannel-anycast-shield"
  resource_arn = aws_globalaccelerator_accelerator.anycast.id

  tags = local.aws_ga_common_tags
}
