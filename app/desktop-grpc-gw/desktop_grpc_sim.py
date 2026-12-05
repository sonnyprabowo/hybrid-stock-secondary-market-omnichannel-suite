"""Protocol-faithful pure-Python stdlib mirror of the Rust Desktop gRPC/Protobuf Gateway."""

from __future__ import annotations

import json
import socket
import struct
import sys
import threading
from collections import deque
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.proto.schemas.trading_contracts import (  # noqa: E402
    ALLOWED_CHANNELS,
    ALLOWED_FRAME_TYPES,
    ALLOWED_SIDES,
    ERR_ATTEST_FAIL,
    ERR_PAYLOAD_TOO_LARGE,
    ERR_SCHEMA_INVALID,
    MAX_GRPC_FRAME_BYTES,
    ContractValidationError,
    validate_schema_version,
    validate_synthetic_ticker,
)

DEFAULT_GRPC_PORT: int = 9090
WORKLOAD_POOL: str = "grpc-desktop"
MAX_QUEUE_DEPTH: int = 10_000
ANYCAST_FAILOVER_BUDGET_MS: int = 30_000
SCHEMA_VERSION: str = "1.0.0"

ERR_RISK_HALT: str = "ERR_RISK_HALT"
ERR_BACKPRESSURE_SHED: str = "ERR_BACKPRESSURE_SHED"
ERR_UI_LAYOUT_FORBIDDEN: str = "ERR_UI_LAYOUT_FORBIDDEN"

_FORBIDDEN_LAYOUT_KEYS: frozenset[str] = frozenset(
    {"ui_layout", "workspace_layout", "layout_blob", "ui_layout_bytes"}
)


class RiskHaltError(RuntimeError):
    """Raised when the risk circuit breaker is tripped (fail-closed 503 ERR_RISK_HALT)."""

    def __init__(self, reason: str) -> None:
        self.http_status = 503
        self.code = ERR_RISK_HALT
        self.reason = reason
        super().__init__(f"{self.http_status} {self.code}: {reason}")


class BackpressureShedError(RuntimeError):
    """Raised when inbound queue depth reaches max_queue=10,000 (429/503 shedding)."""

    def __init__(self, depth: int, max_queue: int) -> None:
        self.http_status = 429
        self.code = ERR_BACKPRESSURE_SHED
        self.depth = depth
        self.max_queue = max_queue
        super().__init__(
            f"{self.http_status} {self.code}: queue depth {depth} reached max_queue={max_queue}"
        )


def encode_varint(value: int) -> bytes:
    """Encode an unsigned integer as Protobuf base-128 varint."""
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            break
    return bytes(out)


def decode_varint(buf: bytes, offset: int) -> tuple[int, int]:
    """Decode a Protobuf base-128 varint returning (value, new_offset)."""
    result = 0
    shift = 0
    while offset < len(buf):
        byte = buf[offset]
        offset += 1
        if shift >= 64:
            raise ContractValidationError(ERR_SCHEMA_INVALID, "Varint overflow")
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return result, offset
        shift += 7
    raise ContractValidationError(ERR_SCHEMA_INVALID, "Truncated varint")


def _encode_string(field_num: int, val: str) -> bytes:
    if not val:
        return b""
    raw = val.encode("utf-8")
    return encode_varint((field_num << 3) | 2) + encode_varint(len(raw)) + raw


def _encode_bytes(field_num: int, raw: bytes) -> bytes:
    if not raw:
        return b""
    return encode_varint((field_num << 3) | 2) + encode_varint(len(raw)) + raw


def _encode_uint64(field_num: int, val: int) -> bytes:
    if val == 0:
        return b""
    return encode_varint((field_num << 3) | 0) + encode_varint(val)


def _decode_ld_bytes(buf: bytes, offset: int) -> tuple[bytes, int]:
    length, offset = decode_varint(buf, offset)
    if offset + length > len(buf):
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Truncated length-delimited field")
    return buf[offset : offset + length], offset + length


