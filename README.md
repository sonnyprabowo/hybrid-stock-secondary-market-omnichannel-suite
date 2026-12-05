# Hybrid Stock Secondary Market Omnichannel Suite

`Offline Cap: K5 = 89 / 100` | `Live-Cloud Proven: 100 / 100` | `Live Drill Cap: <= $50.00/mo` | `Offline CI: $0.00/mo` | `Modeled Prod TCO: $21,420/mo` | `Change Requests: 0 post-seal CRs` | `License: Apache-2.0`

Clean-room reference architecture and `$0` runnable verification suite for omnichannel secondary-market stock trading across **Web** (`WSS + Idempotent REST`), **Desktop** (`gRPC/Protobuf` + Ed25519 signed auto-updates), and **Mobile** (`Delta-WS + ResumeFromSeq` + Firebase App Check). Built on four isolated GKE workload pools, a strongly consistent Cloud Spanner (`nam6`) order ledger with `0 bytes` of UI layout state, MongoDB Atlas over GCP Private Service Connect (`10.16.200.0/24`), AWS Global Accelerator Anycast failover (`< 30 s` RTO), an air-gapped On-Premises Rust FIX 4.4 risk sequencer (`< 5 s` fail-closed breaker), and a `7-year` (`84-month`) S3 Object Lock `COMPLIANCE` WORM archive using synthetic tickers (`ACME`, `NOVA`, `GLOB`, `VRTX-SIM`) and RFC 2606 domains (`trade.example.com`, `grpc.example.com`, `updates.example.com`).

## End-to-End 5-Plane Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.svg">
  <img alt="Hybrid Stock Secondary Market Omnichannel Suite architecture -- Web SPA, Mobile App, Desktop Terminal, AWS Global Accelerator Anycast, 4-Pool GKE, Cloud Spanner nam6, MongoDB Atlas PSC, S3 Object Lock WORM, and On-Premises Rust FIX 4.4 Risk Core" src="docs/assets/architecture-light.svg" width="100%">
</picture>

## 15-Second Quickstart

Run the unified cross-OS `3+2+1` offline gate, local simulator (`500` clients, `>= 50` orders/s, `p99 <= 250 ms`), clean-room IP hygiene scanner, and scoped teardown dry-run with zero cloud spend:

- **Single-Line Verification & Teardown Commands**:
```bash
python -X utf8 tests/run_321_suite.py --json
python -X utf8 scripts/run_local_sim.py --mode full --json
python -X utf8 scripts/cleanroom_scan.py --root . --json
bash scripts/lifecycle.sh destroy --env dev --dry-run
powershell.exe -NoProfile -File scripts/lifecycle.ps1 destroy --env dev --dry-run
```

- **Multi-Line Cross-OS Lifecycle Preview & Teardown (Bash / PowerShell 5.1)**:
```bash
bash scripts/lifecycle.sh \
  preview \
  --env dev \
  --dry-run \
  --json
```
```powershell
powershell.exe -NoProfile -File scripts/lifecycle.ps1 `
  preview `
  --env dev `
  --dry-run `
  --json
```

## Verification Tiering (`Offline Cap: K5 = 89 / 100` vs `Live-Cloud Proven: 100 / 100`)

**Status**: `Offline-Verified ($0 CI) + Optional Live-Cloud Drill: Not Executed` (`Change Requests: 0 post-seal CRs`).

- **Tier 1 (`Offline Cap: K5 = 89 / 100`)**: `Offline-Verified ($0 CI)` — All `E0`–`E2` offline unit, contract, IaC lint, Kustomize, Go/Node, clean-room hygiene, and local-sim gates execute at `$0.00 / mo`. Any unavailable local runtime (`cargo` when absent, Docker container checks when Docker daemon is stopped) and `TASK-018` (`E3`) are explicitly reported as `NOT-RUN` (`method: "not-run"`, `exit_code: null`, `tests_skipped: 0`) on Line 1 of `tests/run_321_suite.py` and in [Verification Evidence](docs/proof/verification-evidence.md).
- **Tier 2 (`Live-Cloud Proven: 100 / 100`)**: Reached only after executing the optional timed `TASK-018` (`E3`) live-cloud failover and zero-orphan teardown drill within the `<= $50.00 / mo` hard cap.

