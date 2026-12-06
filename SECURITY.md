# Security Policy

This repository contains infrastructure-as-code definitions, Kubernetes manifests, lifecycle scripts, gateway services, and a local simulation runner for a hybrid-stock secondary-market omnichannel trading suite. It stores no real customer data and ships no production credentials. Security defects in code, manifests, workflows, or configuration remain in scope and are welcomed.

## Supported Versions

| Version | Supported |
|---|---|
| `main` branch | Yes |
| Latest tagged release | Yes |
| Older tags and forks | No |

Fixes land on `main` first and are included in subsequent tags.

## Reporting a Vulnerability

Please do not open a public issue, pull request, or public discussion for a security vulnerability.

Report vulnerabilities privately through **GitHub Private Vulnerability Reporting** on the repository Security tab, or send an encrypted or private report to **security@trade.example.com** with:

- Affected file path, line range, or infrastructure resource
- Impact and what an unauthenticated or authenticated attacker gains
- Minimal reproduction steps or proof-of-concept input
- Branch, tag, or commit identifier tested

## Response Targets

This project is maintained by an individual author, so the timelines below are best-effort targets:

| Stage | Target |
|---|---|
| Initial acknowledgement | Within 3 business days |
| Assessment and severity triage | Within 7 days |
| Fix or mitigation for critical and high severity | Within 30 days |
| Fix for medium and low severity | Next scheduled release |
| Coordinated disclosure | After a fix is merged, agreed with reporter |

Reporters are credited in release notes unless anonymity is requested.

## Scope

In scope:

- OpenTofu roots in [infra/aws/](infra/aws/), [infra/gcp/](infra/gcp/), and [infra/atlas/](infra/atlas/): overly permissive IAM, unintended public exposure, missing encryption or network isolation
- Kubernetes manifests in [k8s/](k8s/): container privilege escalation, exposed ports, weak pod security or network policies
- GitHub Actions workflows in [.github/workflows/](.github/workflows/): token scope, input injection, Workload Identity Federation conditions, unpinned third-party actions
- Gateway services and client code in [app/](app/) and lifecycle tooling in [scripts/](scripts/): auth/RBAC/App Check bypasses, risk breaker fail-open paths, command or path injection
- Accidental credentials, private keys, or non-synthetic identifiers committed to repository history

Out of scope:

- Upstream vulnerabilities in cloud providers, Kubernetes, Rust, Go, Node.js, or Python runtimes without a repository-specific defect
- Volumetric denial-of-service testing against infrastructure you do not own
- Social engineering or automated scanner output without demonstrated impact

## Safe Harbor

Good-faith security research that follows this policy, avoids privacy violations and service disruption, and operates strictly against local environments or accounts you own will not draw legal action.

## Built-In Safeguards

- **Keyless CI/CD**: GitHub Actions workflows run with `contents: read` at top level, pin third-party actions to 40-character commit SHAs, set `persist-credentials: false`, and gate deploy jobs on `ENABLE_WIF_DEPLOY` plus fork protection.
- **Repository hygiene & parity checks**: `scripts/check_repo_hygiene.py` and the `tests/` suite block committed state files, secrets, real tickers, local filesystem paths, and permission regressions.
- **Fail-closed gateways & immutable audit**: Risk circuit breakers fail closed (`503`) and require `RISK_PLATFORM_OPERATOR` plus FIDO2/MFA for reset, Mobile routes enforce Firebase App Check (`401`), and WORM audit records enforce 84-month `COMPLIANCE` retention.
- **License**: Distributed under the Apache License, Version 2.0 ([LICENSE](LICENSE)).