def _decode_ld_string(buf: bytes, offset: int) -> tuple[str, int]:
    raw, offset = _decode_ld_bytes(buf, offset)
    try:
        return raw.decode("utf-8"), offset
    except UnicodeDecodeError as exc:
        raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid UTF-8 string: {exc}") from exc


def skip_unknown_field(wire_type: int, buf: bytes, offset: int) -> int:
    """Skip unknown additive protobuf fields (e.g., v1.1 fields) cleanly."""
    if wire_type == 0:
        _, offset = decode_varint(buf, offset)
        return offset
    if wire_type == 1:
        if offset + 8 > len(buf):
            raise ContractValidationError(ERR_SCHEMA_INVALID, "Truncated 64-bit field")
        return offset + 8
    if wire_type == 2:
        _, offset = _decode_ld_bytes(buf, offset)
        return offset
    if wire_type == 5:
        if offset + 4 > len(buf):
            raise ContractValidationError(ERR_SCHEMA_INVALID, "Truncated 32-bit field")
        return offset + 4
    raise ContractValidationError(ERR_SCHEMA_INVALID, f"Unsupported wire_type {wire_type}")


def frame_grpc_message(payload: bytes) -> bytes:
    """Wrap serialized protobuf bytes in a 5-byte gRPC length-prefixed frame (<= 1 MiB)."""
    if len(payload) > MAX_GRPC_FRAME_BYTES:
        raise ContractValidationError(
            ERR_PAYLOAD_TOO_LARGE,
            f"gRPC frame size {len(payload)} exceeds {MAX_GRPC_FRAME_BYTES} bytes",
        )
    return struct.pack(">BI", 0, len(payload)) + payload


def unframe_grpc_message(framed: bytes) -> bytes:
    """Unwrap a 5-byte gRPC length-prefixed frame enforcing the 1 MiB cap."""
    if len(framed) < 5:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Truncated gRPC 5-byte header")
    _, length = struct.unpack(">BI", framed[:5])
    if length > MAX_GRPC_FRAME_BYTES:
        raise ContractValidationError(
            ERR_PAYLOAD_TOO_LARGE,
            f"gRPC frame length {length} exceeds {MAX_GRPC_FRAME_BYTES} bytes",
        )
    if len(framed) < 5 + length:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Truncated gRPC frame body")
    return framed[5 : 5 + length]


def _validate_order_intent_dict(intent: dict[str, Any]) -> None:
    if any(k in intent for k in _FORBIDDEN_LAYOUT_KEYS):
        raise ContractValidationError(
            ERR_UI_LAYOUT_FORBIDDEN,
            "UI layout payload is forbidden on Spanner/gRPC order paths (INV-07)",
        )
    validate_schema_version(intent.get("schema_version"))
    idem = intent.get("idempotency_key", "")
    if not isinstance(idem, str) or not idem or len(idem) > 128 or not idem.isascii():
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Invalid idempotency_key")
    acct = intent.get("account_id", "")
    if not isinstance(acct, str) or not acct:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "account_id must be non-empty")
    validate_synthetic_ticker(intent.get("symbol"))
    if intent.get("side") not in ALLOWED_SIDES:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Invalid side")
    qty = intent.get("quantity")
    price = intent.get("limit_price_micros")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "quantity must be > 0")
    if isinstance(price, bool) or not isinstance(price, int) or price <= 0:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "limit_price_micros must be > 0")
    channel = intent.get("channel")
    if channel not in ALLOWED_CHANNELS:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Invalid channel")
    digest = intent.get("app_check_digest", "")
    if channel == "MOBILE" and (not isinstance(digest, str) or not digest):
        raise ContractValidationError(ERR_ATTEST_FAIL, "MOBILE requires app_check_digest")


