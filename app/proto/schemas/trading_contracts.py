"""Pure-stdlib trading domain contracts, validators, and proto parser."""

from __future__ import annotations

import json
import re
from typing import Any

ALLOWED_SYNTHETIC_TICKERS: frozenset[str] = frozenset(
    {"ACME", "NOVA", "GLOB", "VRTX-SIM"}
)
ALLOWED_SIDES: frozenset[str] = frozenset({"BUY", "SELL"})
ALLOWED_CHANNELS: frozenset[str] = frozenset({"WEB", "DESKTOP", "MOBILE"})
ALLOWED_FRAME_TYPES: frozenset[str] = frozenset({"BOOK_DELTA", "SNAPSHOT"})

MAX_REST_PAYLOAD_BYTES: int = 65536
MAX_GRPC_FRAME_BYTES: int = 1048576

WORM_MODE_COMPLIANCE: str = "COMPLIANCE"
WORM_MIN_RETENTION_MONTHS: int = 84

ERR_SCHEMA_INVALID: str = "ERR_SCHEMA_INVALID"
ERR_ATTEST_FAIL: str = "ERR_ATTEST_FAIL"
ERR_PAYLOAD_TOO_LARGE: str = "ERR_PAYLOAD_TOO_LARGE"

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_PROTO_SYNTAX_RE = re.compile(r'syntax\s*=\s*"([^"]+)"\s*;')
_PROTO_PACKAGE_RE = re.compile(r"package\s+([A-Za-z0-9_.]+)\s*;")
_PROTO_MESSAGE_RE = re.compile(r"message\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{([^}]*)\}", re.DOTALL)
_PROTO_FIELD_RE = re.compile(
    r"^(?:repeated\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\d+)\s*;"
)
_PROTO_SERVICE_RE = re.compile(r"service\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{([^}]*)\}", re.DOTALL)
_PROTO_RPC_RE = re.compile(
    r"rpc\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*(?:stream\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*\)\s*"
    r"returns\s*\(\s*(stream\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*\)\s*;"
)


