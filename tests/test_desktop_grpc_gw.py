import importlib.util
import socket
import struct
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GW_DIR = REPO_ROOT / "app" / "desktop-grpc-gw"
SIM_PATH = GW_DIR / "desktop_grpc_sim.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.proto.schemas import (  # noqa: E402
    ERR_PAYLOAD_TOO_LARGE,
    ERR_SCHEMA_INVALID,
    MAX_GRPC_FRAME_BYTES,
    ContractValidationError,
    parse_proto_contract,
)


def _load_sim():
    if not SIM_PATH.is_file():
        raise FileNotFoundError(f"Missing Python protocol mirror: {SIM_PATH}")
    spec = importlib.util.spec_from_file_location("desktop_grpc_sim", str(SIM_PATH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["desktop_grpc_sim"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestDesktopGrpcFilesAndRustParity(unittest.TestCase):
    REQUIRED_FILES = [
        GW_DIR / "Cargo.toml",
        GW_DIR / "Cargo.lock",
        GW_DIR / "src" / "lib.rs",
        GW_DIR / "src" / "main.rs",
        GW_DIR / "src" / "proto_wire.rs",
        GW_DIR / "src" / "backpressure.rs",
        GW_DIR / "src" / "gateway.rs",
        SIM_PATH,
    ]

    def test_required_files_exist_utf8_no_bom_lf(self) -> None:
        for path in self.REQUIRED_FILES:
            with self.subTest(path=str(path)):
                self.assertTrue(path.is_file(), f"Missing required file: {path}")
                raw = path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM forbidden in {path.name}")
                self.assertNotIn(b"\r\n", raw, f"CRLF forbidden in {path.name}")
                raw.decode("utf-8")

    def test_rust_crate_zero_external_deps_and_wire_parity(self) -> None:
        cargo_toml = (GW_DIR / "Cargo.toml").read_text(encoding="utf-8")
        self.assertIn('name = "desktop-grpc-gw"', cargo_toml)
        self.assertIn('edition = "2021"', cargo_toml)
        self.assertIn('license = "Apache-2.0"', cargo_toml)
        deps_section = cargo_toml.split("[dependencies]", 1)[1] if "[dependencies]" in cargo_toml else ""
        non_comment_deps = [
            ln.strip()
            for ln in deps_section.splitlines()
            if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("[")
        ]
        self.assertEqual(non_comment_deps, [], f"Expected zero external deps, found: {non_comment_deps}")

        cargo_lock = (GW_DIR / "Cargo.lock").read_text(encoding="utf-8")
        self.assertIn("version = 3", cargo_lock)
        self.assertIn('name = "desktop-grpc-gw"', cargo_lock)

        all_rs = "\n".join(
            (GW_DIR / "src" / name).read_text(encoding="utf-8")
            for name in ("lib.rs", "main.rs", "proto_wire.rs", "backpressure.rs", "gateway.rs")
        )
        for token in (
            "#[cfg(test)]",
            "9090",
            "10_000",
            "1_048_576",
            "ERR_RISK_HALT",
            "ERR_PAYLOAD_TOO_LARGE",
            "ERR_BACKPRESSURE_SHED",
            "ERR_UI_LAYOUT_FORBIDDEN",
            "READ_ONLY_FALLBACK",
            "ResumeFromSeq",
            "OrderIntent",
            "ExecutionFill",
            "BookDelta",
        ):
            self.assertIn(token, all_rs, f"Missing Rust parity token: {token}")

        proto_text = (REPO_ROOT / "app" / "proto" / "trading" / "v1" / "trading.proto").read_text(
            encoding="utf-8"
        )
        parsed = parse_proto_contract(proto_text)
        self.assertEqual(parsed["package"], "trading.v1")
        for msg_name, fields in parsed["messages"].items():
            for fname, fmeta in fields.items():
                self.assertIn(
                    str(fmeta["number"]),
                    all_rs,
                    f"Missing field number {fmeta['number']} for {msg_name}.{fname} in Rust source",
                )


class TestDesktopGrpcNormal(unittest.TestCase):
    def test_normal_protobuf_wire_roundtrip_and_tcp_framing(self) -> None:
        sim = _load_sim()
        intent = {
            "schema_version": "1.0.0",
            "idempotency_key": "desk-idem-001",
            "account_id": "acct-desk-01",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 250,
            "limit_price_micros": 142_500_000,
            "channel": "DESKTOP",
            "app_check_digest": "",
        }
        wire = sim.encode_order_intent_wire(intent)
        decoded = sim.decode_order_intent_wire(wire)
        self.assertEqual(decoded, intent)

        framed = sim.frame_grpc_message(wire)
        self.assertEqual(framed[0], 0)
        self.assertEqual(struct.unpack(">I", framed[1:5])[0], len(wire))
        self.assertEqual(sim.unframe_grpc_message(framed), wire)

        with sim.LoopbackGrpcServer() as srv:
            with socket.create_connection(("127.0.0.1", srv.port), timeout=3.0) as conn:
                conn.sendall(framed)
                resp_hdr = conn.recv(5)
                self.assertEqual(len(resp_hdr), 5)
                compressed, resp_len = struct.unpack(">BI", resp_hdr)
                self.assertEqual(compressed, 0)
                resp_body = b""
                while len(resp_body) < resp_len:
                    chunk = conn.recv(resp_len - len(resp_body))
                    self.assertTrue(chunk)
                    resp_body += chunk
                fill = sim.decode_execution_fill_wire(resp_body)
                self.assertEqual(fill["symbol"], "ACME")
                self.assertEqual(fill["filled_qty"], 250)
                self.assertGreaterEqual(fill["account_seq_id"], 1)

    def test_normal_resume_from_seq_zero_missed_fills_anycast_failover(self) -> None:
        sim = _load_sim()
        cluster = sim.AnycastGatewayCluster(failover_budget_ms=30_000)

        for idx in range(1, 6):
            cluster.submit_order(
                {
                    "schema_version": "1.0.0",
                    "idempotency_key": f"idem-{idx:03d}",
                    "account_id": "acct-desk-02",
                    "symbol": "NOVA",
                    "side": "BUY",
                    "quantity": 10 * idx,
                    "limit_price_micros": 99_000_000,
                    "channel": "DESKTOP",
                    "app_check_digest": "",
                }
            )

        # Client saw seq 1..2 before Anycast failover; 3..5 occurred during/before reconnect
        failover_ms = cluster.trigger_anycast_failover(simulated_reroute_ms=420)
        self.assertLess(failover_ms, 30_000)

        replayed = cluster.resume_from_seq(
            {
                "schema_version": "1.0.0",
                "account_id": "acct-desk-02",
                "last_seen_seq": 2,
            }
        )
        self.assertEqual([f["account_seq_id"] for f in replayed], [3, 4, 5])

        # Submitting after failover continues monotonically from seq 6
        fill6 = cluster.submit_order(
            {
                "schema_version": "1.0.0",
                "idempotency_key": "idem-006",
                "account_id": "acct-desk-02",
                "symbol": "GLOB",
                "side": "SELL",
                "quantity": 15,
                "limit_price_micros": 50_000_000,
                "channel": "DESKTOP",
                "app_check_digest": "",
            }
        )
        self.assertEqual(fill6["account_seq_id"], 6)

    def test_normal_book_delta_wire_roundtrip_and_mongo_psc_healthy(self) -> None:
        sim = _load_sim()
        delta = {
            "schema_version": "1.0.0",
            "frame_type": "BOOK_DELTA",
            "symbol": "VRTX-SIM",
            "account_seq_id": 42,
            "changed_levels": [
                {"side": "BID", "level": 0, "price_micros": 120_000_000, "size": 500},
                {"side": "ASK", "level": 1, "price_micros": 120_500_000, "size": 300},
            ],
            "snapshot_bytes": 4096,
            "delta_bytes": 128,
        }
        wire = sim.encode_book_delta_wire(delta)
        decoded = sim.decode_book_delta_wire(wire)
        self.assertEqual(decoded, delta)

        gw = sim.DesktopGrpcGateway()
        ws = gw.get_workspace_layout("acct-desk-03")
        self.assertEqual(ws["mode"], "LIVE_PSC")
        self.assertFalse(ws["stale"])


class TestDesktopGrpcEdge(unittest.TestCase):
    def test_edge_max_queue_10000_overflow_sheds_429(self) -> None:
        sim = _load_sim()
        queue = sim.BoundedOrderQueue(max_queue=10_000)
        self.assertEqual(queue.max_queue, 10_000)
        for i in range(10_000):
            queue.enqueue(f"ord-{i}")
        self.assertEqual(len(queue), 10_000)

        with self.assertRaises(sim.BackpressureShedError) as ctx:
            queue.enqueue("ord-overflow")
        self.assertIn(ctx.exception.http_status, (429, 503))
        self.assertEqual(ctx.exception.code, "ERR_BACKPRESSURE_SHED")

        # Draining one slot allows enqueue again
        self.assertEqual(queue.dequeue(), "ord-0")
        queue.enqueue("ord-10000")
        self.assertEqual(len(queue), 10_000)

    def test_edge_additive_v1_1_unknown_wire_fields_ignored(self) -> None:
        sim = _load_sim()
        base_intent = {
            "schema_version": "1.1.0",
            "idempotency_key": "desk-v11-001",
            "account_id": "acct-v11",
            "symbol": "ACME",
            "side": "SELL",
            "quantity": 50,
            "limit_price_micros": 210_000_000,
            "channel": "DESKTOP",
            "app_check_digest": "",
        }
        wire = sim.encode_order_intent_wire(base_intent)
        # Append unknown additive v1.1 fields: tag 99 (varint=777) and tag 100 (length-delimited string)
        unknown_varint = sim.encode_varint((99 << 3) | 0) + sim.encode_varint(777)
        extra_bytes = b"desk-v11-metadata"
        unknown_ld = (
            sim.encode_varint((100 << 3) | 2) + sim.encode_varint(len(extra_bytes)) + extra_bytes
        )
        decoded = sim.decode_order_intent_wire(wire + unknown_varint + unknown_ld)
        self.assertEqual(decoded, base_intent)

        # Major version v2.0.0 must be rejected
        bad_intent = dict(base_intent, schema_version="2.0.0")
        with self.assertRaises(ContractValidationError) as ctx:
            sim.encode_order_intent_wire(bad_intent)
        self.assertEqual(ctx.exception.code, ERR_SCHEMA_INVALID)

    def test_edge_mongo_psc_outage_readonly_fallback_orders_unaffected(self) -> None:
        sim = _load_sim()
        gw = sim.DesktopGrpcGateway()
        gw.seed_workspace_cache("acct-psc", {"grid": "4x4", "theme": "dark"})
        gw.set_mongo_psc_available(False)

        ws = gw.get_workspace_layout("acct-psc")
        self.assertEqual(ws["mode"], "READ_ONLY_FALLBACK")
        self.assertTrue(ws["stale"])
        self.assertEqual(ws["layout"]["grid"], "4x4")

        # Orders must continue unaffected during MongoDB PSC outage
        fill = gw.submit_order(
            {
                "schema_version": "1.0.0",
                "idempotency_key": "idem-psc-outage-1",
                "account_id": "acct-psc",
                "symbol": "NOVA",
                "side": "BUY",
                "quantity": 25,
                "limit_price_micros": 101_000_000,
                "channel": "DESKTOP",
                "app_check_digest": "",
            }
        )
        self.assertEqual(fill["symbol"], "NOVA")
        self.assertEqual(fill["account_seq_id"], 1)


class TestDesktopGrpcAdversarial(unittest.TestCase):
    def test_adversarial_oversized_grpc_frame_rejected(self) -> None:
        sim = _load_sim()
        oversized = b"A" * (MAX_GRPC_FRAME_BYTES + 1)
        with self.assertRaises(ContractValidationError) as ctx:
            sim.frame_grpc_message(oversized)
        self.assertEqual(ctx.exception.code, ERR_PAYLOAD_TOO_LARGE)

        bad_header = struct.pack(">BI", 0, MAX_GRPC_FRAME_BYTES + 1) + b"x"
        with self.assertRaises(ContractValidationError) as ctx2:
            sim.unframe_grpc_message(bad_header)
        self.assertEqual(ctx2.exception.code, ERR_PAYLOAD_TOO_LARGE)

        # Verify Rust gateway.rs enforces MAX_GRPC_FRAME_BYTES before allocating TCP buffer
        gateway_rs = (GW_DIR / "src" / "gateway.rs").read_text(encoding="utf-8")
        guard_idx = gateway_rs.index("len > MAX_GRPC_FRAME_BYTES")
        alloc_idx = gateway_rs.index("Vec::with_capacity(5 + len)")
        self.assertLess(guard_idx, alloc_idx)

        # Verify LoopbackGrpcServer rejects adversarial 100 MiB header immediately without body
        with sim.LoopbackGrpcServer() as srv:
            with socket.create_connection(("127.0.0.1", srv.port), timeout=2.0) as conn:
                conn.sendall(struct.pack(">BI", 0, 100 * 1024 * 1024))
                resp_hdr = conn.recv(5)
                self.assertEqual(len(resp_hdr), 5)
                _, resp_len = struct.unpack(">BI", resp_hdr)
                resp_body = conn.recv(resp_len)
                self.assertIn(b"ERR_PAYLOAD_TOO_LARGE", resp_body)

    def test_adversarial_risk_breaker_trip_fails_closed_503(self) -> None:
        sim = _load_sim()
        gw = sim.DesktopGrpcGateway()
        gw.trip_risk_breaker("HEARTBEAT_TIMEOUT_EXCEEDED")

        with self.assertRaises(sim.RiskHaltError) as ctx:
            gw.submit_order(
                {
                    "schema_version": "1.0.0",
                    "idempotency_key": "idem-halted-001",
                    "account_id": "acct-halt",
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 10,
                    "limit_price_micros": 100_000_000,
                    "channel": "DESKTOP",
                    "app_check_digest": "",
                }
            )
        self.assertEqual(ctx.exception.http_status, 503)
        self.assertEqual(ctx.exception.code, "ERR_RISK_HALT")

    def test_adversarial_ui_layout_injection_rejected_and_zero_spanner_bytes(self) -> None:
        sim = _load_sim()
        gw = sim.DesktopGrpcGateway()
        injected = {
            "schema_version": "1.0.0",
            "idempotency_key": "idem-ui-inject-001",
            "account_id": "acct-ui",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 10,
            "limit_price_micros": 100_000_000,
            "channel": "DESKTOP",
            "app_check_digest": "",
            "ui_layout": {"panels": ["chart", "ladder"]},
        }
        with self.assertRaises(ContractValidationError) as ctx:
            gw.submit_order(injected)
        self.assertEqual(ctx.exception.code, "ERR_UI_LAYOUT_FORBIDDEN")

        clean_order = {
            "schema_version": "1.0.0",
            "idempotency_key": "idem-clean-001",
            "account_id": "acct-ui",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 10,
            "limit_price_micros": 100_000_000,
            "channel": "DESKTOP",
            "app_check_digest": "",
        }
        spanner_record = gw.build_spanner_order_record(clean_order)
        self.assertEqual(spanner_record["ui_layout_bytes"], 0)
        self.assertNotIn("ui_layout", spanner_record)

        # Invalid ticker rejected
        bad_ticker = dict(clean_order, symbol="UNLISTED")
        with self.assertRaises(ContractValidationError) as ctx2:
            gw.submit_order(bad_ticker)
        self.assertEqual(ctx2.exception.code, ERR_SCHEMA_INVALID)


if __name__ == "__main__":
    unittest.main()