## Cost, Budget & Resource Parity

| Plane / Verification Tier | Key Parameters & Resource Anchors | Monthly Cost / Cap |
|---|---|---:|
| **Offline CI & Local-Sim (`K5 = 89`)** | `500` clients, `>= 50` orders/s, `p99 <= 250 ms`, `>= 70%` delta reduction, `<= 5%` burst delta, `0` missed fills | `$0.00 / mo` |
| **Optional Live-Cloud Drill (`E3`)** | Ephemeral `dev` failover drill (`BudgetCapUsd = 50`), `$10/$25/$50` alerts, scoped teardown (`app=hybrid-stock-omnichannel-suite`) | `<= $50.00 / mo` |
| **On-Premises Risk Core** | `10.106.0.0/16`, `ASN 65000`, Rust FIX 4.4 / HSM PKCS#11, `< 5 s` fail-closed breaker, FRR BGP+BFD & nftables | `$2,400 / mo` |
| **GCP Core & 4-Pool GKE** | `10.16.0.0/16`, `ASN 65010`, Pools: `ws-web`, `grpc-desktop`, `mobile-delta`, `system-auth`, Spanner `nam6` (`deletion_protection`), BigQuery `90`d, `10,000` queue cap | `$14,200 / mo` |
| **MongoDB Atlas via GCP PSC** | `10.16.200.0/24`, `M30` cluster in `US_CENTRAL_1`, `0` public-internet hops | `$720 / mo` |
| **Hybrid Backbone** | Dual HA VPN (`BGP + BFD`) / Dedicated Interconnect + Direct Connect | `$1,950 / mo` |
| **AWS Edge & Compliance WORM** | `10.26.0.0/16`, `10.27.0.0/16`, `ASN 65020`, Global Accelerator (`< 30 s`), CloudFront Ed25519 updates, `7-year` (`84-month`) S3 `COMPLIANCE` WORM, `30-day` cache TTL | `$2,150 / mo` |
| **Modeled Production TCO** | `$2,400 + $14,200 + $720 + $1,950 + $2,150` | **`$21,420 / mo`** |

Pricing Basis: Google Cloud / AWS / MongoDB Atlas modeled baseline (2026-12-03); optional live-cloud drill enforces $10 / $25 / $50 budget alerts and teardown via Makefile teardown, scripts/teardown.sh, or scripts/teardown.ps1.

## Scope & Honest Limits

- **Offline Verification Boundary (`$0.00/mo`)**: All deterministic `3+2+1` unit, contract, Kustomize, IaC lint, clean-room hygiene, and local simulator checks (`500` clients, `>= 50` orders/s, `p99 <= 250 ms`) run locally at `$0.00 / mo` without cloud credentials or remote API calls.
- **Unexecuted Paid Live-Cloud Failover (`TASK-018` `E3`)**: Live AWS Global Accelerator Anycast failover, GCP/AWS/On-Premises BGP+BFD convergence, and real Cloud Spanner / S3 Object Lock API mutations are **not executed** offline and remain gated behind an explicit `<= $50.00 / mo` drill cap with scoped resource teardown.
- **Private-First GitHub Free Repository Posture (`TP-ACCEPTED-RISK-002`)**: While hosted in a private GitHub Free repository pending manual IP clearance, GitHub Pages and branch protection rules are disabled by plan constraints, and GitHub Actions workflows draw from private-repository minutes (with live OIDC WIF deployment guarded by `ENABLE_WIF_DEPLOY`).

## Open Risk Register (`GR-36` / `TP-ACCEPTED-RISK`)

