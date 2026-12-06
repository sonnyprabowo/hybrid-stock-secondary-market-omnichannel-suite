# Hybrid Stock Secondary Market Omnichannel Suite

[![CI](https://github.com/sonnyprabowo/hybrid-stock-secondary-market-omnichannel-suite/actions/workflows/ci-lint-security.yml/badge.svg)](https://github.com/sonnyprabowo/hybrid-stock-secondary-market-omnichannel-suite/actions/workflows/ci-lint-security.yml) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Reference architecture and offline verification suite for omnichannel secondary-market stock trading across **Web** (`WSS + Idempotent REST`), **Desktop** (`gRPC/Protobuf` + Ed25519 signed auto-updates), and **Mobile** (`Delta-WS + ResumeFromSeq` + Firebase App Check). Built on four isolated GKE workload pools, a strongly consistent Cloud Spanner (`nam6`) order ledger with `0 bytes` of UI layout state, MongoDB Atlas over GCP Private Service Connect (`10.16.200.0/24`), AWS Global Accelerator Anycast failover (`< 30 s` RTO), an air-gapped On-Premises Rust FIX 4.4 risk sequencer (`< 5 s` fail-closed breaker), and a `7-year` (`84-month`) S3 Object Lock `COMPLIANCE` WORM archive using synthetic tickers (`ACME`, `NOVA`, `GLOB`, `VRTX-SIM`) and RFC 2606 domains (`trade.example.com`, `grpc.example.com`, `updates.example.com`).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.svg">
  <img alt="Hybrid Stock Secondary Market Omnichannel Suite architecture -- Web SPA, Mobile App, Desktop Terminal, AWS Global Accelerator Anycast, 4-Pool GKE, Cloud Spanner nam6, MongoDB Atlas PSC, S3 Object Lock WORM, and On-Premises Rust FIX 4.4 Risk Core" src="docs/assets/architecture-light.svg" width="100%">
</picture>

## Problem & Architecture

Omnichannel trading platforms face conflicting wire, state, and compliance constraints: cellular mobile clients drop connections and burn bandwidth on full order-book snapshots, desktop terminals hold long-lived TCP streams that ignore DNS TTLs during regional outages, and mixing mutable UI presets with financial fills risks ledger contention.

This suite separates traffic and storage across five planes:
- **Omnichannel Gateways on 4-Pool GKE (`10.16.0.0/16`, `ASN 65010`)**: Isolated pools (`ws-web`, `grpc-desktop`, `mobile-delta`, `system-auth`) enforce default-deny network policies, `10,000` max queue depth (`429` backpressure), and `ResumeFromSeq` replay with `0` missed fills.
- **Authoritative Ledger & Private UI Store**: Cloud Spanner (`nam6`) persists immutable orders and fills (`0 bytes` UI layout state), while MongoDB Atlas (`M30`, `US_CENTRAL_1`) stores workspace presets over GCP PSC (`10.16.200.0/24`, `0` public hops).
- **Edge Anycast, Risk Sequencer & WORM Audit**: AWS Global Accelerator (`10.26.0.0/16`, `10.27.0.0/16`, `ASN 65020`) shifts desktop traffic in `< 30 s`, On-Premises Rust FIX 4.4 (`10.106.0.0/16`, `ASN 65000`) trips fail-closed in `< 5 s`, and S3 Object Lock `COMPLIANCE` retains audit envelopes for `7-year` (`84-month`) intervals.

## Verification Scope

| Tier | Status | Evidence & Scope |
|---|---|---|
| `Offline CI ($0/mo)` | Verified | Unit/contract tests, hygiene scan (`scripts/check_repo_hygiene.py`), OpenTofu/Kustomize validation, unified runner (`scripts/verify_repo.py`); see [docs/proof/verification-evidence.md](docs/proof/verification-evidence.md) |
| `Local Lab ($0/mo)` | Verified (Simulator) | In-process protocol simulator (`scripts/run_local_sim.py`: `500` clients, `>= 50` orders/s, `p99 <= 250 ms`, `>= 70%` delta reduction, `<= 5%` burst delta, `0` missed fills); optional `local-sim/docker-compose.yml` & `kind` |
| `Live Cloud Drill (Optional, <= $50/mo cap)` | Manual (`workflow_dispatch`) | Keyless OIDC WIF ephemeral `dev` drill via `.github/workflows/cd-oidc-wif-deploy.yml` (`ENABLE_WIF_DEPLOY`), `$10 / $25 / $50` budget alerts, scoped teardown (`app=hybrid-stock-omnichannel-suite`) |

## Quickstart

Needs Python 3.11+, GNU make (Git Bash or WSL on Windows), and optional `tofu`, `cargo`, `go`, `node`, or Docker.

```bash
make verify                                                              # unified offline suite (--quick mode; unittest, hygiene, local sim)
python -B -X utf8 scripts/verify_repo.py --json                          # JSON verification summary
python -B -X utf8 scripts/run_local_sim.py --mode full --json            # 500-client protocol & queue simulator
python -B -X utf8 scripts/check_repo_hygiene.py --root . --json          # secret, local path, and ticker hygiene scan
bash scripts/lifecycle.sh preview --env dev --dry-run --json             # dry-run lifecycle preview (or scripts/lifecycle.ps1)
```

Multi-line cross-OS teardown preview (Bash / PowerShell 5.1):
```bash
bash scripts/lifecycle.sh \
  destroy \
  --env dev \
  --dry-run
```
```powershell
powershell.exe -NoProfile -File scripts/lifecycle.ps1 `
  destroy `
  --env dev `
  --dry-run
```

## Cost Model & Teardown Guardrails

- **Offline CI & Local Simulator**: `$0.00 / mo` across GitHub Actions `ubuntu-latest` and local runs.
- **Live Cloud Drill Cap**: `<= $50.00 / mo` hard ceiling (`BudgetCapUsd = 50`) with `$10 / $25 / $50` billing alerts and `app=hybrid-stock-omnichannel-suite` resource scoping.
- **Teardown Command**: `bash scripts/teardown.sh --env dev --dry-run` (or `powershell.exe -NoProfile -File scripts/teardown.ps1 --env dev --dry-run` / `make teardown`).

| Plane | Resource Anchors | Modeled Steady-State |
|---|---|---:|
| On-Premises Risk Core | `10.106.0.0/16`, `ASN 65000`, Rust FIX 4.4 / HSM PKCS#11, `< 5 s` breaker, FRR BGP+BFD | `$2,400 / mo` |
| GCP Core & 4-Pool GKE | `10.16.0.0/16`, `ASN 65010`, `ws-web`, `grpc-desktop`, `mobile-delta`, `system-auth`, Spanner `nam6` (`deletion_protection`), BigQuery `90`d, `10,000` queue cap | `$14,200 / mo` |
| MongoDB Atlas via PSC | `10.16.200.0/24`, `M30` in `US_CENTRAL_1`, `0` public hops | `$720 / mo` |
| Hybrid Backbone | Dual HA VPN (`BGP + BFD`) / Dedicated Interconnect + Direct Connect | `$1,950 / mo` |
| AWS Edge & WORM Vault | `10.26.0.0/16`, `10.27.0.0/16`, `ASN 65020`, Global Accelerator (`< 30 s`), CloudFront Ed25519 (`30-day` cache TTL), `7-year` (`84-month`) S3 `COMPLIANCE` WORM | `$2,150 / mo` |
| **Modeled Production TCO** | **Sum across all 5 planes (2026-12-03 baseline)** | **`$21,420 / mo`** |

## Architecture & Implementation Notes

- **Stdlib RFC 8032 Ed25519 Verification**: `tests/test_signed_updater.py` implements RFC 8032 / SHA-512 Ed25519 signature checks using Python's standard library, ensuring identical tamper-rejection behavior across Windows, Linux, and macOS without native crypto wheel dependencies.
- **Non-Root Prometheus `tmpfs` under PSS `restricted`**: `k8s/observability/` pins Prometheus to `uid=65534` (`gid=65534`) with `mode=0755` memory-backed `tmpfs` mounts and strips `curl`/`wget` and high-cardinality PII labels so TSDB writes succeed under restricted Pod Security Standards.
- **Strict Ledger Isolation (`0 bytes` UI State)**: Cloud Spanner (`nam6`) stores only transactional order and fill records keyed by `(account_id, account_seq_id)`, while desktop chart presets (`<= 256 KiB`, `30-day` TTL) stay isolated in MongoDB Atlas over GCP PSC (`10.16.200.0/24`).
- **Accessible Dark/Light Topology SVGs**: `docs/assets/architecture-{light,dark}.svg` provide self-contained theme-adaptive diagrams (`role="img"`, `<title>`, `<desc>`, zero external assets) alongside Mermaid flowcharts in ADRs and runbooks.

## Known Limits

- **Deferred Live-Cloud Drill**: Live AWS Global Accelerator Anycast failover (`< 30 s`), multi-cloud BGP+BFD convergence, Cloud Spanner `nam6` quorum writes, and S3 Object Lock API calls have not been executed against live cloud accounts and remain gated behind `ENABLE_WIF_DEPLOY` and the `<= $50/mo` drill cap.
- **Optional Local Runtimes**: Native `cargo test` checks across the three Rust crates and containerized `promtool`/`actionlint` checks depend on local `cargo`/`rustc` or a running Docker daemon and skip gracefully when unavailable.
- **Reference Client Templates**: `app/clients/` (`Web` TS/React, `Desktop` Electron/Rust, `Mobile` Kotlin/Swift manifests) provides lightweight UI and accessibility reference templates rather than compiled Electron, Android, or iOS binaries.
- **Simulator vs. Compose Stack**: `scripts/run_local_sim.py` is an in-process protocol and queue-backpressure simulator separate from the multi-container `local-sim/docker-compose.yml` stack.

## Repository Layout

```text
hybrid-stock-secondary-market-omnichannel-suite/
├── .github/workflows/                 # Keyless OIDC WIF CI/CD workflows (SHA-pinned actions, ENABLE_WIF_DEPLOY)
├── app/                               # Protobuf contracts, Rust/Go gateways, Rust FIX 4.4 risk sequencer, client templates
├── infra/{aws,gcp,atlas,onprem}/      # OpenTofu/Terraform modules + FRR BGP+BFD / nftables configs
├── k8s/{nodepools,policies,observability}/ # 4 isolated pools, default-deny NetworkPolicies, PSS restricted observability
├── local-sim/                         # Compose + kind + Spanner Emulator + MongoDB + Valkey + LocalStack + FRR
├── scripts/                           # verify_repo.py, check_repo_hygiene.py, run_local_sim.py, lifecycle/teardown.{sh,ps1}
├── tests/                             # Offline unittest suites for contracts, IaC, RBAC, WORM, Ed25519, and parity
├── docs/{adr,assets,proof,runbooks}/  # ADRs, Dark/Light architecture SVGs, proof evidence, cost model, and runbooks
├── Makefile                           # Standardized fmt, lint, test, hygiene, verify, sim, plan, deploy, teardown targets
├── SECURITY.md                        # Vulnerability disclosure and security policy
└── LICENSE                            # Apache License 2.0
```

## Documentation

- **Verification & FinOps**: [Verification Scope & Test Evidence](docs/proof/verification-evidence.md) · [Cost, Budget & Resource Parity](docs/proof/cost-and-resource-parity.md) · [TCO Cost Model (CSV)](docs/tco-cost-model.csv)
- **ADRs**: [ADR-001: Wire Protocol Tiering](docs/adr/ADR-001-protocol-tiering-grpc-vs-delta-ws.md) · [ADR-002: Atlas via GCP PSC](docs/adr/ADR-002-mongodb-atlas-gcp-psc-vs-vpc-peering.md) · [ADR-003: Global Accelerator Anycast](docs/adr/ADR-003-aws-global-accelerator-anycast-vs-dns-failover.md) · [ADR-004: Monotonic Seq & Spanner Replay](docs/adr/ADR-004-monotonic-seq-spanner-gap-replay.md)
- **Runbooks**: [RB-001: Risk Breaker & MFA Reset](docs/runbooks/RB-001-risk-breaker-halt-and-mfa-reset.md) · [RB-002: Anycast Failover & Degraded Modes](docs/runbooks/RB-002-anycast-failover-and-psc-degraded-mode.md) · [RB-003: Offline CI & Drill Teardown](docs/runbooks/RB-003-offline-ci-and-live-drill-teardown.md)
- **Policies**: [SECURITY.md](SECURITY.md) · [LICENSE](LICENSE)
