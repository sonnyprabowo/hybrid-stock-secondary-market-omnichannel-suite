import json
import unittest
from pathlib import Path

from app.proto.schemas import (
    ALLOWED_SYNTHETIC_TICKERS,
    ERR_ATTEST_FAIL,
    ERR_PAYLOAD_TOO_LARGE,
    ERR_SCHEMA_INVALID,
    MAX_GRPC_FRAME_BYTES,
    MAX_REST_PAYLOAD_BYTES,
    ContractValidationError,
    compute_delta_reduction_pct,
    decode_delta_frame,
    decode_execution_fill,
    decode_order_intent,
    decode_resume_from_seq,
    decode_worm_envelope,
    parse_proto_contract,
    validate_payload_size,
    validate_synthetic_ticker,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
PROTO_PATH = REPO_ROOT / "app" / "proto" / "trading" / "v1" / "trading.proto"


class TestProtoSchemasNormal(unittest.TestCase):
    def test_proto_file_defines_required_messages_and_service(self) -> None:
        self.assertTrue(PROTO_PATH.is_file(), f"Missing proto file: {PROTO_PATH}")
        raw = PROTO_PATH.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "trading.proto must not have UTF-8 BOM")
        self.assertNotIn(b"\r\n", raw, "trading.proto must use LF line endings")

        parsed = parse_proto_contract(raw.decode("utf-8"))
        self.assertEqual(parsed["syntax"], "proto3")
        self.assertEqual(parsed["package"], "trading.v1")

        required_messages = (
            "OrderIntent",
            "ExecutionFill",
            "ResumeFromSeq",
            "BookDelta",
            "RiskBreakerEvent",
        )
        for msg_name in required_messages:
            self.assertIn(msg_name, parsed["messages"], f"Missing message {msg_name}")
            fields = parsed["messages"][msg_name]
            self.assertIn("schema_version", fields)
            self.assertEqual(fields["schema_version"]["type"], "string")
            self.assertEqual(fields["schema_version"]["number"], 1)

        self.assertIn("TradingGateway", parsed["services"])
        rpcs = parsed["services"]["TradingGateway"]
        for rpc_name in ("SubmitOrder", "StreamBook", "StreamFills", "ResumeFills"):
            self.assertIn(rpc_name, rpcs, f"Missing RPC {rpc_name}")

    def test_valid_order_intent_web_and_mobile(self) -> None:
        web_intent = {
            "schema_version": "1.0.0",
            "idempotency_key": "idem-acme-20261203-001",
            "account_id": "acct-trader-001",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 100,
            "limit_price_micros": 142500000,
            "channel": "WEB",
        }
        decoded_web = decode_order_intent(web_intent)
        self.assertEqual(decoded_web["symbol"], "ACME")
        self.assertEqual(decoded_web["quantity"], 100)

        mobile_intent = {
            "schema_version": "1.0.0",
            "idempotency_key": "idem-vrtx-20261203-002",
            "account_id": "acct-trader-002",
            "symbol": "VRTX-SIM",
            "side": "SELL",
            "quantity": 50,
            "limit_price_micros": 98250000,
            "channel": "MOBILE",
            "app_check_digest": "appcheck-sha256-deadbeef",
        }
        decoded_mob = decode_order_intent(mobile_intent)
        self.assertEqual(decoded_mob["channel"], "MOBILE")
        self.assertEqual(decoded_mob["app_check_digest"], "appcheck-sha256-deadbeef")

    def test_valid_execution_fill_and_resume_from_seq(self) -> None:
        fill = {
            "schema_version": "1.0.0",
            "account_seq_id": 1042,
            "order_id": "ord-001",
            "symbol": "NOVA",
            "filled_qty": 100,
            "fill_price_micros": 142500000,
            "hsm_signature": "pkcs11-sha256-abcd",
            "executed_at_unix_ns": 1733260000000000000,
        }
        decoded_fill = decode_execution_fill(fill)
        self.assertEqual(decoded_fill["account_seq_id"], 1042)

        resume = {
            "schema_version": "1.0.0",
            "account_id": "acct-trader-001",
            "last_seen_seq": 1041,
        }
        decoded_resume = decode_resume_from_seq(resume)
        self.assertEqual(decoded_resume["last_seen_seq"], 1041)

    def test_valid_delta_frame_and_reduction_pct(self) -> None:
        frame = {
            "schema_version": "1.0.0",
            "frame_type": "BOOK_DELTA",
            "symbol": "GLOB",
            "account_seq_id": 1042,
            "changed_levels": [
                {"side": "BID", "level": 0, "price_micros": 142500000, "size": 300}
            ],
            "snapshot_bytes": 1240,
            "delta_bytes": 218,
        }
        decoded = decode_delta_frame(frame)
        self.assertEqual(decoded["symbol"], "GLOB")
        reduction = compute_delta_reduction_pct(
            decoded["snapshot_bytes"], decoded["delta_bytes"]
        )
        self.assertGreaterEqual(reduction, 75.0)
        self.assertGreaterEqual(compute_delta_reduction_pct(1000, 300), 70.0)

    def test_valid_worm_compliance_envelope(self) -> None:
        envelope = {
            "schema_version": "1.0.0",
            "worm_mode": "COMPLIANCE",
            "retention_months": 84,
            "event_type": "RISK_BREAKER_RESET",
            "actor_id": "op-mfa-001",
            "account_seq_id": 1043,
            "hsm_signature": "pkcs11-sha256-hex",
        }
        decoded = decode_worm_envelope(envelope)
        self.assertEqual(decoded["worm_mode"], "COMPLIANCE")
        self.assertEqual(decoded["retention_months"], 84)


