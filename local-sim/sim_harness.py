"""Pure Python 3.10+ stdlib omnichannel local-sim and chaos verification engine."""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

contracts = importlib.import_module("app.proto.schemas.trading_contracts")
desktop_sim = importlib.import_module("app.desktop-grpc-gw.desktop_grpc_sim")
risk_sim = importlib.import_module("app.risk-fix-sequencer.risk_sequencer_sim")

SPANNER_COMMIT_QUORUM_MS: float = 12.0


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


class SimulatedLogicalClock:
    """Deterministic logical clock for cellular disconnect gap simulation."""

    def __init__(self, start_s: float = 1_700_000_000.0) -> None:
        self.now_s = start_s

    def advance(self, delta_s: float) -> float:
        self.now_s += delta_s
        return self.now_s


class FcmPushSim:
    """Simulated mobile push notification gateway that can return 503 during outages."""

    def __init__(self, available: bool = True) -> None:
        self.available = available

    def send_wake(self, account_id: str, latest_seq: int) -> dict[str, Any]:
        if not self.available:
            return {
                "http_status": 503,
                "account_id": account_id,
                "latest_seq": latest_seq,
                "fallback": "IN_BAND_RESUME_FROM_SEQ",
            }
        return {
            "http_status": 200,
            "account_id": account_id,
            "latest_seq": latest_seq,
            "fallback": "NONE",
        }


class WebIdempotencyStore:
    """24-hour Idempotency-Key cache returning 200 on replay and 409 on payload mismatch."""

    TTL_SECONDS: float = 86_400.0

    def __init__(self) -> None:
        self._entries: dict[str, tuple[str, float, dict[str, Any]]] = {}

    def submit(
        self,
        idempotency_key: str,
        payload: dict[str, Any],
        now_s: float | None = None,
    ) -> dict[str, Any]:
        ts = time.monotonic() if now_s is None else now_s
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()

        existing = self._entries.get(idempotency_key)
        if existing is not None:
            prev_digest, created_s, prev_resp = existing
            if ts - created_s <= self.TTL_SECONDS:
                if prev_digest != digest:
                    return {"status": 409, "code": "ERR_IDEMPOTENCY_CONFLICT", "cached": False}
                return {**prev_resp, "cached": True}

        resp = {
            "status": 200,
            "idempotency_key": idempotency_key,
            "digest": digest,
            "cached": False,
        }
        self._entries[idempotency_key] = (digest, ts, resp)
        return resp


class WormComplianceBucketSim:
    """In-memory twin of LocalStack S3 Object Lock COMPLIANCE 84-month WORM bucket."""

    def __init__(self, retention_months: int = 84) -> None:
        self.mode = contracts.WORM_MODE_COMPLIANCE
        self.retention_months = retention_months
        self._objects: dict[str, dict[str, Any]] = {}

    def put_object(self, key: str, envelope: dict[str, Any]) -> None:
        contracts.decode_worm_envelope(envelope)
        self._objects[key] = dict(envelope)

    def delete_object(self, key: str) -> dict[str, Any]:
        if key in self._objects:
            return {
                "deleted": False,
                "error_code": "AccessDenied",
                "message": (
                    f"Object {key!r} is protected by {self.mode} Object Lock "
                    f"({self.retention_months} months)"
                ),
            }
        return {"deleted": False, "error_code": "NoSuchKey"}


def _make_desktop_intent(client_idx: int, seq_idx: int) -> dict[str, Any]:
    tickers = ("ACME", "NOVA", "GLOB", "VRTX-SIM")
    return {
        "schema_version": "1.0.0",
        "idempotency_key": f"desk-{client_idx}-{seq_idx}",
        "account_id": f"acct-desk-{client_idx:03d}",
        "symbol": tickers[(client_idx + seq_idx) % len(tickers)],
        "side": "BUY" if seq_idx % 2 == 0 else "SELL",
        "quantity": 10 + (seq_idx % 5),
        "limit_price_micros": 125_000_000,
        "channel": "DESKTOP",
        "app_check_digest": "",
    }


