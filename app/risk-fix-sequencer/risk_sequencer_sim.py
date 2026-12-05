"""Protocol-faithful pure-Python stdlib mirror of the On-Premises Rust FIX 4.4 / HSM / Risk Breaker."""

from __future__ import annotations

import hashlib
import hmac
import logging
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.proto.schemas.trading_contracts import (  # noqa: E402
    ALLOWED_SIDES,
    ERR_SCHEMA_INVALID,
    WORM_MIN_RETENTION_MONTHS,
    WORM_MODE_COMPLIANCE,
    ContractValidationError,
    decode_worm_envelope,
    validate_schema_version,
    validate_synthetic_ticker,
)

LOGGER = logging.getLogger("risk_sequencer_sim")

SCHEMA_VERSION: str = "1.0.0"
FIX_BEGIN_STRING: str = "FIX.4.4"
SOH: str = "\x01"

DEFAULT_HEARTBEAT_TIMEOUT_MS: int = 2500
MAX_BREAKER_DEADLINE_MS: int = 5000

ERR_RISK_HALT: str = "ERR_RISK_HALT"
ERR_RESET_FORBIDDEN: str = "ERR_RESET_FORBIDDEN"

ALLOWED_OPERATOR_ROLES: frozenset[str] = frozenset(
    {"RISK_PLATFORM_OPERATOR", "TRADER", "READ_ONLY_AUDITOR"}
)


class RiskBreakerHaltError(RuntimeError):
    """Raised when the risk circuit breaker is TRIPPED (fail-closed 503)."""

    def __init__(self, reason: str) -> None:
        self.http_status = 503
        self.code = ERR_RISK_HALT
        self.reason = reason
        super().__init__(f"{self.http_status} {self.code}: {reason}")


class ResetForbiddenError(PermissionError):
    """Raised when an unauthorized role or missing/unverified MFA attempts reset (403)."""

    def __init__(self, reason: str) -> None:
        self.http_status = 403
        self.code = ERR_RESET_FORBIDDEN
        self.reason = reason
        super().__init__(f"{self.http_status} {self.code}: {reason}")


def _compute_fix_checksum(frame_bytes: bytes) -> str:
    return f"{sum(frame_bytes) % 256:03d}"


def _side_to_fix_tag(side: str) -> str:
    if side == "BUY":
        return "1"
    if side == "SELL":
        return "2"
    raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid side: {side!r}")


def _frame_fix44_body(fields: list[tuple[int, str]]) -> str:
    body = "".join(f"{tag}={value}{SOH}" for tag, value in fields)
    body_bytes = body.encode("utf-8")
    header = f"8={FIX_BEGIN_STRING}{SOH}9={len(body_bytes)}{SOH}"
    prefix_bytes = header.encode("utf-8") + body_bytes
    checksum = _compute_fix_checksum(prefix_bytes)
    return f"{header}{body}10={checksum}{SOH}"


def encode_fix44_new_order_single(
    *,
    cl_ord_id: str,
    account_id: str,
    symbol: str,
    side: str,
    quantity: int,
    price_micros: int,
    account_seq_id: int,
    schema_version: str = SCHEMA_VERSION,
) -> str:
    """Encode a FIX 4.4 NewOrderSingle (35=D) frame with synthetic ticker & seq tags."""
    if not cl_ord_id or not account_id:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "cl_ord_id and account_id must be non-empty")
    if quantity <= 0 or price_micros <= 0 or account_seq_id <= 0:
        raise ContractValidationError(ERR_SCHEMA_INVALID, "quantity, price_micros, and account_seq_id must be > 0")
    validate_schema_version(schema_version)
    validate_synthetic_ticker(symbol)
    fix_side = _side_to_fix_tag(side)

    fields = [
        (35, "D"),
        (49, "ONPREM-RISK"),
        (56, "GCP-GW"),
        (34, str(account_seq_id)),
        (11, cl_ord_id),
        (1, account_id),
        (55, symbol),
        (54, fix_side),
        (38, str(quantity)),
        (44, str(price_micros)),
        (5001, str(account_seq_id)),
        (5002, schema_version),
    ]
    return _frame_fix44_body(fields)


