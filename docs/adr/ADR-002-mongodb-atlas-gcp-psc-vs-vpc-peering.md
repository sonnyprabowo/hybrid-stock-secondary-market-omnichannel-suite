# ADR-002: MongoDB Atlas Connectivity via GCP Private Service Connect (PSC) vs. VPC Peering

- **Status**: Accepted
- **Date**: 2026-12-03
- **Components**: `COMP-006`, `COMP-011`
- **Requirements**: `REQ-015`, `REQ-016`

## Context

Desktop workspaces, chart layouts, and UI presets (capped at `256 KiB` per document with `preset_version` optimistic concurrency and `30-day` soft-delete TTL) are stored in MongoDB Atlas (`infra/atlas/atlas_cluster.tf`), keeping UI layout state isolated from the Cloud Spanner financial order ledger. GKE workloads in `10.16.0.0/16` (`us-central1`) must reach Atlas on TCP `27017` without traversing the public internet, without risking RFC 1918 CIDR collisions across On-Premises (`10.106.0.0/16`) and AWS (`10.26.0.0/16`, `10.27.0.0/16`), and without hitting GCP non-transitive VPC peering limits.

## Decision

Connect GKE pods (`10.16.64.0/18`) to MongoDB Atlas exclusively through **GCP Private Service Connect (PSC)** declared in `infra/atlas/psc_endpoint.tf`:

- Dedicated PSC subnetwork `10.16.200.0/24` inside the GCP NCC VPC (`10.16.0.0/16`).
- `mongodbatlas_privatelink_endpoint` paired with internal `google_compute_address` (`purpose = "GCE_ENDPOINT"`) and `google_compute_forwarding_rule` (`load_balancing_scheme = ""`).
- Explicit egress firewall `allow_gke_to_atlas_psc` permitting TCP `27017` solely from `10.16.64.0/18` to `10.16.200.0/24` (`0` public hops, zero `0.0.0.0/0` access lists).

## Architecture Diagram

```mermaid
flowchart TD
  subgraph gcp_vpc ["GCP NCC VPC (10.16.0.0/16)"]
    GKE["GKE Pool 2 (grpc-desktop, 10.16.64.0/18)"]
    FW["Egress Firewall (TCP 27017 only)"]
    PSC["PSC Endpoint Subnet (10.16.200.0/24)"]
  end

  subgraph atlas_plane ["MongoDB Atlas PrivateLink"]
    PL["Atlas PSC Service Attachment"]
    M30["Atlas M30 Cluster (UI Presets <= 256 KiB)"]
  end

  GKE --> |"Workspace Preset Read/Write"| FW
  FW --> |"Private Internal Route"| PSC
  PSC --> |"Layer-4 PSC Tunnel (0 Public Hops)"| PL
  PL --> |"30d TTL + Optimistic Preset Lock"| M30
```

## Alternatives Considered

| Option | Summary | Trade-off | Outcome |
|---|---|---|---|
| **Option A (Chosen)** | GCP Private Service Connect (`10.16.200.0/24`) | Requires `compute.googleapis.com` forwarding rule and Atlas PrivateLink endpoint | **Accepted** — eliminates CIDR overlap and GCP non-transitive VPC peering limitations |
| **Option B** | Atlas VPC Network Peering (`mongodbatlas_network_peering`) | Simpler initial setup on single VPCs | Rejected — non-transitive peering blocks hybrid topologies and increases RFC 1918 CIDR collision risk (`FV-001`) |
| **Option C** | Public IP Access List (`0.0.0.0/0` or NAT egress) | Zero private-link setup | Rejected — violates private-plane data boundary and exposes port `27017` to public routing |

## Consequences

- Zero public internet hops exist between GKE Pool 2 (`grpc-desktop`) and MongoDB Atlas.
- `tests/test_atlas_psc.py` enforces static rejection of `0.0.0.0/0`, `mongodbatlas_network_peering`, and `mongodbatlas_project_ip_access_list`.

## Verification CLI Twins

- **Multi-Line**:
```bash
gcloud compute forwarding-rules list \
  --filter="name~'atlas-psc'" \
  --format="table(name,region,IPAddress,target)"
```

- **Single-Line**:
```bash
gcloud compute forwarding-rules list --filter="name~'atlas-psc'" --format="table(name,region,IPAddress,target)"
```
