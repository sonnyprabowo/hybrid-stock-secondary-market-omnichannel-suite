# ADR-004: Fill Delivery Guarantee via Monotonic Sequence IDs and Cloud Spanner Gap Replay

- **Status**: Accepted
- **Date**: 2026-12-03
- **Components**: `COMP-003`, `COMP-007`, `COMP-010`
- **Requirements**: `REQ-003`, `REQ-004`, `REQ-005`

## Context

Secondary-market execution fills (`ExecutionFill` in `app/proto/trading/v1/trading.proto`) represent financial state transitions where losing a fill notification during a mobile radio handoff, WebSocket reconnect, or gateway pod restart breaks client position reconciliation. Ephemeral Pub/Sub subscriptions or unsequenced WebSocket broadcasts silently drop frames while a client is offline.

## Decision

Guarantee `0` missed fills (`RPO = 0`) using **strictly monotonic per-account sequence IDs (`account_seq_id`)** persisted in multi-region **Cloud Spanner (`nam6`, `infra/gcp/spanner_ledger.tf`)** paired with **`ResumeFromSeq` gap replay**:

- The On-Premises FIX 4.4 sequencer assigns a strictly contiguous per-account `account_seq_id` (`1, 2, 3, ...`) and signs each fill via HSM PKCS#11 (`hsm_signature`).
- Cloud Spanner commits the fill record keyed by `(account_id, account_seq_id)` in `infra/gcp/migrations/001_init_order_ledger.sql` before external fan-out.
- Upon reconnect, Mobile (`mobile-delta-gw`), Desktop (`desktop-grpc-gw`), or Web (`web-ws-gw`) clients send `ResumeFromSeq{account_id, last_seen_seq}`. The gateway queries Cloud Spanner for `(last_seen_seq, head]` and streams every missing fill in exact ascending `account_seq_id` order before resuming live frames.

## Architecture Diagram

```mermaid
flowchart TD
  SEQ["On-Premises FIX 4.4 Sequencer"]
  HSM["HSM PKCS#11 Fill Signing"]
  SPN["Cloud Spanner nam6 (account_id, account_seq_id)"]
  GW["Omnichannel Gateways (Mobile / Desktop / Web)"]
  CLI["Reconnecting Client (ResumeFromSeq)"]

  SEQ --> |"Assign Contiguous account_seq_id"| HSM
  HSM --> |"Signed ExecutionFill"| SPN
  SPN --> |"Live Stream"| GW
  CLI --> |"Send (last_seen_seq, head)"| GW
  GW --> |"Query Missing Range (last_seen_seq, head)"| SPN
  SPN --> |"Ordered Replay (0 Missed Fills)"| CLI
```

## Alternatives Considered

| Option | Summary | Trade-off | Outcome |
|---|---|---|---|
| **Option A (Chosen)** | Monotonic `account_seq_id` + Cloud Spanner `ResumeFromSeq` Gap Replay | Requires durable indexed sequence storage per account in `nam6` Spanner | **Accepted** — deterministic `0` missed fills across arbitrary offline intervals |
| **Option B** | Ephemeral best-effort Pub/Sub push without cursor persistence | Lower storage write path | Rejected — unacknowledged frames during cellular dead zones or pod restarts cause unrecoverable fill gaps |

## Consequences

- Clients can recover deterministically from disconnects of any duration by tracking only their highest contiguous `account_seq_id`.
- Cloud Spanner schema migrations (`001_init_order_ledger.sql` / `002_down_order_ledger.sql`) preserve `0 bytes` of UI workspace data, maintaining strict separation from MongoDB Atlas.

## Verification CLI Twins

- **Multi-Line**:
```bash
python -X utf8 -m unittest -v \
  tests/test_spanner_schema.py \
  tests/test_mobile_delta_gw.py \
  tests/test_desktop_grpc_gw.py
```

- **Single-Line**:
```bash
python -X utf8 -m unittest -v tests/test_spanner_schema.py tests/test_mobile_delta_gw.py tests/test_desktop_grpc_gw.py
```