def encode_order_intent_wire(intent: dict[str, Any]) -> bytes:
    """Encode OrderIntent matching trading.proto field numbers 1..9."""
    _validate_order_intent_dict(intent)
    wire = (
        _encode_string(1, intent["schema_version"])
        + _encode_string(2, intent["idempotency_key"])
        + _encode_string(3, intent["account_id"])
        + _encode_string(4, intent["symbol"])
        + _encode_string(5, intent["side"])
        + _encode_uint64(6, intent["quantity"])
        + _encode_uint64(7, intent["limit_price_micros"])
        + _encode_string(8, intent["channel"])
        + _encode_string(9, intent.get("app_check_digest", ""))
    )
    if len(wire) > MAX_GRPC_FRAME_BYTES:
        raise ContractValidationError(ERR_PAYLOAD_TOO_LARGE, "OrderIntent exceeds 1 MiB")
    return wire


def decode_order_intent_wire(buf: bytes) -> dict[str, Any]:
    """Decode OrderIntent protobuf bytes, skipping unknown additive v1.x fields."""
    if len(buf) > MAX_GRPC_FRAME_BYTES:
        raise ContractValidationError(ERR_PAYLOAD_TOO_LARGE, "OrderIntent exceeds 1 MiB")
    out: dict[str, Any] = {
        "schema_version": "",
        "idempotency_key": "",
        "account_id": "",
        "symbol": "",
        "side": "",
        "quantity": 0,
        "limit_price_micros": 0,
        "channel": "",
        "app_check_digest": "",
    }
    offset = 0
    while offset < len(buf):
        key, offset = decode_varint(buf, offset)
        field_num = key >> 3
        wire_type = key & 0x07
        if field_num == 1 and wire_type == 2:
            out["schema_version"], offset = _decode_ld_string(buf, offset)
        elif field_num == 2 and wire_type == 2:
            out["idempotency_key"], offset = _decode_ld_string(buf, offset)
        elif field_num == 3 and wire_type == 2:
            out["account_id"], offset = _decode_ld_string(buf, offset)
        elif field_num == 4 and wire_type == 2:
            out["symbol"], offset = _decode_ld_string(buf, offset)
        elif field_num == 5 and wire_type == 2:
            out["side"], offset = _decode_ld_string(buf, offset)
        elif field_num == 6 and wire_type == 0:
            out["quantity"], offset = decode_varint(buf, offset)
        elif field_num == 7 and wire_type == 0:
            out["limit_price_micros"], offset = decode_varint(buf, offset)
        elif field_num == 8 and wire_type == 2:
            out["channel"], offset = _decode_ld_string(buf, offset)
        elif field_num == 9 and wire_type == 2:
            out["app_check_digest"], offset = _decode_ld_string(buf, offset)
        else:
            offset = skip_unknown_field(wire_type, buf, offset)
    _validate_order_intent_dict(out)
    return out


def encode_execution_fill_wire(fill: dict[str, Any]) -> bytes:
    """Encode ExecutionFill matching trading.proto field numbers 1..8."""
    validate_schema_version(fill.get("schema_version"))
    validate_synthetic_ticker(fill.get("symbol"))
    return (
        _encode_string(1, fill["schema_version"])
        + _encode_uint64(2, fill["account_seq_id"])
        + _encode_string(3, fill["order_id"])
        + _encode_string(4, fill["symbol"])
        + _encode_uint64(5, fill["filled_qty"])
        + _encode_uint64(6, fill["fill_price_micros"])
        + _encode_string(7, fill["hsm_signature"])
        + _encode_uint64(8, fill["executed_at_unix_ns"])
    )