def encode_fix44_execution_report(
    *,
    order_id: str,
    exec_id: str,
    account_id: str,
    symbol: str,
    side: str,
    filled_qty: int,
    fill_price_micros: int,
    account_seq_id: int,
    schema_version: str = SCHEMA_VERSION,
) -> str:
    """Encode a FIX 4.4 ExecutionReport drop-copy (35=8) frame."""
    if not order_id or not exec_id or not account_id:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, "order_id, exec_id, and account_id must be non-empty"
        )
    if filled_qty <= 0 or fill_price_micros <= 0 or account_seq_id <= 0:
        raise ContractValidationError(
            ERR_SCHEMA_INVALID, "filled_qty, fill_price_micros, and account_seq_id must be > 0"
        )
    validate_schema_version(schema_version)
    validate_synthetic_ticker(symbol)
    fix_side = _side_to_fix_tag(side)

    fields = [
        (35, "8"),
        (49, "ONPREM-RISK"),
        (56, "DROP-COPY"),
        (34, str(account_seq_id)),
        (37, order_id),
        (17, exec_id),
        (1, account_id),
        (55, symbol),
        (54, fix_side),
        (32, str(filled_qty)),
        (31, str(fill_price_micros)),
        (5001, str(account_seq_id)),
        (5002, schema_version),
    ]
    return _frame_fix44_body(fields)


def decode_fix44_message(raw: str | bytes) -> dict[str, str]:
    """Decode and strictly validate FIX 4.4 BeginString, BodyLength, Checksum, and synthetic ticker."""
    raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    prefix = f"8={FIX_BEGIN_STRING}{SOH}9=".encode("utf-8")
    if not raw_bytes.startswith(prefix):
        raise ValueError("Missing 8=FIX.4.4|9= header")

    soh_byte = ord(SOH)
    len_end = raw_bytes.find(soh_byte, len(prefix))
    if len_end == -1:
        raise ValueError("Missing SOH after BodyLength tag 9")

    declared_len = int(raw_bytes[len(prefix) : len_end].decode("utf-8"))
    body_start = len_end + 1
    trailer_marker = f"{SOH}10=".encode("utf-8")
    trailer_idx = raw_bytes.rfind(trailer_marker, body_start)
    if trailer_idx == -1:
        raise ValueError("Missing 10= checksum trailer")

    body_end = trailer_idx + 1
    actual_len = body_end - body_start
    if actual_len != declared_len:
        raise ValueError(f"BodyLength mismatch: expected {declared_len}, got {actual_len}")

    expected_chk = _compute_fix_checksum(raw_bytes[:body_end])
    trailer = raw_bytes[body_end:]
    if not trailer.startswith(b"10=") or not trailer.endswith(b"\x01"):
        raise ValueError("Malformed 10= checksum trailer")
    actual_chk = trailer[3:-1].decode("utf-8")
    if actual_chk != expected_chk:
        raise ValueError(f"Checksum mismatch: expected {expected_chk}, got {actual_chk}")

    parsed: dict[str, str] = {}
    for token in raw_bytes.decode("utf-8").split(SOH):
        if not token:
            continue
        if "=" not in token:
            raise ValueError(f"Malformed FIX tag-value token: {token!r}")
        tag, val = token.split("=", 1)
        parsed[tag] = val

    if "55" in parsed:
        validate_synthetic_ticker(parsed["55"])
    if "5002" in parsed:
        validate_schema_version(parsed["5002"])
    return parsed


