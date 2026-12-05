# RB-003: Offline CI ($0.00/mo) and Timed Live-Drill Scoped Teardown (<= $50.00/mo)

- **Owner**: Platform & FinOps Engineering
- **Severity**: P1 (Cost Guardrail & Clean Teardown)
- **Components**: `COMP-014`
- **Requirements**: `REQ-017`, `REQ-018`, `REQ-019`, `REQ-020`

## Dated Monthly Cost Guardrail (Baseline: 2026-12-03)

| Tier / Mode | Scope | Cost Basis | Monthly Ceiling (USD) |
|---|---|---|---:|
| **Offline CI & Local-Sim** | GitHub Actions `ubuntu-latest`, Docker Compose, `kind`, LocalStack, Spanner Emulator, FRR | `constant` | `$0.00 / mo` |
| **Timed Live-Cloud Drill (`dev`)** | Ephemeral WIF OIDC drill with `$10 / $25 / $50` billing alerts (`ENABLE_WIF_DEPLOY = 'true'`) | `constant` (hard cap) | `<= $50.00 / mo` |
| **Production Reference Footprint** | On-Premises (`$2,400`) + GCP Core (`$14,200`) + Atlas PSC (`$720`) + Backbone (`$1,950`) + AWS Edge/WORM (`$2,150`) | `modeled` | `~$21,420 / mo` |

## Lifecycle & Scoped Teardown Flow

```mermaid
flowchart TD
  OFF["Offline CI & Local-Sim ($0.00 / mo, ENABLE_WIF_DEPLOY = false)"]
  DRILL["Timed Dev Live Drill (<= $50.00 / mo, ENABLE_WIF_DEPLOY = true)"]
  TD["Scoped Teardown (app=hybrid-stock-omnichannel-suite)"]
  VERIFY["Clean-Room Scan & Plan-Destroy (0 Orphans)"]

  OFF --> |"Optional WIF Opt-In"| DRILL
  DRILL --> |"scripts/lifecycle.sh destroy / lifecycle.ps1 destroy"| TD
  TD --> |"tofu plan -destroy"| VERIFY
```

## Single-Line & Multi-Line Teardown Commands

- **Dry-Run Scoped Teardown (Bash — Multi-Line)**:
```bash
bash scripts/lifecycle.sh \
  destroy \
  --env dev \
  --dry-run
```

- **Dry-Run Scoped Teardown (Bash — Single-Line)**:
```bash
bash scripts/lifecycle.sh destroy --env dev --dry-run
```

- **Dry-Run Scoped Teardown (PowerShell 5.1 — Multi-Line)**:
```powershell
powershell.exe -NoProfile -File scripts/lifecycle.ps1 `
  destroy `
  --env dev `
  --dry-run
```

- **Dry-Run Scoped Teardown (PowerShell 5.1 — Single-Line)**:
```powershell
powershell.exe -NoProfile -File scripts/lifecycle.ps1 destroy --env dev --dry-run
```

- **Offline OpenTofu Plan-Destroy Across All 3 Roots (Multi-Line)**:
```bash
for dir in infra/aws infra/gcp infra/atlas; do \
  tofu -chdir="${dir}" init -backend=false && \
  tofu -chdir="${dir}" plan -destroy -input=false && \
  rm -rf "${dir}/.terraform"; \
done
```

- **Offline OpenTofu Plan-Destroy Across All 3 Roots (Single-Line)**:
```bash
for dir in infra/aws infra/gcp infra/atlas; do tofu -chdir="${dir}" init -backend=false && tofu -chdir="${dir}" plan -destroy -input=false && rm -rf "${dir}/.terraform"; done
```

## Guardrail Verification Checklist

1. Confirm `vars.ENABLE_WIF_DEPLOY` remains unset or `'false'` on default branches and forks (`cd-oidc-wif-deploy.yml`).
2. Confirm `prod` enforces `deletion_protection = true` while `dev` permits scoped teardown (`app=hybrid-stock-omnichannel-suite`) with `0` orphan resources.
3. Run `python -X utf8 scripts/cleanroom_scan.py --root . --json` before committing or releasing to confirm `0` findings.
