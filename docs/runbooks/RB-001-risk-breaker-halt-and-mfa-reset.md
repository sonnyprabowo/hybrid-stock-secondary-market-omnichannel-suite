# RB-001: Risk Circuit Breaker Halt (< 5 s Fail-Closed) and Hardware MFA Reset

- **Owner**: Risk/Platform Operator (`omnichannelRiskOperatorRole`)
- **Severity**: P0 (Trading Halt / Fail-Closed Safety)
- **Components**: `COMP-006`, `COMP-010`, `COMP-011`
- **Requirements**: `REQ-009`, `REQ-011`

## Trigger Conditions

1. Heartbeat loss between GCP GKE order gateways and On-Premises FIX 4.4 risk sequencer (`app/risk-fix-sequencer/src/risk_breaker.rs`) exceeds `DEFAULT_HEARTBEAT_TIMEOUT_MS` (`2,500 ms`), tripping fail-closed before the `MAX_BREAKER_DEADLINE_MS` (`5,000 ms` / `< 5 s`) ceiling.
2. Operator manually injects link-loss halt (`RISK_BREAKER_TRIP`).
3. New `OrderIntent` mutations return HTTP `503` (`ERR_RISK_HALT`).

## Fail-Closed & MFA Reset Flow

```mermaid
flowchart TD
  HB["GKE Gateway <-> On-Premises Heartbeat"]
  TRIP["Risk Breaker Trips Fail-Closed (< 5s, HTTP 503)"]
  DENY["Reject Non-MFA / Trader Reset (HTTP 403)"]
  MFA["Operator Hardware FIDO2 / WebAuthn MFA"]
  WORM["Commit TRIP & RESET to 84-Month COMPLIANCE WORM"]
  ARM["Breaker Restored (ARMED)"]

  HB --> |"Loss > 2,500ms"| TRIP
  TRIP --> |"Unauthorized Reset"| DENY
  TRIP --> |"Authenticated Risk Operator"| MFA
  MFA --> |"HSM Signed Audit Envelope"| WORM
  WORM --> |"Verified Immutable Log"| ARM
```

## Triage & Verification Procedure

1. Confirm On-Premises BGP+BFD sessions (`ASN 65000` <-> GCP NCC `ASN 65010`) and HSM PKCS#11 signer health before clearing the halt.
2. Verify that unauthorized reset attempts by `Trader` or `ReadOnlyAuditor` roles fail with HTTP `403` (`ERR_RESET_FORBIDDEN`).
3. Collect hardware-backed WebAuthn/FIDO2 MFA assertion (`fido2-...`, `yubikey-...`, or `webauthn-...`, length `>= 16` ASCII) from the authenticated `Risk/Platform Operator`.
4. Confirm both `RISK_BREAKER_TRIP` and `RISK_BREAKER_RESET` envelopes are committed to the 7-year (`84` months) `COMPLIANCE` WORM vault (`infra/aws/worm_vault.tf`).

## Operational CLI Twins

- **Check Risk Sequencer & Breaker Unit Suite (Multi-Line)**:
```bash
python -X utf8 -m unittest -v \
  tests/test_risk_breaker.py \
  tests/test_worm_retention.py \
  tests/test_rbac_appcheck.py
```

- **Check Risk Sequencer & Breaker Unit Suite (Single-Line)**:
```bash
python -X utf8 -m unittest -v tests/test_risk_breaker.py tests/test_worm_retention.py tests/test_rbac_appcheck.py
```

- **Inspect GCP Risk Operator Custom Role & GKE `system-auth` Pool (Multi-Line)**:
```bash
gcloud iam roles describe omnichannelRiskOperatorRole \
  --project=omnichannel-prod-example \
  --format="yaml(name,includedPermissions)"
```

- **Inspect GCP Risk Operator Custom Role (Single-Line)**:
```bash
gcloud iam roles describe omnichannelRiskOperatorRole --project=omnichannel-prod-example --format="yaml(name,includedPermissions)"
```

## Escalation & Closure Criteria

- Never bypass `mfa_verified` or override `OperatorRole::RiskPlatformOperator` enforcement.
- Breaker remains `Tripped` until On-Premises heartbeat stabilizes and `RISK_BREAKER_RESET` WORM envelope is verified.