class AccountSequencer:
    """Strictly monotonic per-account account_seq_id sequencer."""

    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    def current_seq(self, account_id: str) -> int:
        return self._counters.get(account_id, 0)

    def next_seq(self, account_id: str) -> int:
        if not isinstance(account_id, str) or not account_id:
            raise ContractValidationError(ERR_SCHEMA_INVALID, "account_id must be a non-empty string")
        nxt = self._counters.get(account_id, 0) + 1
        self._counters[account_id] = nxt
        return nxt

    def record_monotonic_seq(self, account_id: str, seq: int) -> int:
        if not isinstance(account_id, str) or not account_id:
            raise ContractValidationError(ERR_SCHEMA_INVALID, "account_id must be a non-empty string")
        cur = self.current_seq(account_id)
        if seq <= cur:
            raise ValueError(f"Non-monotonic account_seq_id for {account_id!r}: expected > {cur}, got {seq}")
        self._counters[account_id] = seq
        return seq


class HsmPkcs11Signer:
    """Deterministic PKCS#11 HMAC-SHA256 signing adapter that never logs raw key material."""

    def __init__(self, slot_id: int, key_handle: str, secret_bytes: bytes) -> None:
        if slot_id < 0:
            raise ValueError("slot_id must be >= 0")
        if not key_handle:
            raise ValueError("key_handle must be non-empty")
        if not isinstance(secret_bytes, (bytes, bytearray)) or not secret_bytes:
            raise ValueError("secret_bytes must be non-empty bytes")
        self.slot_id = slot_id
        self.key_handle = key_handle
        self._secret_bytes = bytes(secret_bytes)

    def __repr__(self) -> str:
        return (
            f"HsmPkcs11Signer(slot_id={self.slot_id}, key_handle={self.key_handle!r}, "
            "secret_bytes='[REDACTED]')"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def sign(self, payload: bytes) -> str:
        envelope = f"slot={self.slot_id}:handle={self.key_handle}:".encode("utf-8") + payload
        digest = hmac.new(self._secret_bytes, envelope, hashlib.sha256).hexdigest()
        LOGGER.debug("HSM PKCS#11 signed payload using slot=%s key_handle=%s", self.slot_id, self.key_handle)
        return f"pkcs11-sha256-{digest}"

    def verify(self, payload: bytes, signature: str) -> bool:
        expected = self.sign(payload)
        return hmac.compare_digest(expected, signature)


def _is_valid_mfa_digest(digest: str) -> bool:
    return (
        isinstance(digest, str)
        and len(digest) >= 16
        and digest.isascii()
        and digest.startswith(("fido2-", "yubikey-", "webauthn-"))
    )


class RiskCircuitBreaker:
    """Fail-closed < 5 s pre-trade risk circuit breaker with hardware MFA operator reset and 84m WORM audit."""

    def __init__(
        self,
        signer: HsmPkcs11Signer,
        heartbeat_timeout_ms: int = DEFAULT_HEARTBEAT_TIMEOUT_MS,
    ) -> None:
        if isinstance(heartbeat_timeout_ms, bool) or not isinstance(heartbeat_timeout_ms, int):
            raise ValueError("heartbeat_timeout_ms must be an integer")
        if heartbeat_timeout_ms <= 0 or heartbeat_timeout_ms >= MAX_BREAKER_DEADLINE_MS:
            raise ValueError(
                f"heartbeat_timeout_ms must be strictly in 1..{MAX_BREAKER_DEADLINE_MS - 1}, got {heartbeat_timeout_ms}"
            )
        self._signer = signer
        self.heartbeat_timeout_ms = heartbeat_timeout_ms
        self._last_heartbeat_mono = time.monotonic()
        self.state = "ARMED"
        self.sequencer = AccountSequencer()
        self._audit_seq = 0
        self._worm_ledger: list[dict[str, Any]] = []

    @property
    def worm_ledger(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(item) for item in self._worm_ledger)

    def heartbeat(self) -> None:
        if self.state == "ARMED":
            self._last_heartbeat_mono = time.monotonic()

    def _emit_worm_event(self, event_type: str, actor_id: str, reason: str) -> dict[str, Any]:
        self._audit_seq += 1
        ts_ns = time.time_ns()
        canonical = (
            f"{SCHEMA_VERSION}|{WORM_MODE_COMPLIANCE}|{WORM_MIN_RETENTION_MONTHS}|"
            f"{event_type}|{actor_id}|{self._audit_seq}|{reason}|{ts_ns}"
        ).encode("utf-8")
        sig = self._signer.sign(canonical)
        envelope = {
            "schema_version": SCHEMA_VERSION,
            "worm_mode": WORM_MODE_COMPLIANCE,
            "retention_months": WORM_MIN_RETENTION_MONTHS,
            "event_type": event_type,
            "actor_id": actor_id,
            "account_seq_id": self._audit_seq,
            "hsm_signature": sig,
            "reason": reason,
            "tripped_at_unix_ns": ts_ns,
        }
        decode_worm_envelope(envelope)
        self._worm_ledger.append(envelope)
        return dict(envelope)

    def inject_link_loss(self, actor_id: str = "risk-watchdog", reason: str = "LINK_LOSS") -> dict[str, Any]:
        self.state = "TRIPPED"
        return self._emit_worm_event("RISK_BREAKER_TRIP", actor_id, reason)

    def check_deadline(self) -> None:
        if self.state == "ARMED":
            elapsed_ms = (time.monotonic() - self._last_heartbeat_mono) * 1000.0
            if elapsed_ms >= self.heartbeat_timeout_ms:
                self.state = "TRIPPED"
                self._emit_worm_event(
                    "RISK_BREAKER_TRIP",
                    "risk-watchdog",
                    f"HEARTBEAT_TIMEOUT_FAIL_CLOSED_{int(elapsed_ms)}ms",
                )
        if self.state == "TRIPPED":
            raise RiskBreakerHaltError("On-premises risk circuit breaker is TRIPPED (fail-closed)")

    def submit_order(self, order: dict[str, Any]) -> dict[str, Any]:
        self.check_deadline()
        schema_version = order.get("schema_version", SCHEMA_VERSION)
        validate_schema_version(schema_version)
        symbol = validate_synthetic_ticker(order.get("symbol"))
        side = order.get("side")
        if not isinstance(side, str) or side not in ALLOWED_SIDES:
            raise ContractValidationError(ERR_SCHEMA_INVALID, f"Invalid side: {side!r}")
        quantity = order.get("quantity")
        limit_price_micros = order.get("limit_price_micros")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ContractValidationError(ERR_SCHEMA_INVALID, "quantity must be a positive integer")
        if (
            isinstance(limit_price_micros, bool)
            or not isinstance(limit_price_micros, int)
            or limit_price_micros <= 0
        ):
            raise ContractValidationError(
                ERR_SCHEMA_INVALID, "limit_price_micros must be a positive integer"
            )
        account_id = order.get("account_id", "")
        cl_ord_id = order.get("cl_ord_id", "")
        seq_id = self.sequencer.next_seq(account_id)
        fix_frame = encode_fix44_new_order_single(
            cl_ord_id=cl_ord_id,
            account_id=account_id,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price_micros=limit_price_micros,
            account_seq_id=seq_id,
            schema_version=schema_version,
        )
        sig = self._signer.sign(fix_frame.encode("utf-8"))
        return {
            "status": "ACCEPTED",
            "account_id": account_id,
            "account_seq_id": seq_id,
            "symbol": symbol,
            "fix_frame": fix_frame,
            "hsm_signature": sig,
        }

    def reset(
        self,
        *,
        actor_id: str,
        role: str,
        mfa_challenge_digest: str,
        mfa_verified: bool,
    ) -> dict[str, Any]:
        if not actor_id:
            raise ResetForbiddenError("actor_id is required")
        if role != "RISK_PLATFORM_OPERATOR":
            raise ResetForbiddenError("Manual reset strictly restricted to RISK_PLATFORM_OPERATOR")
        if not mfa_verified or not _is_valid_mfa_digest(mfa_challenge_digest):
            raise ResetForbiddenError("Verified hardware-backed MFA assertion is required")

        self.state = "ARMED"
        self._last_heartbeat_mono = time.monotonic()
        return self._emit_worm_event(
            "RISK_BREAKER_RESET",
            actor_id,
            "HARDWARE_MFA_OPERATOR_RESET",
        )