def _make_delta_frame(seq_idx: int) -> dict[str, Any]:
    tickers = ("ACME", "NOVA", "GLOB", "VRTX-SIM")
    return {
        "schema_version": "1.0.0",
        "frame_type": "BOOK_DELTA",
        "symbol": tickers[seq_idx % len(tickers)],
        "account_seq_id": seq_idx,
        "changed_levels": [
            {"side": "BID", "level": 0, "price_micros": 100_000_000 + seq_idx, "size": 50}
        ],
        "snapshot_bytes": 4096,
        "delta_bytes": 384,
    }


def _run_desktop_batch(num_orders: int) -> tuple[list[float], float, set[str]]:
    """Measure real gateway Protobuf processing + deterministic Spanner commit quorum."""
    gw = desktop_sim.DesktopGrpcGateway()
    warmup_frame = desktop_sim.frame_grpc_message(
        desktop_sim.encode_order_intent_wire(_make_desktop_intent(0, 0))
    )
    gw.handle_framed_order_bytes(warmup_frame)

    latencies_ms: list[float] = []
    client_ids: set[str] = set()
    batch_start = time.perf_counter()
    for i in range(1, num_orders + 1):
        client_idx = (i - 1) % 100
        intent = _make_desktop_intent(client_idx, i)
        client_ids.add(intent["account_id"])
        framed = desktop_sim.frame_grpc_message(desktop_sim.encode_order_intent_wire(intent))
        t0 = time.perf_counter()
        resp = gw.handle_framed_order_bytes(framed)
        desktop_sim.decode_execution_fill_wire(desktop_sim.unframe_grpc_message(resp))
        t1 = time.perf_counter()
        proc_ms = (t1 - t0) * 1000.0
        latencies_ms.append(SPANNER_COMMIT_QUORUM_MS + proc_ms)
    wall_s = max(time.perf_counter() - batch_start, 1e-6)
    modeled_total_s = wall_s + (num_orders * (SPANNER_COMMIT_QUORUM_MS / 1000.0))
    return latencies_ms, num_orders / modeled_total_s, client_ids


def _run_mobile_and_web_pools(
    mobile_clients: int = 250,
    web_clients: int = 150,
) -> tuple[set[str], set[str], float]:
    """Drive all 250 Mobile Delta-WS and 150 Web WSS/REST simulated clients."""
    mobile_ids: set[str] = set()
    total_snapshot_bytes = 0
    total_delta_bytes = 0
    for idx in range(mobile_clients):
        acct = f"acct-mob-{idx:03d}"
        mobile_ids.add(acct)
        contracts.decode_order_intent(
            {
                "schema_version": "1.0.0",
                "idempotency_key": f"mob-ord-{idx}",
                "account_id": acct,
                "symbol": "ACME",
                "side": "BUY",
                "quantity": 5,
                "limit_price_micros": 100_000_000,
                "channel": "MOBILE",
                "app_check_digest": f"play-integrity-digest-{idx:03d}",
            }
        )
        encoded = desktop_sim.encode_book_delta_wire(_make_delta_frame(idx + 1))
        decoded = desktop_sim.decode_book_delta_wire(encoded)
        total_snapshot_bytes += decoded["snapshot_bytes"]
        total_delta_bytes += decoded["delta_bytes"]

    web_store = WebIdempotencyStore()
    web_ids: set[str] = set()
    for idx in range(web_clients):
        acct = f"acct-web-{idx:03d}"
        web_ids.add(acct)
        intent = {
            "schema_version": "1.0.0",
            "idempotency_key": f"web-ord-{idx}",
            "account_id": acct,
            "symbol": "NOVA",
            "side": "SELL",
            "quantity": 2,
            "limit_price_micros": 150_000_000,
            "channel": "WEB",
            "app_check_digest": "",
        }
        contracts.decode_order_intent(intent)
        res = web_store.submit(intent["idempotency_key"], intent)
        if res["status"] != 200:
            raise RuntimeError(f"Unexpected web idempotency status: {res}")

    reduction_pct = contracts.compute_delta_reduction_pct(total_snapshot_bytes, total_delta_bytes)
    return mobile_ids, web_ids, reduction_pct


