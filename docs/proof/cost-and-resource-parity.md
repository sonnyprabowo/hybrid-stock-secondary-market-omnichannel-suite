# Cost, Budget & Resource Parity

This reference documents parity across the infrastructure-as-code definitions (`infra/`, `k8s/`), operator lifecycle scripts (`scripts/lifecycle.sh`, `scripts/lifecycle.ps1`, `scripts/teardown.sh`, `scripts/teardown.ps1`), operational runbook ([RB-003](../runbooks/RB-003-offline-ci-and-live-drill-teardown.md)), local simulator (`local-sim/sim_harness.py`), and `Makefile`.

## Cost & Budget Envelopes

| Tier / Environment | Scope | Basis | Monthly Cost / Cap (USD) | Source Anchor |
|---|---|---|---:|---|
| **Offline CI & Local Simulator** | Python unit/parity suite, Docker Compose config, local simulator, hygiene scan | `constant` | `$0.00 / mo` | `scripts/verify_repo.py`, `scripts/run_local_sim.py`, `scripts/check_repo_hygiene.py` |
| **Optional Live-Cloud Drill (`dev`)** | Ephemeral failover & scoped teardown (`app=hybrid-stock-omnichannel-suite`, `$10 / $25 / $50` alerts) | `constant` (hard cap) | `<= $50.00 / mo` | `BudgetCapUsd = 50` (`scripts/lifecycle.ps1`), `BUDGET_CAP_USD=50` (`scripts/lifecycle.sh`) |
| **Prod: On-Premises Core** | Bare-metal FIX 4.4 / drop-copy sequencer + HSM pair + FRR BGP/BFD routers | `modeled` | `$2,400 / mo` | `infra/onprem/frr.conf`, `app/risk-fix-sequencer/` |
| **Prod: GCP Core** | Cloud Spanner (`nam6`, `100` PU dev / 4-node prod) + 4-pool GKE + Pub/Sub + BigQuery + App Check | `modeled` | `$14,200 / mo` | `infra/gcp/spanner_ledger.tf`, `infra/gcp/gke_4pools.tf` |
| **Prod: MongoDB Atlas (PSC)** | Dedicated `M30` cluster via GCP Private Service Connect (`10.16.200.0/24`) | `modeled` | `$720 / mo` | `infra/atlas/variables.tf`, `infra/atlas/psc_endpoint.tf` |
| **Prod: Hybrid Backbone** | Dual HA VPN (`BGP + BFD`) / Dedicated Interconnect + Direct Connect egress | `modeled` | `$1,950 / mo` | `infra/gcp/ncc_network.tf`, `infra/aws/tgw_vpn.tf` |
| **Prod: AWS Edge & WORM** | Global Accelerator + CloudFront + WAF/Shield + NLB/ECS + ElastiCache/DynamoDB + S3 WORM | `modeled` | `$2,150 / mo` | `infra/aws/global_accelerator.tf`, `infra/aws/worm_vault.tf` |
| **Prod: Total Modeled TCO** | `$2,400 + $14,200 + $720 + $1,950 + $2,150` | `modeled` | **`$21,420 / mo`** | Exact sum across all 5 planes (2026-12-03 baseline) |

## Cost & Network Parity Flow

```mermaid
flowchart TD
  subgraph offline_tier ["Offline CI & Local Simulator ($0.00 / mo)"]
    L1["Unit, Contract & Hygiene Suite (scripts/verify_repo.py)"]
    L2["Local-Sim Twin (500 Clients, >= 50/s, p99 <= 250ms)"]
  end

  subgraph drill_tier ["Optional Live-Cloud Drill (<= $50.00 / mo)"]
    D1["WIF OIDC Ephemeral Dev Drill (ENABLE_WIF_DEPLOY = true)"]
    D2["Scoped Teardown (app=hybrid-stock-omnichannel-suite)"]
  end

  subgraph prod_tier ["Modeled Production Footprint ($21,420 / mo)"]
    P1["On-Premises Risk Core ($2,400, ASN 65000)"]
    P2["GCP Core & 4-Pool GKE ($14,200, ASN 65010)"]
    P3["Atlas PSC ($720) + Backbone ($1,950) + AWS Edge/WORM ($2,150)"]
  end

  offline_tier ~~~ drill_tier
  drill_tier ~~~ prod_tier
  L1 --> |"Shared Contract & IaC Truth"| D1
  D1 --> |"Same Terraform & K8s Manifests"| P2
```