def decode_execution_fill_wire(buf: bytes) -> dict[str, Any]:
    """Decode ExecutionFill protobuf bytes, skipping unknown additive v1.x fields."""
    if len(buf) > MAX_GRPC_FRAME_BYTES:
        raise ContractValidationError(ERR_PAYLOAD_TOO_LARGE, "ExecutionFill exceeds 1 MiB")
    out: dict[str, Any] = {
        "schema_version": "",
        "account_seq_id": 0,
        "order_id": "",
        "symbol": "",
        "filled_qty": 0,
        "fill_price_micros": 0,
        "hsm_signature": "",
        "executed_at_unix_ns": 0,
    }
    offset = 0
    while offset < len(buf):
        key, offset = decode_varint(buf, offset)
        field_num = key >> 3
        wire_type = key & 0x07
        if field_num == 1 and wire_type == 2:
            out["schema_version"], offset = _decode_ld_string(buf, offset)
        elif field_num == 2 and wire_type == 0:
            out["account_seq_id"], offset = decode_varint(buf, offset)
        elif field_num == 3 and wire_type == 2:
            out["order_id"], offset = _decode_ld_string(buf, offset)
        elif field_num == 4 and wire_type == 2:
            out["symbol"], offset = _decode_ld_string(buf, offset)
        elif field_num == 5 and wire_type == 0:
            out["filled_qty"], offset = decode_varint(buf, offset)
        elif field_num == 6 and wire_type == 0:
            out["fill_price_micros"], offset = decode_varint(buf, offset)
        elif field_num == 7 and wire_type == 2:
            out["hsm_signature"], offset = _decode_ld_string(buf, offset)
        elif field_num == 8 and wire_type == 0:
            out["executed_at_unix_ns"], offset = decode_varint(buf, offset)
        else:
            offset = skip_unknown_field(wire_type, buf, offset)
    validate_schema_version(out["schema_version"])
    validate_synthetic_ticker(out["symbol"])
    return out


def encode_book_delta_wire(delta: dict[str, Any]) -> bytes:
    """Encode BookDelta matching trading.proto field numbers 1..7."""
    validate_schema_version(delta.get("schema_version"))
    validate_synthetic_ticker(delta.get("symbol"))
    if delta.get("frame_type") not in ALLOWED_FRAME_TYPES:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Invalid frame_type")
    parts = [
        _encode_string(1, delta["schema_version"]),
        _encode_string(2, delta["frame_type"]),
        _encode_string(3, delta["symbol"]),
        _encode_uint64(4, delta["account_seq_id"]),
    ]
    for lvl in delta.get("changed_levels", []):
        sub = (
            _encode_string(1, lvl["side"])
            + _encode_uint64(2, lvl["level"])
            + _encode_uint64(3, lvl["price_micros"])
            + _encode_uint64(4, lvl["size"])
        )
        parts.append(_encode_bytes(5, sub))
    parts.append(_encode_uint64(6, delta["snapshot_bytes"]))
    parts.append(_encode_uint64(7, delta["delta_bytes"]))
    return b"".join(parts)


def decode_book_delta_wire(buf: bytes) -> dict[str, Any]:
    """Decode BookDelta protobuf bytes, skipping unknown additive v1.x fields."""
    if len(buf) > MAX_GRPC_FRAME_BYTES:
        raise ContractValidationError(ERR_PAYLOAD_TOO_LARGE, "BookDelta exceeds 1 MiB")
    out: dict[str, Any] = {
        "schema_version": "",
        "frame_type": "",
        "symbol": "",
        "account_seq_id": 0,
        "changed_levels": [],
        "snapshot_bytes": 0,
        "delta_bytes": 0,
    }
    offset = 0
    while offset < len(buf):
        key, offset = decode_varint(buf, offset)
        field_num = key >> 3
        wire_type = key & 0x07
        if field_num == 1 and wire_type == 2:
            out["schema_version"], offset = _decode_ld_string(buf, offset)
        elif field_num == 2 and wire_type == 2:
            out["frame_type"], offset = _decode_ld_string(buf, offset)
        elif field_num == 3 and wire_type == 2:
            out["symbol"], offset = _decode_ld_string(buf, offset)
        elif field_num == 4 and wire_type == 0:
            out["account_seq_id"], offset = decode_varint(buf, offset)
        elif field_num == 5 and wire_type == 2:
            sub, offset = _decode_ld_bytes(buf, offset)
            lvl: dict[str, Any] = {"side": "", "level": 0, "price_micros": 0, "size": 0}
            sub_off = 0
            while sub_off < len(sub):
                skey, sub_off = decode_varint(sub, sub_off)
                snum = skey >> 3
                swtype = skey & 0x07
                if snum == 1 and swtype == 2:
                    lvl["side"], sub_off = _decode_ld_string(sub, sub_off)
                elif snum == 2 and swtype == 0:
                    lvl["level"], sub_off = decode_varint(sub, sub_off)
                elif snum == 3 and swtype == 0:
                    lvl["price_micros"], sub_off = decode_varint(sub, sub_off)
                elif snum == 4 and swtype == 0:
                    lvl["size"], sub_off = decode_varint(sub, sub_off)
                else:
                    sub_off = skip_unknown_field(swtype, sub, sub_off)
            out["changed_levels"].append(lvl)
        elif field_num == 6 and wire_type == 0:
            out["snapshot_bytes"], offset = decode_varint(buf, offset)
        elif field_num == 7 and wire_type == 0:
            out["delta_bytes"], offset = decode_varint(buf, offset)
        else:
            offset = skip_unknown_field(wire_type, buf, offset)
    validate_schema_version(out["schema_version"])
    validate_synthetic_ticker(out["symbol"])
    return out


