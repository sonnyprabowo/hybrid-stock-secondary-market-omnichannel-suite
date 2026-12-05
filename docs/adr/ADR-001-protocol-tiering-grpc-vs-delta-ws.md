# ADR-001: Omnichannel Wire Protocol Tiering (gRPC/Protobuf vs. Delta-WS + REST)

- **Status**: Accepted
- **Date**: 2026-12-03
- **Components**: `COMP-001`, `COMP-002`, `COMP-003`, `COMP-004`, `COMP-005`
- **Requirements**: `REQ-001`, `REQ-002`, `REQ-003`, `REQ-005`

## Context

The Hybrid Stock Secondary Market Omnichannel Suite serves three distinct client classes from a unified Cloud Spanner order ledger and On-Premises FIX 4.4 risk/matching core:

1. **Desktop Terminals** (`app/desktop-grpc-gw` on GKE Pool 2 `grpc-desktop`): High-frequency level-2 order-book depth streaming and binary order submission over long-lived TLS connections.
2. **Mobile Clients** (`app/mobile-delta-gw` on GKE Pool 3 `mobile-delta`): Bandwidth-constrained cellular links experiencing frequent radio handoffs, backgrounding, and packet loss.
3. **Web SPA Clients** (`app/web-ws-gw` on GKE Pool 1 `ws-web`): Browser environments requiring standard JSON WebSockets for market data and idempotent HTTPS REST for order mutations (`Idempotency-Key` with 24 h TTL).

Using a single unbuffered JSON WebSocket protocol across all three surfaces either wastes cellular bandwidth on full order-book snapshots or penalizes Desktop serialization throughput.

## Decision

Adopt a tiered wire architecture anchored to shared canonical Protobuf contracts in `app/proto/trading/v1/trading.proto`:

- **Desktop**: HTTP/2 `gRPC/Protobuf` via AWS Global Accelerator Anycast -> AWS NLB/Envoy -> GKE Pool 2 (`grpc-desktop`), bounded at `1 MiB` max payload and `10,000` queued messages per pool with deterministic `429 Retry-After` backpressure.
- **Mobile**: Delta-compressed JSON WebSocket (`BookDelta` changed-level frames) paired with `ResumeFromSeq` cursor replay (`(last_seen_seq, head]`) and Firebase Cloud Messaging (FCM) background wakeups via GKE Pool 3 (`mobile-delta`).
- **Web**: JSON WebSocket read stream plus idempotent HTTPS REST (`Idempotency-Key`, `64 KiB` max payload, HTTP `409` on payload mismatch) via GKE Pool 1 (`ws-web`).

## Architecture Diagram

```mermaid
flowchart TD
  subgraph clients_tier ["Client Surfaces"]
    D1["Desktop Terminal (gRPC / Protobuf)"]
    M1["Mobile App (Delta-WS + App Check)"]
    W1["Web SPA (WSS + Idempotent REST)"]
  end

  subgraph edge_tier ["Edge & GKE Isolated Pools"]
    E1["AWS Global Accelerator + Envoy"]
    P2["GKE Pool 2 (grpc-desktop, 1 MiB / 10k cap)"]
    P3["GKE Pool 3 (mobile-delta + FCM)"]
    P1["GKE Pool 1 (ws-web, 64 KiB REST)"]
  end

  subgraph ledger_tier ["Authoritative Core"]
    S1["Cloud Spanner Order Ledger (nam6)"]
    R1["On-Premises FIX 4.4 Risk Sequencer"]
  end

  D1 --> |"TCP 443 Anycast"| E1
  E1 --> |"HTTP/2 gRPC"| P2
  M1 --> |"BookDelta + ResumeFromSeq"| P3
  W1 --> |"WSS + Idempotency-Key"| P1
  P2 --> |"Canonical OrderIntent"| R1
  P3 --> |"Gap Replay Query"| S1
  P1 --> |"Atomic Commit"| S1
```

## Alternatives Considered

| Option | Summary | Trade-off | Outcome |
|---|---|---|---|
| **Option A (Chosen)** | Tiered gRPC/Protobuf (Desktop), Delta-WS + `ResumeFromSeq` (Mobile), Idempotent REST/WS (Web) | Requires maintaining 3 gateway adapters sharing `trading.proto` | **Accepted** — isolates blast radius across GKE pools and cuts mobile cellular payload size |
| **Option B** | Unified JSON REST + unbuffered WebSocket for all clients | Simpler single-gateway codebase | Rejected — high JSON serialization overhead on Desktop depth streams and excessive cellular battery/bandwidth usage |

## Consequences

- `app/proto/trading/v1/trading.proto` acts as the single source of truth for `OrderIntent`, `ExecutionFill`, `BookDelta`, and `ResumeFromSeq` with additive `schema_version` compatibility.
- Pool-level isolation keeps Desktop delta serialization overhead under `5%` even during Mobile reconnect storms (`FV-003`).

## Verification CLI Twins

- **Multi-Line**:
```bash
python -X utf8 -m unittest -v \
  tests/test_proto_schemas.py \
  tests/test_desktop_grpc_gw.py \
  tests/test_mobile_delta_gw.py \
  tests/test_web_ws_gw.py
```

- **Single-Line**:
```bash
python -X utf8 -m unittest -v tests/test_proto_schemas.py tests/test_desktop_grpc_gw.py tests/test_mobile_delta_gw.py tests/test_web_ws_gw.py
```
