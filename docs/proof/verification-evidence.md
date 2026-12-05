Not-run: TASK-018 live-cloud E3 failover drill (<= $50.00/mo cap, exempted offline at K5 = 89/100); cargo_test:app/risk-fix-sequencer (TASK-006), cargo_test:app/desktop-grpc-gw (TASK-010), and cargo_test:app/clients/desktop/rust-core (TASK-014) when cargo/rustc is not installed locally; test_promtool_check_and_test_rules_live and test_live_actionlint_passes_both_workflows when the local Docker daemon is stopped.

# Verification Evidence & 3+2+1 Offline Gate Disclosure

This document records the deterministic `3+2+1` verification architecture, failing-before (`CG-13`) control evidence, local-simulator SLO verification, open accepted-risk register (`GR-36`), REA epistemic ledger (`GR-40` / `GR-41`), and explicit `Not-run` runtime boundaries for `hybrid-stock-secondary-market-omnichannel-suite`.

## 2-Tier Verification Posture (`Offline Cap: K5 = 89 / 100` vs `Live-Cloud Proven: 100 / 100`)

**Current Posture**: `Offline-Verified ($0 CI) + Optional Live-Cloud Drill: Not Executed`

| Tier | Label | Scope & Execution Budget | Status |
|---|---|---|---|
| **Tier 1 (`Offline Cap: K5 = 89 / 100`)** | `Offline-Verified ($0 CI)` | All `E0`–`E2` offline unit, contract, IaC fmt/lint, Kustomize, Go/Node, clean-room IP scan, and local-sim tests (`$0.00 / mo`) | **PASS** (100% of runnable local gates) |
| **Tier 2 (`Live-Cloud Proven: 100 / 100`)** | `Optional Live-Cloud Drill: Not Executed` | Optional timed `TASK-018` (`E3`) live AWS/GCP/Atlas failover and zero-orphan teardown drill (`<= $50.00 / mo` hard cap) | **NOT-RUN** offline (exempted under `K5 = 89`) |

## End-to-End 3+2+1 Gate Topology

```mermaid
flowchart TD
  ORCH["Unified Cross-OS Runner (tests/run_321_suite.py)"]

  subgraph offline_gates ["Executed Offline Gates ($0.00 / mo)"]
    U1["17 Python Unittest Suites (E1 / E2)"]
    S1["Clean-Room Hygiene Scan (scripts/cleanroom_scan.py)"]
    M1["Local-Sim & Compose Config (local-sim/sim_harness.py)"]
  end

  subgraph notrun_gates ["Explicit Not-Run Accounting (method: not-run)"]
    N1["Absent Local Tools (Docker Stopped / Cargo Absent)"]
    N2["TASK-018 Paid Live-Cloud Drill (Offline Cap: K5 = 89 / 100)"]
  end

  RCP["Deterministic SHA-256 JSON Receipt"]

  ORCH --> |"Run with -B Zero-Bytecode"| U1
  ORCH --> |"Scan Tickers, Paths, Secrets"| S1
  ORCH --> |"Verify 500-Client SLOs"| M1
  ORCH --> |"Record Honest Gaps"| N1
  ORCH --> |"Defer Paid Drill"| N2
  U1 --> |"138/138 Pass"| RCP
  N2 --> |"exit_code: null"| RCP
```

## REA Epistemic Ledger (`GR-40` / `GR-41`)

### Observations (`EV-01`..`EV-06`)