class ContractValidationError(ValueError):
    """Deterministic contract validation failure carrying an ERR_* code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def _require_non_empty_str(value: Any, field: str, code: str = ERR_SCHEMA_INVALID) -> str:
    if not isinstance(value, str) or not value:
        raise ContractValidationError(code, f"Field '{field}' must be a non-empty string")
    return value


def _require_int(value: Any, field: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractValidationError(ERR_SCHEMA_INVALID, f"Field '{field}' must be an integer")
    if value < minimum:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, f"Field '{field}' must be >= {minimum}"
        )
    return value


def validate_synthetic_ticker(symbol: Any) -> str:
    """Validate that symbol is one of the clean-room synthetic tickers."""
    if not isinstance(symbol, str) or symbol not in ALLOWED_SYNTHETIC_TICKERS:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID,
            f"Symbol {symbol!r} is not in allowed synthetic ticker allowlist",
        )
    return symbol


def validate_schema_version(schema_version: Any) -> tuple[int, int, int]:
    """Validate semver v1.x.x schema_version for additive forward compatibility."""
    if not isinstance(schema_version, str):
        raise ContractValidationError(ERR_SCHEMA_INVALID, "schema_version must be a string")
    match = _SEMVER_RE.match(schema_version)
    if not match:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, f"Invalid schema_version format: {schema_version!r}"
        )
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if major != 1:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, f"Unsupported major schema_version: {schema_version!r}"
        )
    return major, minor, patch


def validate_payload_size(raw_payload: bytes | str, transport: str = "REST") -> int:
    """Enforce 64 KiB REST and 1 MiB gRPC inbound payload size bounds."""
    raw_bytes = raw_payload.encode("utf-8") if isinstance(raw_payload, str) else raw_payload
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Payload must be bytes or str")

    limit = (
        MAX_REST_PAYLOAD_BYTES
        if transport == "REST"
        else MAX_GRPC_FRAME_BYTES
        if transport == "GRPC"
        else None
    )
    if limit is None:
        raise ContractValidationError(ERR_SCHEMA_INVALID, f"Unknown transport: {transport!r}")

    size = len(raw_bytes)
    if size > limit:
        raise ContractValidationError(
            ERR_PAYLOAD_TOO_LARGE,
            f"{transport} payload size {size} exceeds limit {limit} bytes",
        )
    return size


def _coerce_mapping(payload: dict[str, Any] | str | bytes, transport: str) -> dict[str, Any]:
    if isinstance(payload, (str, bytes)):
        validate_payload_size(payload, transport)
        try:
            parsed = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContractValidationError(ERR_SCHEMA_INVALID, f"Malformed JSON payload: {exc}") from exc
    elif isinstance(payload, dict):
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        validate_payload_size(encoded, transport)
        parsed = payload
    else:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "Payload must be dict, str, or bytes")

    if not isinstance(parsed, dict):
        raise ContractValidationError(ERR_SCHEMA_INVALID, "JSON payload root must be an object")
    return parsed


def decode_order_intent(
    payload: dict[str, Any] | str | bytes, transport: str = "REST"
) -> dict[str, Any]:
    """Decode and validate an OrderIntent v1.x payload, ignoring unknown additive fields."""
    data = _coerce_mapping(payload, transport)
    schema_version = data.get("schema_version")
    validate_schema_version(schema_version)

    idempotency_key = _require_non_empty_str(data.get("idempotency_key"), "idempotency_key")
    if len(idempotency_key) > 128 or not idempotency_key.isascii():
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, "idempotency_key must be 1..128 ASCII characters"
        )

    account_id = _require_non_empty_str(data.get("account_id"), "account_id")
    symbol = validate_synthetic_ticker(data.get("symbol"))

    side = data.get("side")
    if not isinstance(side, str) or side not in ALLOWED_SIDES:
        raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid side: {side!r}")

    quantity = _require_int(data.get("quantity"), "quantity", minimum=1)
    limit_price_micros = _require_int(
        data.get("limit_price_micros"), "limit_price_micros", minimum=1
    )

    channel = data.get("channel")
    if not isinstance(channel, str) or channel not in ALLOWED_CHANNELS:
        raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid channel: {channel!r}")

    app_check_digest = data.get("app_check_digest", "")
    if channel == "MOBILE":
        _require_non_empty_str(app_check_digest, "app_check_digest", code=ERR_ATTEST_FAIL)
    elif not isinstance(app_check_digest, str):
        raise ContractValidationError(ERR_SCHEMA_INVALID, "app_check_digest must be a string")

    return {
        "schema_version": schema_version,
        "idempotency_key": idempotency_key,
        "account_id": account_id,
        "symbol": symbol,
        "side": side,
        "quantity": quantity,
        "limit_price_micros": limit_price_micros,
        "channel": channel,
        "app_check_digest": app_check_digest,
    }


def decode_execution_fill(
    payload: dict[str, Any] | str | bytes, transport: str = "GRPC"
) -> dict[str, Any]:
    """Decode and validate an ExecutionFill v1.x payload, ignoring unknown additive fields."""
    data = _coerce_mapping(payload, transport)
    schema_version = data.get("schema_version")
    validate_schema_version(schema_version)

    return {
        "schema_version": schema_version,
        "account_seq_id": _require_int(data.get("account_seq_id"), "account_seq_id", minimum=0),
        "order_id": _require_non_empty_str(data.get("order_id"), "order_id"),
        "symbol": validate_synthetic_ticker(data.get("symbol")),
        "filled_qty": _require_int(data.get("filled_qty"), "filled_qty", minimum=1),
        "fill_price_micros": _require_int(
            data.get("fill_price_micros"), "fill_price_micros", minimum=1
        ),
        "hsm_signature": _require_non_empty_str(data.get("hsm_signature"), "hsm_signature"),
        "executed_at_unix_ns": _require_int(
            data.get("executed_at_unix_ns"), "executed_at_unix_ns", minimum=1
        ),
    }


def decode_resume_from_seq(
    payload: dict[str, Any] | str | bytes, transport: str = "GRPC"
) -> dict[str, Any]:
    """Decode and validate a ResumeFromSeq v1.x payload, ignoring unknown additive fields."""
    data = _coerce_mapping(payload, transport)
    schema_version = data.get("schema_version")
    validate_schema_version(schema_version)

    return {
        "schema_version": schema_version,
        "account_id": _require_non_empty_str(data.get("account_id"), "account_id"),
        "last_seen_seq": _require_int(data.get("last_seen_seq"), "last_seen_seq", minimum=0),
    }


def decode_delta_frame(
    payload: dict[str, Any] | str | bytes, transport: str = "REST"
) -> dict[str, Any]:
    """Decode and validate a Mobile Delta-WS frame, ignoring unknown additive fields."""
    data = _coerce_mapping(payload, transport)
    schema_version = data.get("schema_version")
    validate_schema_version(schema_version)

    frame_type = data.get("frame_type")
    if not isinstance(frame_type, str) or frame_type not in ALLOWED_FRAME_TYPES:
        raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid frame_type: {frame_type!r}")

    changed_levels = data.get("changed_levels")
    if not isinstance(changed_levels, list):
        raise ContractValidationError(ERR_SCHEMA_INVALID, "changed_levels must be a list")

    normalized_levels: list[dict[str, Any]] = []
    for item in changed_levels:
        if not isinstance(item, dict):
            raise ContractValidationError(ERR_SCHEMA_INVALID, "Each changed_level must be an object")
        side = item.get("side")
        if side not in ("BID", "ASK"):
            raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid book side: {side!r}")
        normalized_levels.append(
            {
                "side": side,
                "level": _require_int(item.get("level"), "level", minimum=0),
                "price_micros": _require_int(item.get("price_micros"), "price_micros", minimum=1),
                "size": _require_int(item.get("size"), "size", minimum=0),
            }
        )

    return {
        "schema_version": schema_version,
        "frame_type": frame_type,
        "symbol": validate_synthetic_ticker(data.get("symbol")),
        "account_seq_id": _require_int(data.get("account_seq_id"), "account_seq_id", minimum=0),
        "changed_levels": normalized_levels,
        "snapshot_bytes": _require_int(data.get("snapshot_bytes"), "snapshot_bytes", minimum=1),
        "delta_bytes": _require_int(data.get("delta_bytes"), "delta_bytes", minimum=1),
    }


def decode_worm_envelope(payload: dict[str, Any] | str | bytes) -> dict[str, Any]:
    """Decode and validate a 7-year (84-month) COMPLIANCE WORM audit envelope."""
    data = _coerce_mapping(payload, "REST")
    schema_version = data.get("schema_version")
    validate_schema_version(schema_version)

    worm_mode = data.get("worm_mode")
    if worm_mode != WORM_MODE_COMPLIANCE:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, f"worm_mode must be {WORM_MODE_COMPLIANCE!r}"
        )

    retention_months = _require_int(data.get("retention_months"), "retention_months", minimum=0)
    if retention_months != WORM_MIN_RETENTION_MONTHS:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID,
            f"retention_months must be {WORM_MIN_RETENTION_MONTHS}, got {retention_months}",
        )

    return {
        "schema_version": schema_version,
        "worm_mode": worm_mode,
        "retention_months": retention_months,
        "event_type": _require_non_empty_str(data.get("event_type"), "event_type"),
        "actor_id": _require_non_empty_str(data.get("actor_id"), "actor_id"),
        "account_seq_id": _require_int(data.get("account_seq_id"), "account_seq_id", minimum=0),
        "hsm_signature": _require_non_empty_str(data.get("hsm_signature"), "hsm_signature"),
    }


def compute_delta_reduction_pct(snapshot_bytes: int, delta_bytes: int) -> float:
    """Compute percentage bandwidth reduction of a delta frame vs full snapshot."""
    snap = _require_int(snapshot_bytes, "snapshot_bytes", minimum=1)
    delta = _require_int(delta_bytes, "delta_bytes", minimum=0)
    return ((snap - delta) / snap) * 100.0


def parse_proto_contract(proto_text: str) -> dict[str, Any]:
    """Parse proto3 syntax, package, messages, and services from a .proto definition."""
    syntax_match = _PROTO_SYNTAX_RE.search(proto_text)
    package_match = _PROTO_PACKAGE_RE.search(proto_text)

    messages: dict[str, dict[str, dict[str, Any]]] = {}
    for msg_name, body in _PROTO_MESSAGE_RE.findall(proto_text):
        fields: dict[str, dict[str, Any]] = {}
        for raw_line in body.splitlines():
            line = raw_line.split("//", 1)[0].strip()
            if not line:
                continue
            field_match = _PROTO_FIELD_RE.match(line)
            if field_match:
                ftype, fname, fnum = field_match.groups()
                fields[fname] = {"type": ftype, "number": int(fnum)}
        messages[msg_name] = fields

    services: dict[str, dict[str, dict[str, Any]]] = {}
    for svc_name, body in _PROTO_SERVICE_RE.findall(proto_text):
        rpcs: dict[str, dict[str, Any]] = {}
        for rpc_name, req_type, stream_kw, resp_type in _PROTO_RPC_RE.findall(body):
            rpcs[rpc_name] = {
                "request": req_type,
                "response": resp_type,
                "server_streaming": bool(stream_kw),
            }
        services[svc_name] = rpcs

    return {
        "syntax": syntax_match.group(1) if syntax_match else None,
        "package": package_match.group(1) if package_match else None,
        "messages": messages,
        "services": services,
    }