## Resource, CIDR, ASN & Retention Parity Matrix

| Resource Domain | Exact Parameter / Value | Source File |
|---|---|---|
| **On-Premises Network** | `10.106.0.0/16`, `ASN 65000`, BFD `300 ms` x `3` | `infra/onprem/frr.conf`, `infra/gcp/ncc_network.tf` |
| **GCP Primary Network** | `10.16.0.0/16`, `ASN 65010` (Nodes `10.16.0.0/20`, Pods `10.16.64.0/18`, Services `10.16.128.0/20`) | `infra/gcp/ncc_network.tf`, `infra/gcp/gke_4pools.tf` |
| **MongoDB Atlas PSC** | `10.16.200.0/24`, `M30` cluster in `US_CENTRAL_1`, `0` public hops | `infra/atlas/variables.tf`, `infra/atlas/atlas_cluster.tf` |
| **AWS Edge Networks** | `10.26.0.0/16` (`us-east-1`), `10.27.0.0/16` (`us-west-2`), `ASN 65020` | `infra/aws/global_accelerator.tf`, `infra/aws/tgw_vpn.tf` |
| **GKE 4 Isolated Pools** | `ws-web`, `grpc-desktop`, `mobile-delta`, `system-auth` (`NO_SCHEDULE` taints) | `infra/gcp/gke_4pools.tf`, `k8s/nodepools/*.yaml` |
| **Cloud Spanner Ledger** | `config = "nam6"`, `deletion_protection` enabled (`prod`), `0 bytes` UI layout | `infra/gcp/spanner_ledger.tf`, `infra/gcp/migrations/001_init_order_ledger.sql` |
| **WORM Compliance Vault** | S3 Object Lock `COMPLIANCE`, `7 years` (`84 months`), CRR + delete-deny | `infra/aws/worm_vault.tf` |
| **BigQuery Hot Replay** | `US` multi-region, `90 days` (`7776000000 ms`) partition expiration | `infra/gcp/bigquery_replay.tf` |
| **Ephemeral Session TTL** | `30 days` (`2592000` seconds) in DynamoDB Global & ElastiCache; `30-day` CloudFront cache TTL | `infra/aws/worm_vault.tf`, `infra/aws/signed_updates_cdn.tf` |
| **Gateway Queue Bound** | `MAX_QUEUE_DEPTH = 10,000` (`429 ERR_BACKPRESSURE_SHED` on overflow) | `app/desktop-grpc-gw/src/backpressure.rs` |
| **Local-Sim SLO Targets** | `500` clients, `>= 50` orders/s, `p99 <= 250 ms`, `>= 70%` delta reduction, `<= 5%` burst delta, `0` missed fills | `local-sim/sim_harness.py` |

## Operator Lifecycle & Teardown CLI Twins

- **Preview Scoped Teardown / Budget Cap (Bash — Multi-Line)**:
```bash
bash scripts/lifecycle.sh \
  preview \
  --env dev \
  --dry-run \
  --json
```

- **Preview Scoped Teardown / Budget Cap (Bash — Single-Line)**:
```bash
bash scripts/lifecycle.sh preview --env dev --dry-run --json
```

- **Dry-Run Scoped Teardown (Bash / PowerShell 5.1 / Make)**:
```bash
make teardown
bash scripts/teardown.sh --env dev --dry-run
powershell.exe -NoProfile -File scripts/teardown.ps1 --env dev --dry-run
```

- **Preview Scoped Teardown / Budget Cap (PowerShell 5.1 — Single-Line)**:
```powershell
powershell.exe -NoProfile -File scripts/lifecycle.ps1 preview --env dev --dry-run --json
```

See also [Verification Scope & Test Evidence](verification-evidence.md), [RB-003](../runbooks/RB-003-offline-ci-and-live-drill-teardown.md), and [Root README](../../README.md).