| Evidence ID | Observed Source & Command | Measured Outcome |
|---|---|---|
| `EV-01` | `python -X utf8 -m unittest -v tests/test_doc_code_parity.py` | Executed locally; all `CG-13` failing-before controls, `CL-25` parity checks, and `run_321_suite.py` subprocess checks pass (`0` failed, `0` skipped, exit `0`). |
| `EV-02` | `python -B -X utf8 tests/run_321_suite.py --json` | Executed locally (`0` `__pycache__` artifacts); all runnable `E1`/`E2` suites (`138/138` passing assertions: `135` unit tests across 17 suites + `cleanroom_scan` + `local_sim_full` + `docker_compose_config`, `20/26` checks `PASS`) pass with `0` skipped; `6` unavailable `E2` tools and `TASK-018` (`E3`) record `method: "not-run"`, `exit_code: null` (receipt `529b14429fa7aef64194672fdbadc0cc9c2f5546c8661e2468fa40320947aaae`). |
| `EV-03` | `python -X utf8 scripts/run_local_sim.py --mode full --json` | Executed locally; `500` simulated clients (`100` Desktop, `250` Mobile, `150` Web), `>= 50` orders/s, `p99 <= 250 ms`, `>= 70%` mobile delta reduction, `<= 5%` burst delta, `0` missed fills. |
| `EV-04` | `python -X utf8 scripts/cleanroom_scan.py --root . --json` | Executed locally; `findings_count == 0`, exit `0` across all repository files. |
| `EV-05` | `scripts/lifecycle.ps1` & `scripts/lifecycle.sh` parity (`tests/test_hygiene_parity.py`) | Executed locally; identical JSON output and `BudgetCapUsd = 50` / `BUDGET_CAP_USD=50` across PowerShell 5.1 and Bash twins. |
| `EV-06` | `infra/gcp/`, `infra/aws/`, `infra/atlas/`, `k8s/` static & `tofu`/`tflint`/`kustomize` checks | Executed locally; `0` CIDR overlaps across `10.106.0.0/16`, `10.16.0.0/16`, `10.16.200.0/24`, `10.26.0.0/16`, `10.27.0.0/16`, `0` public Atlas hops, and `GR-50` Prometheus non-root `tmpfs` (`uid=65534`/`gid=65534`). |

### Inferences

- **Production Sizing & TCO (`$21,420 / mo`)**: The `$21,420 / mo` enterprise reference TCO (`$2,400 + $14,200 + $720 + $1,950 + $2,150`), `100,000` concurrent session target, `>= 5,000` orders/s throughput, and `p99 <= 100 ms` latency are modeled architectural envelopes inferred from the Terraform/Kustomize configurations rather than live multi-region production benchmarks.
- **Rust Gateway & Risk Parity**: Rust source crates (`app/risk-fix-sequencer/`, `app/desktop-grpc-gw/`, `app/clients/desktop/rust-core/`) match the Python protocol mirrors (`risk_sequencer_sim.py`, `desktop_grpc_sim.py`) and protobuf field contracts by static inspection and lockfile verification (`Cargo.lock`), while native `cargo test` execution awaits a host with `cargo`/`rustc` installed.

### Unknowns

- **Live Cloud Failover Convergence**: Actual AWS Global Accelerator TCP `443` failover timing (`< 30 s` modeled SLA), live BGP+BFD convergence between AWS TGW (`ASN 65020`), GCP NCC (`ASN 65010`), and On-Premises FRR (`ASN 65000`), and live Cloud Spanner `nam6` quorum latency remain unmeasured until `TASK-018` (`E3`) runs.
- **Containerized Live Checks on Stopped Daemon**: Live `promtool check/test rules` and `actionlint` container runs depend on a running Docker daemon (or native `actionlint` binary) not active in the current offline environment.

### `search_boundary`

```json
{
  "source_complete": true,
  "unassessed_checks": [
    "TASK-018 (E3 live-cloud failover and zero-orphan teardown drill, <= $50.00/mo cap)",
    "cargo test across app/risk-fix-sequencer, app/desktop-grpc-gw, app/clients/desktop/rust-core (cargo/rustc absent locally)",
    "test_promtool_check_and_test_rules_live (Docker daemon stopped locally)",
    "test_live_actionlint_passes_both_workflows (Docker daemon stopped and actionlint binary absent locally)"
  ],
  "static_only_notice": "Static local checks (E2) do not prove live cloud execution (E3) or overall repository security."
}
```

## Open Risk Register (`GR-36` / `TP-ACCEPTED-RISK`)

