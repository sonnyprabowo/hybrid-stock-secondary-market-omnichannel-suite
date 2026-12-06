# Verification Scope & Test Evidence

This document describes the offline verification suites, fail-closed security and protocol controls, local simulator SLOs, and live-cloud boundaries for `hybrid-stock-secondary-market-omnichannel-suite`.

## Verification Tiers

| Tier | Scope & Budget | Status | Evidence Anchor |
|---|---|---|---|
| **Offline CI** | Unit/contract tests, hygiene scan (`scripts/check_repo_hygiene.py`), OpenTofu/Kustomize static validation, doc-code parity (`$0.00 / mo`) | **Verified** | `scripts/verify_repo.py`, `tests/`, `.github/workflows/ci-lint-security.yml` |
| **Local Simulator** | In-process protocol & queue simulator (`500` clients, `>= 50` orders/s, `p99 <= 250 ms`, `>= 70%` delta reduction, `<= 5%` burst delta, `0` missed fills, `$0.00 / mo`) | **Verified** | `scripts/run_local_sim.py`, `local-sim/sim_harness.py` |
| **Live Cloud Drill** | Optional ephemeral `dev` failover & scoped teardown (`<= $50.00 / mo` hard cap, `$10 / $25 / $50` alerts) | **Manual (`workflow_dispatch`)** | `.github/workflows/cd-oidc-wif-deploy.yml` (`ENABLE_WIF_DEPLOY`) |

## Automated Offline Suites

```mermaid
flowchart TD
  ORCH["Unified Verification Runner (scripts/verify_repo.py)"]

  subgraph offline_checks ["Offline Verification ($0.00 / mo)"]
    U1["Python Unittest Suite (tests/)"]
    S1["Repo Hygiene Scan (scripts/check_repo_hygiene.py)"]
    M1["Local Protocol Simulator (scripts/run_local_sim.py)"]
  end

  subgraph optional_tools ["Optional Local Runtimes"]
    N1["Rust Cargo Test (When cargo/rustc Present)"]
    N2["Docker promtool & actionlint (When Daemon Running)"]
  end

  RCP["JSON & Console Verification Summary"]

  ORCH --> |"Discover & Run Unit Suites"| U1
  ORCH --> |"Scan Secrets, Local Paths, Tickers"| S1
  ORCH --> |"Verify 500-Client SLOs"| M1
  ORCH --> |"Conditional Native Crate Checks"| N1
  ORCH --> |"Skip Cleanly When Docker Stopped"| N2
  U1 --> RCP
  S1 --> RCP
  M1 --> RCP
```

### Verified Local-Sim & Cross-Plane Envelope

| Metric / Invariant | Target Envelope | Enforcement Anchor |
|---|---|---|
| Concurrent simulated clients | `500` (`100` Desktop, `250` Mobile, `150` Web) | `local-sim/sim_harness.py` |
| Sustained order throughput | `>= 50` orders/s | `local-sim/sim_harness.py` |
| Order-acknowledgment p99 latency | `<= 250` ms | `local-sim/sim_harness.py` |
| Mobile delta-stream payload reduction | `>= 70%` (`>= 75%` production target) | `local-sim/sim_harness.py`, `app/mobile-delta-gw/` |
| Desktop p99 burst delta under `10x` mobile storm | `<= 5%` | `local-sim/sim_harness.py` |
| Anycast failover & cellular disconnect missed fills | `0` missed fills (`< 30 s` failover, `12 s` disconnect) | `local-sim/sim_harness.py`, `app/desktop-grpc-gw/` |
| Gateway queue backpressure cap | `10,000` (`429 ERR_BACKPRESSURE_SHED`) | `app/desktop-grpc-gw/src/backpressure.rs` |
| On-Premises risk circuit breaker | `< 5 s` fail-closed `503`, hardware MFA operator reset only | `app/risk-fix-sequencer/risk_sequencer_sim.py` |
| Synthetic clean identifiers | Tickers `ACME`, `NOVA`, `GLOB`, `VRTX-SIM`; domains `trade.example.com`, `grpc.example.com`, `updates.example.com` | `scripts/check_repo_hygiene.py` |
| Non-overlapping network CIDRs & ASNs | `10.106.0.0/16` (`ASN 65000`), `10.16.0.0/16` (`ASN 65010`), `10.16.200.0/24` (Atlas PSC `M30`, `US_CENTRAL_1`), `10.26.0.0/16` & `10.27.0.0/16` (`ASN 65020`) | `infra/`, `tests/test_cidr_bgp.py` |

## Failure-Mode Controls

The offline test suite pairs valid control paths with explicit negative tests to ensure components fail closed:

1. **Synthetic Ticker & Schema Validation**: `OrderIntent` rejects real-market equity tickers and non-positive quantities (`ERR_SCHEMA_INVALID`), while accepting synthetic symbols (`ACME`, `NOVA`, `GLOB`, `VRTX-SIM`) in `app/proto/schemas/trading_contracts.py`.
2. **Repository Hygiene Scanner**: `scripts/check_repo_hygiene.py` detects planted real-market tickers, non-RFC-2606 domains, hardcoded workstation filesystem paths, and private key/secret patterns while returning `0` findings on the repository root.
3. **Cloud Spanner DDL Isolation**: `tests/test_spanner_schema.py` rejects injected UI state columns (`ui_layout_json`) while passing `infra/gcp/migrations/001_init_order_ledger.sql` (`nam6`, `0 bytes` UI layout state).
4. **Fail-Closed Risk Breaker**: `app/risk-fix-sequencer/risk_sequencer_sim.py` trips fail-closed in `< 5 s` (`503`), denies non-MFA and `TRADER` resets (`403`), and restores only with hardware WebAuthn/FIDO2 operator approval.
5. **4-Role RBAC & Firebase App Check**: `k8s/policies/rbac_appcheck_policy.py` rejects unattested mobile requests (`401`) and unauthorized `trader` breaker resets (`403`) while allowing attested `trader` own-account orders.
6. **Ed25519 Signed Desktop Updates**: `tests/test_signed_updater.py` uses stdlib RFC 8032 / SHA-512 verification to reject a 1-byte tampered update binary with non-zero exit and zero disk mutation while installing valid signed bundles.
7. **Immutable 7-Year (`84-month`) WORM Vault**: `tests/test_worm_retention.py` verifies `COMPLIANCE` Object Lock mode (`7-year` / `84-month` retention), denies `s3:DeleteObject` (`AccessDenied`), and rejects weaker `GOVERNANCE` mode.
8. **Non-Root Observability under PSS `restricted`**: `tests/test_prometheus_alerts.py` rejects `runAsUser: 0`, missing `medium: Memory` `tmpfs`, `curl`/`wget` tools, and PII metric labels while enforcing `uid=65534` (`gid=65534`).
9. **Workflow Pinning & WIF Guard**: `tests/test_workflows_iac.py` rejects unpinned `@v4` tags, static credentials, `self-hosted` runners, and missing `ENABLE_WIF_DEPLOY` deploy guards.
10. **Doc-Code Parity**: `tests/test_doc_code_parity.py` verifies bidirectional consistency across CIDRs, ASNs, retention intervals, `$21,420/mo` modeled prod TCO, `<= $50/mo` drill cap, and relative markdown links.

## Runtime & Live-Cloud Boundaries

- **Live Cloud Drill (`<= $50/mo` cap)**: Live AWS Global Accelerator Anycast failover (`< 30 s` SLA), BGP+BFD convergence between AWS TGW (`ASN 65020`), GCP NCC (`ASN 65010`), and On-Premises FRR (`ASN 65000`), Cloud Spanner `nam6` quorum writes, and live S3 Object Lock API mutations are **not executed** during offline CI (`$0/mo`). The `$21,420/mo` production footprint (`$2,400 + $14,200 + $720 + $1,950 + $2,150`), `100,000` concurrent session target, `>= 5,000` orders/s, and `p99 <= 100 ms` envelope are modeled sizing targets derived from Terraform and Kustomize definitions.
- **Rust Crate Compilation (`cargo test`)**: Rust crates (`app/risk-fix-sequencer/`, `app/desktop-grpc-gw/`, `app/clients/desktop/rust-core/`) align with the Python protocol mirrors and Protobuf contracts by static inspection and `Cargo.lock` verification; native `cargo test` runs only on hosts with `cargo`/`rustc` installed.
- **Docker-Dependent Rule & Workflow Lints**: `test_promtool_check_and_test_rules_live` and `test_live_actionlint_passes_both_workflows` check Docker daemon availability and skip cleanly (`self.skipTest`) when Docker is stopped offline.

## Reproducible Commands

- **Run Unified Verification Suite (Single-Line & Multi-Line)**:
```bash
python -B -X utf8 scripts/verify_repo.py --json
```
```bash
python -B -X utf8 \
  scripts/verify_repo.py \
  --json
```

- **Run Full Unittest Suite via Make / Python**:
```bash
make test
```
```bash
python -B -X utf8 -m unittest discover -s tests -v
```

- **Run Local Protocol Simulator & Hygiene Scan**:
```bash
python -B -X utf8 scripts/run_local_sim.py --mode full --json
python -B -X utf8 scripts/check_repo_hygiene.py --root . --json
```

See also [Cost, Budget & Resource Parity](cost-and-resource-parity.md) and [Root README](../../README.md).