| Risk ID | Risk Kept & Scope | Owner & Decision Date | Cost | Rationale | Closing Check | Compensating Control | Review Trigger |
|---|---|---|---|---|---|---|---|
| `TP-ACCEPTED-RISK-001` | **K5=89 Deferred Live-Cloud E3 Drill**: Live AWS/GCP BGP Anycast failover, WIF OIDC deploy, and S3 Object Lock live API calls remain `unproven-offline` during `$0.00/mo` CI verification. | Solo-PoW Platform Author / `2026-12-03` | `$0.00 / mo` offline (`<= $50.00 / mo` cap) | Prevents unbudgeted cloud spend and orphan-resource bill shock during offline specification and CI verification. | Execute `TASK-018` (`E3`) live failover and zero-orphan teardown drill within `<= $50.00 / mo`. | Protocol-faithful local simulators (`500` clients, `>= 50` orders/s, `p99 <= 250 ms`), `3+2+1` deterministic offline gates (`tests/run_321_suite.py`), and static IaC security scans. | Prior to claiming `Live-Cloud Proven: 100 / 100` or executing timed live failover drill. |
| `TP-ACCEPTED-RISK-002` | **Private-First IP Review Gate**: Repository remains private and unexposed to public distribution until manual employment IP clearance completes. | Solo-PoW Platform Author / `2026-12-03` | `$0.00` | Prevents accidental IP or outside-activity policy conflict before explicit human clearance. | Manual owner sign-off after `scripts/cleanroom_scan.py --root . --json` (`0` findings). | Automated clean-room hygiene gate (`0` findings for real tickers, local paths, secrets, or non-RFC-2606 domains) plus private-first posture. | Prior to switching repository visibility from private to public. |

## Repository Layout (`GR-30`)

```text
hybrid-stock-secondary-market-omnichannel-suite/
├── .github/workflows/             # Keyless OIDC WIF CI/CD workflows (40-char Action SHAs, ENABLE_WIF_DEPLOY)
├── app/
│   ├── proto/                     # Protobuf/JSON contracts (OrderIntent, ExecutionFill, ResumeFromSeq)
│   ├── desktop-grpc-gw/           # Rust gRPC/Protobuf gateway (GKE Pool 2, max_queue = 10,000)
│   ├── mobile-delta-gw/           # Go Delta-WS + ResumeFromSeq gateway (GKE Pool 3)
│   ├── web-ws-gw/                 # Go WSS + Idempotent REST gateway (GKE Pool 1)
│   ├── risk-fix-sequencer/        # Rust On-Premises FIX 4.4 / HSM PKCS#11 + < 5 s circuit breaker
│   └── clients/                   # Web SPA (TS/React), Desktop (Electron/Rust), Mobile (Kotlin/Gradle + Swift/SPM)
├── infra/{aws,gcp,atlas,onprem}/  # OpenTofu/Terraform (4-OS lockfiles) + FRR BGP+BFD / nftables
├── k8s/{nodepools,policies,observability}/ # 4 pools, default-deny NetworkPolicies, PSS restricted, GR-50 Prometheus
├── local-sim/                     # $0 Compose + kind + Spanner Emulator + MongoDB + Valkey + LocalStack + FRR
├── scripts/                       # Cross-OS .ps1 / .sh twins, teardown.{sh,ps1}, run_local_sim.py, cleanroom_scan.py
├── tests/                         # Unified run_321_suite.py + 3+2+1 parity, contract, and security suites
├── docs/{adr,assets,proof,runbooks}/   # ADRs, Dark/Light architecture SVGs, proof ledgers, and runbooks
├── Makefile                       # Standardized verify, sim, cleanroom, and scoped teardown targets
├── SECURITY.md                    # Vulnerability disclosure and clean-room security policy
└── LICENSE                        # Canonical root Apache-2.0 License
```

## Engineering Highlights & Battle Scars