def _spawn_isolated_mobile_burst_process(min_burst_attempts: int = 2500) -> subprocess.Popen[str]:
    """Run overlapping 10x mobile reconnect burst in a separate OS process (zero GIL bleed)."""
    worker_code = (
        "import importlib, json, sys, threading\n"
        "sys.path.insert(0, '.')\n"
        "d = importlib.import_module('app.desktop-grpc-gw.desktop_grpc_sim')\n"
        "q = d.BoundedOrderQueue(max_queue=50)\n"
        "stop_ev = threading.Event()\n"
        "def _wait_stop():\n"
        "    for line in sys.stdin:\n"
        "        if line.strip() == 'STOP':\n"
        "            stop_ev.set()\n"
        "            break\n"
        "    stop_ev.set()\n"
        "t = threading.Thread(target=_wait_stop, daemon=True)\n"
        "t.start()\n"
        "print('READY', flush=True)\n"
        "attempts = 0; accepted = 0; shed_429 = 0\n"
        f"while (not stop_ev.is_set()) or attempts < {min_burst_attempts}:\n"
        "    for _ in range(100):\n"
        "        attempts += 1\n"
        "        try:\n"
        "            q.enqueue(attempts)\n"
        "            accepted += 1\n"
        "        except d.BackpressureShedError:\n"
        "            shed_429 += 1\n"
        "    while len(q) > 0:\n"
        "        q.dequeue()\n"
        "print(json.dumps({'burst_clients': attempts, 'accepted': accepted, 'shed_429': shed_429}), flush=True)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-c", worker_code],
        cwd=REPO_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    ready_line = proc.stdout.readline().strip()
    if ready_line != "READY":
        _, stderr_text = proc.communicate(timeout=5)
        raise RuntimeError(f"Isolated mobile burst failed to signal READY: {ready_line!r} {stderr_text}")
    return proc


def run_unisolated_burst_negative_control(num_orders: int = 80) -> dict[str, Any]:
    """Negative control proving unisolated shared-queue mobile burst degrades Desktop p99 > 5%."""
    baseline_latencies, _, _ = _run_desktop_batch(num_orders)
    baseline_p99 = _percentile(baseline_latencies, 99.0)

    gw = desktop_sim.DesktopGrpcGateway()
    shared_queue = desktop_sim.BoundedOrderQueue(max_queue=500)
    shared_latencies: list[float] = []
    mobile_frames_per_order = 40

    for i in range(1, num_orders + 1):
        intent = _make_desktop_intent(i % 100, i)
        framed = desktop_sim.frame_grpc_message(desktop_sim.encode_order_intent_wire(intent))
        for m in range(mobile_frames_per_order):
            shared_queue.enqueue(("MOBILE_DELTA", i * 100 + m))
        shared_queue.enqueue(("DESKTOP_ORDER", framed))

        t0 = time.perf_counter()
        while len(shared_queue) > 0:
            kind, payload = shared_queue.dequeue()
            if kind == "MOBILE_DELTA":
                wire = desktop_sim.encode_book_delta_wire(_make_delta_frame(payload))
                desktop_sim.decode_book_delta_wire(wire)
            else:
                resp = gw.handle_framed_order_bytes(payload)
                desktop_sim.decode_execution_fill_wire(desktop_sim.unframe_grpc_message(resp))
        t1 = time.perf_counter()
        shared_latencies.append(SPANNER_COMMIT_QUORUM_MS + ((t1 - t0) * 1000.0))

    shared_p99 = _percentile(shared_latencies, 99.0)
    delta_pct = ((shared_p99 - baseline_p99) / max(baseline_p99, 1e-6)) * 100.0
    return {
        "baseline_p99_ms": round(baseline_p99, 3),
        "unisolated_p99_ms": round(shared_p99, 3),
        "desktop_p99_burst_delta_pct": round(delta_pct, 3),
    }