class TestProtoSchemasEdge(unittest.TestCase):
    def test_additive_v1_1_payload_decodes_on_v1_0_reader(self) -> None:
        v1_1_intent = {
            "schema_version": "1.1.0",
            "idempotency_key": "idem-acme-v11-001",
            "account_id": "acct-trader-001",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 10,
            "limit_price_micros": 50000000,
            "channel": "DESKTOP",
            "future_routing_hint": "edge-us-east",
            "future_flags": {"canary": True},
        }
        decoded = decode_order_intent(v1_1_intent)
        self.assertEqual(decoded["schema_version"], "1.1.0")
        self.assertEqual(decoded["symbol"], "ACME")
        self.assertNotIn("future_routing_hint", decoded)

        v1_1_worm = {
            "schema_version": "1.1.0",
            "worm_mode": "COMPLIANCE",
            "retention_months": 84,
            "event_type": "ORDER_ACCEPTED",
            "actor_id": "svc-engine-01",
            "account_seq_id": 1050,
            "hsm_signature": "pkcs11-sha256-v11",
            "extra_audit_tag": "region-a",
        }
        decoded_worm = decode_worm_envelope(v1_1_worm)
        self.assertEqual(decoded_worm["account_seq_id"], 1050)
        self.assertNotIn("extra_audit_tag", decoded_worm)

    def test_exact_rest_64kib_and_grpc_1mib_boundaries(self) -> None:
        exact_rest = b"x" * MAX_REST_PAYLOAD_BYTES
        self.assertEqual(validate_payload_size(exact_rest, "REST"), MAX_REST_PAYLOAD_BYTES)

        exact_grpc = b"y" * MAX_GRPC_FRAME_BYTES
        self.assertEqual(validate_payload_size(exact_grpc, "GRPC"), MAX_GRPC_FRAME_BYTES)

    def test_all_allowed_synthetic_tickers_accepted(self) -> None:
        self.assertEqual(
            ALLOWED_SYNTHETIC_TICKERS,
            frozenset({"ACME", "NOVA", "GLOB", "VRTX-SIM"}),
        )
        for ticker in ALLOWED_SYNTHETIC_TICKERS:
            self.assertEqual(validate_synthetic_ticker(ticker), ticker)