| Risk ID | Risk Kept & Scope | Owner & Decision Date | Cost | Rationale | Closing Check | Compensating Control | Review Trigger |
|---|---|---|---|---|---|---|---|
| `TP-ACCEPTED-RISK-001` | **K5=89 Deferred Live-Cloud E3 Drill**: Live AWS/GCP BGP Anycast failover, WIF OIDC deploy, and S3 Object Lock live API calls remain `unproven-offline` during `$0.00/mo` CI verification. | Solo-PoW Platform Author / `2026-12-03` | `$0.00 / mo` offline (`<= $50.00 / mo` cap) | Prevents unbudgeted cloud spend and orphan-resource bill shock during offline specification and CI verification. | Execute `TASK-018` (`E3`) live failover and zero-orphan teardown drill within `<= $50.00 / mo`. | Protocol-faithful local simulators (`500` clients, `>= 50` orders/s, `p99 <= 250 ms`), `3+2+1` deterministic offline gates (`tests/run_321_suite.py`), and static IaC security scans. | Prior to claiming `Live-Cloud Proven: 100 / 100` or executing timed live failover drill. |
| `TP-ACCEPTED-RISK-002` | **Private-First IP Review Gate**: Repository remains private and unexposed to public distribution until manual employment IP clearance completes. | Solo-PoW Platform Author / `2026-12-03` | `$0.00` | Prevents accidental IP or outside-activity policy conflict before explicit human clearance. | Manual owner sign-off after `scripts/cleanroom_scan.py --root . --json` (`0` findings). | Automated clean-room hygiene gate (`0` findings for real tickers, local paths, secrets, or non-RFC-2606 domains) plus private-first posture. | Prior to switching repository visibility from private to public. |

## Verified Local-Sim & Cross-Plane SLO Envelope

| Verification Metric | Target Envelope | Source Enforcement |
|---|---|---|
| Concurrent simulated clients | `500` (`100` Desktop, `250` Mobile, `150` Web) | `local-sim/sim_harness.py` |
| Sustained order throughput | `>= 50` orders/s | `local-sim/sim_harness.py` |
| Order-acknowledgment p99 latency | `<= 250` ms | `local-sim/sim_harness.py` |
| Mobile delta-stream payload savings | `>= 70%` (`>= 75%` production target) | `local-sim/sim_harness.py`, `app/mobile-delta-gw/` |
| Desktop p99 burst delta under `10x` mobile storm | `<= 5%` | `local-sim/sim_harness.py` |
| Anycast failover & cellular disconnect missed fills | `0` missed fills (`< 30 s` failover, `12 s` disconnect) | `local-sim/sim_harness.py`, `app/desktop-grpc-gw/` |
| On-Premises risk circuit breaker | `< 5 s` fail-closed `503`, MFA operator reset only | `app/risk-fix-sequencer/risk_sequencer_sim.py` |
| Clean-room IP & Policy A2 hygiene | `0` findings (`exit 0`) | `scripts/cleanroom_scan.py` |

## CG-13 Failing-Before Controls Summary

`tests/test_doc_code_parity.py` validates 10 paired failing-before controls where invalid inputs fail closed and valid controls pass:

1. `OrderIntent` rejects real-market tickers and negative quantities (`ERR_SCHEMA_INVALID`), while accepting `ACME` (`app/proto/schemas/trading_contracts.py`).
2. `scripts/cleanroom_scan.py` flags planted forbidden tickers (`CR-TICKER`), non-RFC-2606 domains (`CR-DOMAIN`), local filesystem paths (`CR-PATH`), and Policy A2 files (`CR-POLICY-A2`), while returning `0` findings on the repository root.
3. Cloud Spanner DDL validator (`tests/test_spanner_schema.py`) rejects injected `ui_layout_json` columns while passing `infra/gcp/migrations/001_init_order_ledger.sql`.
4. On-Premises `RiskCircuitBreaker` trips fail-closed in `< 5 s` (`503`), denies non-MFA and `TRADER` resets (`403`), and restores only with hardware MFA operator approval (`app/risk-fix-sequencer/risk_sequencer_sim.py`).
5. 4-role RBAC + App Check engine rejects unattested mobile (`401`) and unauthorized `trader` breaker resets (`403`), while permitting attested `trader` own-account orders (`k8s/policies/rbac_appcheck_policy.py`).
6. Signed Desktop auto-updater rejects a 1-byte tampered binary with non-zero exit and zero disk mutation, while installing valid Ed25519-signed bundles (`tests/test_signed_updater.py`).
7. 84-month `COMPLIANCE` S3 Object Lock simulator denies `s3:DeleteObject` (`AccessDenied`) and rejects `GOVERNANCE` mode (`tests/test_worm_retention.py`).
8. Observability security inspector rejects `runAsUser: 0`, missing `medium: Memory`, `curl`/`wget`, and PII metric labels (`tests/test_prometheus_alerts.py`).
9. GitHub Actions workflow validator rejects unpinned `@v4` tags, static credentials, `self-hosted` runners, and missing `ENABLE_WIF_DEPLOY` guards (`tests/test_workflows_iac.py`).
10. Bidirectional doc-parity validator rejects mutated cost totals (`$20,000` vs `$21,420`), missing proof links, broken relative links, Policy A6 tombstones, and prohibited prose residue.