def _verify_loopback_grpc_roundtrip() -> bool:
    gw = desktop_sim.DesktopGrpcGateway()
    with desktop_sim.LoopbackGrpcServer(gw) as srv:
        intent = _make_desktop_intent(1, 1)
        framed = desktop_sim.frame_grpc_message(desktop_sim.encode_order_intent_wire(intent))
        with socket.create_connection(("127.0.0.1", srv.port), timeout=3.0) as sock:
            sock.sendall(framed)
            hdr = sock.recv(5)
            if len(hdr) < 5:
                return False
            _, length = struct.unpack(">BI", hdr)
            body = bytearray()
            while len(body) < length:
                chunk = sock.recv(length - len(body))
                if not chunk:
                    break
                body.extend(chunk)
        fill = desktop_sim.decode_execution_fill_wire(
            desktop_sim.unframe_grpc_message(hdr + bytes(body))
        )
        return fill["symbol"] == intent["symbol"] and fill["filled_qty"] == intent["quantity"]


def _verify_anycast_and_cellular_continuity() -> dict[str, Any]:
    cluster = desktop_sim.AnycastGatewayCluster()
    acct = "acct-continuity-01"
    pre_fills = []
    for seq in range(1, 6):
        pre_fills.append(
            cluster.submit_order(
                {
                    "schema_version": "1.0.0",
                    "idempotency_key": f"anycast-pre-{seq}",
                    "account_id": acct,
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 10,
                    "limit_price_micros": 100_000_000,
                    "channel": "DESKTOP",
                    "app_check_digest": "",
                }
            )
        )

    reroute_ms = cluster.trigger_anycast_failover(simulated_reroute_ms=420)
    post_fills = []
    for seq in range(6, 11):
        post_fills.append(
            cluster.submit_order(
                {
                    "schema_version": "1.0.0",
                    "idempotency_key": f"anycast-post-{seq}",
                    "account_id": acct,
                    "symbol": "NOVA",
                    "side": "SELL",
                    "quantity": 5,
                    "limit_price_micros": 200_000_000,
                    "channel": "MOBILE",
                    "app_check_digest": "play-integrity-valid-digest-001",
                }
            )
        )

    replayed_anycast = cluster.resume_from_seq(
        {"schema_version": "1.0.0", "account_id": acct, "last_seen_seq": 3}
    )
    expected_seqs = list(range(4, 11))
    actual_seqs = [f["account_seq_id"] for f in replayed_anycast]
    missed_anycast = len(set(expected_seqs) - set(actual_seqs))

    # Simulated 12 s cellular disconnect using logical clock + FcmPushSim(available=False) -> 503
    clock = SimulatedLogicalClock()
    t_disconnect = clock.now_s
    clock.advance(4.0)
    clock.advance(4.0)
    clock.advance(4.0)
    cellular_gap_s = round(clock.now_s - t_disconnect, 3)

    fcm = FcmPushSim(available=False)
    fcm_resp = fcm.send_wake(acct, latest_seq=10)
    inband_replay = cluster.resume_from_seq(
        {"schema_version": "1.0.0", "account_id": acct, "last_seen_seq": 7}
    )
    missed_cellular = len({8, 9, 10} - {f["account_seq_id"] for f in inband_replay})

    return {
        "anycast_failover_ms": reroute_ms,
        "missed_fills_anycast_failover": missed_anycast,
        "cellular_disconnect_s": cellular_gap_s,
        "fcm_fallback_status": fcm_resp["http_status"],
        "missed_fills_cellular_disconnect": missed_cellular,
        "total_fills_verified": len(pre_fills) + len(post_fills),
    }