class TestProtoSchemasAdversarial(unittest.TestCase):
    def test_real_tickers_rejected_with_err_schema_invalid(self) -> None:
        real_ticker_a = "AA" + "PL"
        real_ticker_b = "MS" + "FT"
        for bad_symbol in (real_ticker_a, real_ticker_b, "", "acme", "UNKNOWN"):
            with self.subTest(bad_symbol=bad_symbol):
                with self.assertRaises(ContractValidationError) as ctx:
                    validate_synthetic_ticker(bad_symbol)
                self.assertEqual(ctx.exception.code, ERR_SCHEMA_INVALID)

    def test_over_limit_rest_and_grpc_payloads_rejected(self) -> None:
        with self.assertRaises(ContractValidationError) as rest_ctx:
            validate_payload_size(b"x" * (MAX_REST_PAYLOAD_BYTES + 1), "REST")
        self.assertEqual(rest_ctx.exception.code, ERR_PAYLOAD_TOO_LARGE)

        with self.assertRaises(ContractValidationError) as grpc_ctx:
            validate_payload_size(b"y" * (MAX_GRPC_FRAME_BYTES + 1), "GRPC")
        self.assertEqual(grpc_ctx.exception.code, ERR_PAYLOAD_TOO_LARGE)

    def test_mobile_missing_app_check_digest_rejected(self) -> None:
        payload = {
            "schema_version": "1.0.0",
            "idempotency_key": "idem-mob-no-attest",
            "account_id": "acct-mob-001",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 10,
            "limit_price_micros": 1000000,
            "channel": "MOBILE",
        }
        with self.assertRaises(ContractValidationError) as ctx:
            decode_order_intent(payload)
        self.assertEqual(ctx.exception.code, ERR_ATTEST_FAIL)

    def test_breaking_v2_or_missing_schema_version_rejected(self) -> None:
        for bad_ver in ("2.0.0", "2.1.3", "", "v1", "1.0"):
            with self.subTest(bad_ver=bad_ver):
                payload = {
                    "schema_version": bad_ver,
                    "account_id": "acct-001",
                    "last_seen_seq": 10,
                }
                with self.assertRaises(ContractValidationError) as ctx:
                    decode_resume_from_seq(payload)
                self.assertEqual(ctx.exception.code, ERR_SCHEMA_INVALID)

    def test_worm_retention_below_84_months_rejected(self) -> None:
        bad_worm = {
            "schema_version": "1.0.0",
            "worm_mode": "COMPLIANCE",
            "retention_months": 83,
            "event_type": "RISK_BREAKER_RESET",
            "actor_id": "op-mfa-001",
            "account_seq_id": 1043,
            "hsm_signature": "pkcs11-sha256-hex",
        }
        with self.assertRaises(ContractValidationError) as ctx:
            decode_worm_envelope(bad_worm)
        self.assertEqual(ctx.exception.code, ERR_SCHEMA_INVALID)

    def test_non_positive_qty_price_or_bad_idempotency_rejected(self) -> None:
        base = {
            "schema_version": "1.0.0",
            "idempotency_key": "idem-valid-001",
            "account_id": "acct-001",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 10,
            "limit_price_micros": 1000000,
            "channel": "WEB",
        }
        for mut in (
            {"quantity": 0},
            {"quantity": -5},
            {"quantity": True},
            {"limit_price_micros": 0},
            {"idempotency_key": ""},
            {"idempotency_key": "a" * 129},
        ):
            bad = dict(base, **mut)
            with self.subTest(mut=mut):
                with self.assertRaises(ContractValidationError) as ctx:
                    decode_order_intent(json.dumps(bad))
                self.assertEqual(ctx.exception.code, ERR_SCHEMA_INVALID)


if __name__ == "__main__":
    unittest.main()
