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

locals {
  aws_tgw_common_tags = {
    app       = "hybrid-stock-omnichannel-suite"
    component = "edge-network"
    env       = var.aws_tgw_environment
  }
}

resource "aws_ec2_transit_gateway" "primary" {
  description                     = "Primary AWS Transit Gateway for cross-cloud and inter-region routing"
  amazon_side_asn                 = var.aws_tgw_asn
  auto_accept_shared_attachments  = "enable"
  default_route_table_association = "enable"
  default_route_table_propagation = "enable"

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-aws-tgw-primary"
  })
}

resource "aws_ec2_transit_gateway_vpc_attachment" "primary_vpc" {
  subnet_ids         = [aws_subnet.ga_primary_envoy.id]
  transit_gateway_id = aws_ec2_transit_gateway.primary.id
  vpc_id             = aws_vpc.ga_primary.id

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-tgw-attach-primary"
  })
}

resource "aws_ec2_transit_gateway" "failover" {
  provider                        = aws.failover
  description                     = "Failover AWS Transit Gateway (us-west-2) for cross-region mesh"
  amazon_side_asn                 = var.aws_tgw_asn
  auto_accept_shared_attachments  = "enable"
  default_route_table_association = "enable"
  default_route_table_propagation = "enable"

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-aws-tgw-failover"
  })
}

resource "aws_ec2_transit_gateway_vpc_attachment" "failover_vpc" {
  provider           = aws.failover
  subnet_ids         = [aws_subnet.ga_failover_envoy.id]
  transit_gateway_id = aws_ec2_transit_gateway.failover.id
  vpc_id             = aws_vpc.ga_failover.id

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-tgw-attach-failover"
  })
}

resource "aws_ec2_transit_gateway_peering_attachment" "primary_to_failover" {
  peer_region             = var.aws_failover_region
  peer_transit_gateway_id = aws_ec2_transit_gateway.failover.id
  transit_gateway_id      = aws_ec2_transit_gateway.primary.id

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-tgw-peering"
  })
}

resource "aws_customer_gateway" "gcp_ncc" {
  bgp_asn    = var.aws_tgw_gcp_asn
  ip_address = var.aws_tgw_gcp_peer_ip
  type       = "ipsec.1"

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-cgw-gcp-ncc"
  })
}

resource "aws_vpn_connection" "gcp_ncc_ha" {
  customer_gateway_id = aws_customer_gateway.gcp_ncc.id
  transit_gateway_id  = aws_ec2_transit_gateway.primary.id
  type                = "ipsec.1"
  static_routes_only  = false
  tunnel1_inside_cidr = "169.254.21.0/30"
  tunnel2_inside_cidr = "169.254.22.0/30"

  tags = merge(local.aws_tgw_common_tags, {
    Name = "omnichannel-vpn-aws-to-gcp"
  })
}