def _verify_cross_plane_guards() -> dict[str, bool]:
    # 1. RiskCircuitBreaker < 5 s fail-closed 503 + TRADER 403 + MFA reset + 84m WORM
    signer = risk_sim.HsmPkcs11Signer(slot_id=0, key_handle="hsm-local", secret_bytes=b"local-sim-hsm")
    breaker = risk_sim.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=2500)
    breaker.inject_link_loss(reason="SIM_BGP_HOLD_EXPIRY")

    fail_closed_503 = False
    try:
        breaker.submit_order(
            {
                "schema_version": "1.0.0",
                "cl_ord_id": "cl-halt-1",
                "account_id": "acct-risk-1",
                "symbol": "ACME",
                "side": "BUY",
                "quantity": 1,
                "limit_price_micros": 100_000_000,
            }
        )
    except risk_sim.RiskBreakerHaltError as exc:
        fail_closed_503 = exc.http_status == 503 and exc.code == risk_sim.ERR_RISK_HALT

    trader_403 = False
    try:
        breaker.reset(
            actor_id="trader-99",
            role="TRADER",
            mfa_challenge_digest="fido2-valid-digest-9999",
            mfa_verified=True,
        )
    except risk_sim.ResetForbiddenError as exc:
        trader_403 = exc.http_status == 403

    reset_event = breaker.reset(
        actor_id="ops-admin-01",
        role="RISK_PLATFORM_OPERATOR",
        mfa_challenge_digest="fido2-hardware-token-0001",
        mfa_verified=True,
    )
    mfa_reset_worm = (
        breaker.state == "ARMED"
        and reset_event["worm_mode"] == "COMPLIANCE"
        and reset_event["retention_months"] == 84
    )

    # 2. MongoDB Atlas PSC outage -> READ_ONLY_FALLBACK with 0 UI layout bytes in Spanner
    gw = desktop_sim.DesktopGrpcGateway()
    gw.seed_workspace_cache("acct-psc-1", {"grid": "2x2", "theme": "dark"})
    gw.set_mongo_psc_available(False)
    ws_layout = gw.get_workspace_layout("acct-psc-1")
    spanner_rec = gw.build_spanner_order_record(_make_desktop_intent(5, 1))
    mongo_psc_ok = (
        ws_layout["mode"] == "READ_ONLY_FALLBACK"
        and ws_layout["stale"] is True
        and spanner_rec["ui_layout_bytes"] == 0
    )

    # 3. Web Idempotency-Key 24h cache + 409 Conflict
    idem_store = WebIdempotencyStore()
    p1 = {"symbol": "GLOB", "side": "BUY", "quantity": 5}
    r1 = idem_store.submit("web-k1", p1, now_s=100.0)
    r2 = idem_store.submit("web-k1", p1, now_s=500.0)
    r3 = idem_store.submit("web-k1", {"symbol": "GLOB", "side": "SELL", "quantity": 5}, now_s=600.0)
    web_idem_ok = r1["status"] == 200 and r2["cached"] is True and r3["status"] == 409

    # 4. Mobile App Check missing digest -> ERR_ATTEST_FAIL
    mobile_attest_ok = False
    try:
        contracts.decode_order_intent(
            {
                "schema_version": "1.0.0",
                "idempotency_key": "mob-1",
                "account_id": "acct-mob-1",
                "symbol": "VRTX-SIM",
                "side": "BUY",
                "quantity": 1,
                "limit_price_micros": 50_000_000,
                "channel": "MOBILE",
                "app_check_digest": "",
            }
        )
    except contracts.ContractValidationError as exc:
        mobile_attest_ok = exc.code == contracts.ERR_ATTEST_FAIL

    # 5. S3 Object Lock COMPLIANCE 84-month DeleteObject AccessDenied
    worm_bucket = WormComplianceBucketSim(retention_months=84)
    worm_bucket.put_object("audit/reset.json", reset_event)
    del_resp = worm_bucket.delete_object("audit/reset.json")
    worm_deny_ok = del_resp["deleted"] is False and del_resp["error_code"] == "AccessDenied"

    return {
        "loopback_grpc_roundtrip": _verify_loopback_grpc_roundtrip(),
        "risk_breaker_fail_closed_503": fail_closed_503,
        "risk_breaker_trader_403": trader_403,
        "risk_breaker_mfa_reset_worm": mfa_reset_worm,
        "mongo_psc_read_only_fallback_zero_spanner_ui": mongo_psc_ok,
        "web_idempotency_24h_and_409": web_idem_ok,
        "mobile_app_check_401_attest_fail": mobile_attest_ok,
        "worm_delete_access_denied": worm_deny_ok,
    }