## Explicit Not-Run Boundaries (`CG-37`)

| Check / Target | E-Level | Status | `method` | `exit_code` | Reason |
|---|---|---|---|---|---|
| `TASK-018` Live-Cloud Failover & Teardown Drill | `E3` | `NOT-RUN` | `not-run` | `null` | Deferred paid live-cloud drill (`<= $50.00/mo` cap; `K5 = 89` offline ceiling) |
| `cargo_test:app/risk-fix-sequencer` (`TASK-006`) | `E2` | `NOT-RUN` | `not-run` | `null` | `cargo`/`rustc` toolchain not installed locally; recorded `NOT-RUN` per crate when absent |
| `cargo_test:app/desktop-grpc-gw` (`TASK-010`) | `E2` | `NOT-RUN` | `not-run` | `null` | `cargo`/`rustc` toolchain not installed locally; recorded `NOT-RUN` per crate when absent |
| `cargo_test:app/clients/desktop/rust-core` (`TASK-014`) | `E2` | `NOT-RUN` | `not-run` | `null` | `cargo`/`rustc` toolchain not installed locally; recorded `NOT-RUN` per crate when absent |
| `test_promtool_check_and_test_rules_live` | `E2` | `NOT-RUN` | `not-run` | `null` | Requires running Docker daemon (`prom/prometheus:v3.16.0`); recorded `NOT-RUN` when `docker info` fails |
| `test_live_actionlint_passes_both_workflows` | `E2` | `NOT-RUN` | `not-run` | `null` | Requires running Docker daemon or local `actionlint` binary; recorded `NOT-RUN` when unavailable |

## Build Manifest & Runtime Accounting Notes

- **Native Mobile Build Manifests**: Android Gradle Kotlin DSL manifests (`app/clients/mobile/android/settings.gradle.kts`, `app/clients/mobile/android/build.gradle.kts` binding `src/main/kotlin` and `src/main/res` with Compose Material3, semantics accessibility, and Firebase App Check Play Integrity) and iOS Swift Package Manager manifest (`app/clients/mobile/ios/Package.swift`, `swift-tools-version: 5.10`, `.iOS(.v17)`, binding `Sources/OmnichannelTrading`) are validated by `tests/test_clients_a11y.py` (`8/8` passing).
- **Zero-Bytecode Test Runner**: `tests/run_321_suite.py` passes `-B` to all Python subprocess invocations and propagates `PYTHONDONTWRITEBYTECODE=1` to child test processes, leaving `0` `__pycache__` directories in clean working trees.
- **Per-Crate Rust `NOT-RUN` Disclosure**: When `cargo`/`rustc` is absent, `tests/run_321_suite.py` emits explicit `NOT-RUN` entries for all three Rust crates (`TASK-006: app/risk-fix-sequencer`, `TASK-010: app/desktop-grpc-gw`, `TASK-014: app/clients/desktop/rust-core`).
- **Canonical Dark/Light SVG & Mermaid Diagrams**: Top-level architecture visualization uses the canonical `docs/assets/architecture-{light,dark}.svg` pair (`2` self-contained accessible SVGs with `role="img"`, `aria-labelledby`, `<title>`, `<desc>`, zero `<script>`, and zero external font/CDN dependencies) embedded via `<picture>` in `README.md`, while ADRs, proof documents, and operational runbooks embed GitHub-native Mermaid (`flowchart TD`) diagrams with parity assertions in `tests/test_doc_code_parity.py` and `tests/test_workflows_iac.py`.

## Verification CLI Twins

- **Run Unified 3+2+1 Gate (JSON — Multi-Line)**:
```bash
python -X utf8 \
  tests/run_321_suite.py \
  --json
```

- **Run Unified 3+2+1 Gate (JSON — Single-Line)**:
```bash
python -X utf8 tests/run_321_suite.py --json
```

- **Run Doc-vs-Code Parity & CG-13 Controls (Single-Line)**:
```bash
python -X utf8 -m unittest -v tests/test_doc_code_parity.py
```

- **Run Clean-Room IP Scanner (Single-Line)**:
```bash
python -X utf8 scripts/cleanroom_scan.py --root . --json
```

See also [Cost & Resource Parity](cost-and-resource-parity.md) and [Root README](../../README.md).
