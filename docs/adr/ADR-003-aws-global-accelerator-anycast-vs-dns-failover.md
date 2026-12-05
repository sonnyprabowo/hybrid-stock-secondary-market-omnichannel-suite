# ADR-003: Desktop Failover Edge via AWS Global Accelerator Anycast vs. DNS-Only Failover

- **Status**: Accepted
- **Date**: 2026-12-03
- **Components**: `COMP-002`, `COMP-008`
- **Requirements**: `REQ-002`, `REQ-013`, `REQ-014`

## Context

Desktop trading terminals hold long-lived HTTP/2 gRPC TCP streams to `grpc.example.com:443`. When an edge region (`us-east-1`) experiences an outage, clients that cache resolved DNS records—or keep open sockets bound to an unresponsive regional IP—fail to migrate within the `RTO < 30 s` SLA under DNS-only failover.

## Decision

Place **AWS Global Accelerator** Anycast static IPs in front of dual-region AWS Network Load Balancers (`us-east-1` primary `10.26.0.0/16` and `us-west-2` failover `10.27.0.0/16`) backed by immutable ECS Fargate Envoy proxies (`infra/aws/global_accelerator.tf`):

- `aws_globalaccelerator_listener.grpc_tls` forwards TCP `443` with `client_affinity = "SOURCE_IP"`.
- Both primary and failover endpoint groups probe TCP `443` every `health_check_interval_seconds = 10` with `threshold_count = 2`, yielding a deterministic `20 s` (`< 30 s`) health failover window without changing client-side IPs.
- Envoy proxies route traffic privately across AWS Transit Gateway (`ASN 65020`) and GCP NCC (`ASN 65010`) HA VPN (`BFD 300 ms x 3`) to GKE Pool 2 (`grpc-desktop`).

## Architecture Diagram

```mermaid
flowchart TD
  C1["Desktop Terminal (grpc.example.com:443)"]
  GA["AWS Global Accelerator (Static Anycast IPs)"]

  subgraph aws_primary ["Primary Edge (us-east-1, 10.26.0.0/16)"]
    NLB1["Primary NLB (10s probe x 2 = 20s)"]
    ENV1["ECS Fargate Envoy Proxy"]
  end

  subgraph aws_failover ["Failover Edge (us-west-2, 10.27.0.0/16)"]
    NLB2["Failover NLB (Automatic Shift < 30s)"]
    ENV2["ECS Fargate Envoy Proxy"]
  end

  TGW["AWS TGW (ASN 65020) -> GCP NCC (ASN 65010)"]

  C1 --> |"SOURCE_IP Affinity TCP 443"| GA
  GA --> |"Healthy Primary Route"| NLB1
  GA --> |"Failover Route on 2 Failed Probes"| NLB2
  NLB1 --> |"mTLS Forward"| ENV1
  NLB2 --> |"mTLS Forward"| ENV2
  ENV1 --> |"HA VPN + BFD 300ms x 3"| TGW
  ENV2 --> |"HA VPN + BFD 300ms x 3"| TGW
```

## Alternatives Considered

| Option | Summary | Trade-off | Outcome |
|---|---|---|---|
| **Option A (Chosen)** | AWS Global Accelerator Anycast + Dual-Region NLB/Envoy | Incurs Global Accelerator hourly and data-transfer cost in prod (`$2,150/mo` AWS tier) | **Accepted** — eliminates client DNS cache staleness and meets `RTO < 30 s` (`20 s` probe convergence) |
| **Option B** | Route 53 DNS health-check failover only | Lower monthly edge cost | Rejected — OS/JVM/Electron/gRPC connection pools ignore short DNS TTLs on active TCP streams, exceeding `30 s` RTO |

## Consequences

- Clients connect to immutable Anycast IPs; failover occurs at the AWS edge fabric in `<= 20 s` without waiting for client DNS expiration.
- `tests/test_cidr_bgp.py` verifies `health_check_interval_seconds == 10`, `threshold_count == 2`, `interval * threshold < 30`, and non-overlapping CIDRs/ASNs.

## Verification CLI Twins

- **Multi-Line**:
```bash
aws globalaccelerator list-endpoint-groups \
  --listener-arn arn:aws:globalaccelerator::123456789012:accelerator/example-id/listener/example-listener \
  --query "EndpointGroups[*].EndpointDescriptions[*].[EndpointId,HealthState]"
```

- **Single-Line**:
```bash
aws globalaccelerator list-endpoint-groups --listener-arn arn:aws:globalaccelerator::123456789012:accelerator/example-id/listener/example-listener --query "EndpointGroups[*].EndpointDescriptions[*].[EndpointId,HealthState]"
```