- **Stdlib Ed25519 Cross-OS Portability**: `tests/test_signed_updater.py` implements RFC 8032 / SHA-512 Ed25519 signing and verification using Python's standard library rather than native C-extension crypto wheels, keeping tamper-rejection tests identical across Windows, Linux, and macOS without external build dependencies.
- **Non-Root Prometheus `tmpfs` Permissions (`GR-50`)**: `k8s/observability/` pins Prometheus containers to non-root `uid=65534,gid=65534` with explicit `mode=0755` `tmpfs` (`medium: Memory`) mounts and strips `curl`/`wget` plus high-cardinality PII labels, preventing TSDB permission failures under `restricted` Pod Security Standards.
- **Zero-Bytecode Runner Isolation (`-B`)**: `tests/run_321_suite.py` invokes all Python child subprocesses with `-B` and exports `PYTHONDONTWRITEBYTECODE=1`, preventing `__pycache__` working-tree drift across repeated offline runs.
- **Per-Crate Rust `cargo test` `NOT-RUN` Accounting**: `tests/run_321_suite.py` enumerates all three Rust crates individually (`TASK-006: app/risk-fix-sequencer`, `TASK-010: app/desktop-grpc-gw`, `TASK-014: app/clients/desktop/rust-core`) as explicit `NOT-RUN` (`method: "not-run"`, `exit_code: null`) when `cargo`/`rustc` is unavailable locally (`138/138` passing assertions across `20/26` checks, `6` `NOT-RUN`, `0` skipped).
- **Native Mobile Build Manifests**: Clean-room Android Gradle Kotlin DSL (`app/clients/mobile/android/settings.gradle.kts`, `app/clients/mobile/android/build.gradle.kts` targeting Compose Material3, semantics accessibility, and Firebase App Check Play Integrity) and iOS Swift Package Manager (`app/clients/mobile/ios/Package.swift`, `swift-tools-version: 5.10`, `.iOS(.v17)`) manifests are validated in `tests/test_clients_a11y.py` (`8/8` passing).
- **Theme-Adaptive Dark/Light SVG & GitHub-Native Mermaid Diagrams**: Self-contained `docs/assets/architecture-{light,dark}.svg` canonical topology assets with GitHub `<picture>` `prefers-color-scheme` theme switching, WCAG `role="img"`, `aria-labelledby`, `<title>`, and `<desc>` metadata, zero external font/CDN dependencies, and GitHub-native Mermaid diagrams across `docs/adr/ADR-001..004.md`, `docs/proof/*`, and `docs/runbooks/RB-001..003.md` with full parity coverage in `tests/test_doc_code_parity.py`.

## Repository Navigation & Proof Index

- **Proof & FinOps Parity**:
  - [Verification Evidence & 3+2+1 Gate Disclosure](docs/proof/verification-evidence.md)
  - [Cost, Budget & Resource Parity (`CL-25`)](docs/proof/cost-and-resource-parity.md)
- **Architecture Decision Records (`ADR-001`..`ADR-004`)**:
  - [ADR-001: Wire Protocol Tiering (`gRPC/Protobuf` vs `Delta-WS + REST`)](docs/adr/ADR-001-protocol-tiering-grpc-vs-delta-ws.md)
  - [ADR-002: MongoDB Atlas via GCP Private Service Connect vs VPC Peering](docs/adr/ADR-002-mongodb-atlas-gcp-psc-vs-vpc-peering.md)
  - [ADR-003: Desktop Failover via AWS Global Accelerator Anycast vs DNS Failover](docs/adr/ADR-003-aws-global-accelerator-anycast-vs-dns-failover.md)
  - [ADR-004: Fill Delivery via Monotonic Sequence IDs & Spanner Gap Replay](docs/adr/ADR-004-monotonic-seq-spanner-gap-replay.md)
- **Operational Runbooks (`RB-001`..`RB-003`)**:
  - [RB-001: Risk Circuit Breaker Halt (`< 5 s`) & Hardware MFA Reset](docs/runbooks/RB-001-risk-breaker-halt-and-mfa-reset.md)
  - [RB-002: Anycast Failover (`< 30 s`) & Atlas PSC / FCM / Monitoring Degraded Modes](docs/runbooks/RB-002-anycast-failover-and-psc-degraded-mode.md)
  - [RB-003: Offline CI (`$0.00/mo`) & Timed Live-Drill Scoped Teardown (`<= $50.00/mo`)](docs/runbooks/RB-003-offline-ci-and-live-drill-teardown.md)
- **Security Policy**: [SECURITY.md](SECURITY.md)
- **License**: [Apache License 2.0](LICENSE)