class BoundedOrderQueue:
    """Bounded FIFO queue enforcing max_queue=10,000 backpressure shedding."""

    def __init__(self, max_queue: int = MAX_QUEUE_DEPTH) -> None:
        self.max_queue = max_queue
        self._items: deque[Any] = deque()

    def __len__(self) -> int:
        return len(self._items)

    def enqueue(self, item: Any) -> None:
        if len(self._items) >= self.max_queue:
            raise BackpressureShedError(len(self._items), self.max_queue)
        self._items.append(item)

    def dequeue(self) -> Any:
        return self._items.popleft()


class DesktopGrpcGateway:
    """In-memory and TCP-capable mirror of the Rust Desktop gRPC/Protobuf Gateway."""

    def __init__(self, port: int = DEFAULT_GRPC_PORT, max_queue: int = MAX_QUEUE_DEPTH) -> None:
        self.port = port
        self.queue = BoundedOrderQueue(max_queue=max_queue)
        self.risk_halted = False
        self.halt_reason = ""
        self.mongo_psc_available = True
        self._workspace_cache: dict[str, dict[str, Any]] = {}
        self._account_seq: dict[str, int] = {}
        self._fill_log: dict[str, list[dict[str, Any]]] = {}

    def trip_risk_breaker(self, reason: str) -> None:
        self.risk_halted = True
        self.halt_reason = reason

    def reset_risk_breaker(self) -> None:
        self.risk_halted = False
        self.halt_reason = ""

    def set_mongo_psc_available(self, available: bool) -> None:
        self.mongo_psc_available = available

    def seed_workspace_cache(self, account_id: str, layout: dict[str, Any]) -> None:
        self._workspace_cache[account_id] = dict(layout)

    def get_workspace_layout(self, account_id: str) -> dict[str, Any]:
        cached = dict(self._workspace_cache.get(account_id, {}))
        if self.mongo_psc_available:
            return {"account_id": account_id, "mode": "LIVE_PSC", "stale": False, "layout": cached}
        return {
            "account_id": account_id,
            "mode": "READ_ONLY_FALLBACK",
            "stale": True,
            "layout": cached,
        }

    def build_spanner_order_record(self, intent: dict[str, Any]) -> dict[str, Any]:
        _validate_order_intent_dict(intent)
        return {
            "account_id": intent["account_id"],
            "idempotency_key": intent["idempotency_key"],
            "symbol": intent["symbol"],
            "side": intent["side"],
            "quantity": intent["quantity"],
            "limit_price_micros": intent["limit_price_micros"],
            "ui_layout_bytes": 0,
        }

    def submit_order(self, intent: dict[str, Any]) -> dict[str, Any]:
        if self.risk_halted:
            raise RiskHaltError(self.halt_reason)
        _validate_order_intent_dict(intent)
        self.queue.enqueue(intent)
        dequeued = self.queue.dequeue()
        acct = dequeued["account_id"]
        next_seq = self._account_seq.get(acct, 0) + 1
        self._account_seq[acct] = next_seq
        fill = {
            "schema_version": SCHEMA_VERSION,
            "account_seq_id": next_seq,
            "order_id": f"ord-{acct}-{next_seq}",
            "symbol": dequeued["symbol"],
            "filled_qty": dequeued["quantity"],
            "fill_price_micros": dequeued["limit_price_micros"],
            "hsm_signature": f"pkcs11-sha256-desk-{next_seq:08x}",
            "executed_at_unix_ns": 1_700_000_000_000_000_000 + next_seq * 1_000,
        }
        self._fill_log.setdefault(acct, []).append(fill)
        return fill

    def resume_from_seq(self, req: dict[str, Any]) -> list[dict[str, Any]]:
        validate_schema_version(req.get("schema_version"))
        acct = req["account_id"]
        last_seen = req["last_seen_seq"]
        return [f for f in self._fill_log.get(acct, []) if f["account_seq_id"] > last_seen]

    def handle_framed_order_bytes(self, framed: bytes) -> bytes:
        raw = unframe_grpc_message(framed)
        intent = decode_order_intent_wire(raw)
        fill = self.submit_order(intent)
        return frame_grpc_message(encode_execution_fill_wire(fill))