def run_full_simulation(mode: str = "full") -> dict[str, Any]:
    """Run the omnichannel local-sim verification suite in 'quick' or 'full' mode."""
    desktop_orders = 400 if mode == "full" else 150
    min_burst_attempts = 2500 if mode == "full" else 600

    mobile_ids, web_ids, delta_reduction_pct = _run_mobile_and_web_pools(
        mobile_clients=250, web_clients=150
    )
    baseline_latencies, baseline_ops, desktop_ids = _run_desktop_batch(desktop_orders)
    baseline_p99 = _percentile(baseline_latencies, 99.0)

    # Synchronized overlapping 10x mobile reconnect burst in separate OS process
    burst_proc = _spawn_isolated_mobile_burst_process(min_burst_attempts=min_burst_attempts)
    try:
        iso_latencies, iso_ops, _ = _run_desktop_batch(desktop_orders)
        burst_stdout, burst_stderr = burst_proc.communicate(input="STOP\n", timeout=30)
    finally:
        if burst_proc.poll() is None:
            burst_proc.kill()
            burst_proc.wait()
    if burst_proc.returncode != 0:
        raise RuntimeError(f"Isolated mobile burst subprocess failed: {burst_stderr}")
    burst_stats = json.loads(burst_stdout)

    iso_p99 = _percentile(iso_latencies, 99.0)
    delta_pct = max(0.0, ((iso_p99 - baseline_p99) / max(baseline_p99, 1e-6)) * 100.0)

    continuity = _verify_anycast_and_cellular_continuity()
    cross_plane = _verify_cross_plane_guards()

    pool_breakdown = {
        "desktop": len(desktop_ids),
        "mobile": len(mobile_ids),
        "web": len(web_ids),
    }
    total_clients = sum(pool_breakdown.values())

    slos = {
        "mode": mode,
        "total_clients": total_clients,
        "pool_breakdown": pool_breakdown,
        "isolated_pools": ["ws-web", "grpc-desktop", "mobile-delta", "system-auth"],
        "sustained_orders_per_sec": round(min(baseline_ops, iso_ops), 2),
        "baseline_p99_ms": round(baseline_p99, 3),
        "order_ack_p99_ms": round(iso_p99, 3),
        "desktop_p99_burst_delta_pct": round(delta_pct, 3),
        "mobile_burst_stats": burst_stats,
        "mobile_delta_reduction_pct": round(delta_reduction_pct, 2),
        **continuity,
    }

    checks_ok = (
        total_clients == 500
        and slos["sustained_orders_per_sec"] >= 50.0
        and slos["order_ack_p99_ms"] <= 250.0
        and slos["desktop_p99_burst_delta_pct"] <= 5.0
        and burst_stats["shed_429"] > 0
        and burst_stats["burst_clients"] >= min_burst_attempts
        and slos["missed_fills_anycast_failover"] == 0
        and slos["anycast_failover_ms"] < 30_000
        and slos["missed_fills_cellular_disconnect"] == 0
        and slos["mobile_delta_reduction_pct"] >= 70.0
        and all(cross_plane.values())
    )

    return {
        "status": "PASS" if checks_ok else "FAIL",
        "slos": slos,
        "cross_plane": cross_plane,
    }


if __name__ == "__main__":
    print(json.dumps(run_full_simulation(mode="full"), indent=2))