class AnycastGatewayCluster:
    """Two-node Anycast failover simulator with shared fill ledger and < 30s SLA."""

    def __init__(self, failover_budget_ms: int = ANYCAST_FAILOVER_BUDGET_MS) -> None:
        self.failover_budget_ms = failover_budget_ms
        self.primary = DesktopGrpcGateway(port=DEFAULT_GRPC_PORT)
        self.secondary = DesktopGrpcGateway(port=DEFAULT_GRPC_PORT)
        self.active = self.primary

    def submit_order(self, intent: dict[str, Any]) -> dict[str, Any]:
        fill = self.active.submit_order(intent)
        # Replicate fill ledger and seq state to standby node
        standby = self.secondary if self.active is self.primary else self.primary
        acct = intent["account_id"]
        standby._account_seq[acct] = self.active._account_seq[acct]
        standby._fill_log[acct] = list(self.active._fill_log[acct])
        return fill

    def trigger_anycast_failover(self, simulated_reroute_ms: int = 420) -> int:
        if simulated_reroute_ms >= self.failover_budget_ms:
            raise RuntimeError(
                f"Anycast failover {simulated_reroute_ms}ms exceeded budget {self.failover_budget_ms}ms"
            )
        self.active = self.secondary if self.active is self.primary else self.primary
        return simulated_reroute_ms

    def resume_from_seq(self, req: dict[str, Any]) -> list[dict[str, Any]]:
        return self.active.resume_from_seq(req)


class LoopbackGrpcServer:
    """Loopback TCP binary gRPC frame server for integration testing."""

    def __init__(self, gateway: DesktopGrpcGateway | None = None) -> None:
        self.gateway = gateway or DesktopGrpcGateway()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port: int = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> LoopbackGrpcServer:
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._stop.set()
        self._sock.close()
        self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                continue
            with conn:
                hdr = conn.recv(5)
                if len(hdr) < 5:
                    continue
                _, length = struct.unpack(">BI", hdr)
                if length > MAX_GRPC_FRAME_BYTES:
                    err_payload = json.dumps(
                        {"code": ERR_PAYLOAD_TOO_LARGE, "length": length}
                    ).encode("utf-8")
                    conn.sendall(struct.pack(">BI", 0, len(err_payload)) + err_payload)
                    continue
                body = bytearray()
                while len(body) < length:
                    chunk = conn.recv(length - len(body))
                    if not chunk:
                        break
                    body.extend(chunk)
                resp = self.gateway.handle_framed_order_bytes(hdr + bytes(body))
                conn.sendall(resp)


if __name__ == "__main__":
    gw = DesktopGrpcGateway()
    print(json.dumps({"port": gw.port, "pool": WORKLOAD_POOL, "max_queue": gw.queue.max_queue}))
