"""End-to-end verification suite for the hybrid-stock omnichannel local-sim composition."""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestLocalSimE2E(unittest.TestCase):
    """Normal, edge, and adversarial verification for the omnichannel local-sim stack."""

    REQUIRED_FILES = (
        "local-sim/docker-compose.yml",
        "local-sim/kind/cluster-config.yaml",
        "local-sim/frr/daemons",
        "local-sim/frr/frr-onprem.conf",
        "local-sim/frr/frr-cloud.conf",
        "local-sim/frr/frr-cloud-failover.conf",
        "local-sim/haproxy/haproxy.cfg",
        "local-sim/prometheus/prometheus.yml",
        "local-sim/localstack/init-worm.sh",
        "local-sim/sim_harness.py",
        "scripts/run_local_sim.py",
    )

    def test_normal_01_compose_and_static_security_gates(self) -> None:
        """All deliverables exist with UTF-8 no-BOM LF and Compose passes offline validation."""
        for rel in self.REQUIRED_FILES:
            fpath = REPO_ROOT / rel
            self.assertTrue(fpath.is_file(), f"Missing deliverable: {rel}")
            raw = fpath.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {rel}")
            self.assertNotIn(b"\r\n", raw, f"CRLF found in {rel}; must be LF")

        compose_path = REPO_ROOT / "local-sim/docker-compose.yml"
        compose_text = compose_path.read_text(encoding="utf-8")

        self.assertNotIn("http.server", compose_text)
        self.assertNotIn("curl", compose_text)
        self.assertNotIn("wget", compose_text)

        expected_services = (
            "spanner-emulator",
            "mongodb-atlas-sim",
            "valkey-session",
            "localstack-aws",
            "frr-onprem",
            "frr-cloud-ncc",
            "frr-cloud-failover",
            "haproxy-anycast-edge",
            "prometheus",
            "grafana",
        )
        for svc in expected_services:
            self.assertRegex(compose_text, rf"(?m)^\s{{2}}{re.escape(svc)}:")

        images = re.findall(r"(?m)^\s+image:\s*(.+)$", compose_text)
        self.assertGreaterEqual(len(images), len(expected_services))
        for img in images:
            stripped = img.strip()
            self.assertRegex(
                stripped,
                r"@sha256:[0-9a-f]{64}$",
                f"Image must be digest-pinned (@sha256:<64-hex>): {img}",
            )
            self.assertIsNone(
                re.search(r"sha256:([0-9a-f])\1{15,}", stripped),
                f"Trivial repeated-character placeholder digest detected: {stripped}",
            )

        self.assertIn(
            "prom/prometheus:v3.16.0@sha256:e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06",
            compose_text,
        )
        self.assertIn('user: "65534:65534"', compose_text)
        self.assertIn("read_only: true", compose_text)
        self.assertIn("/prometheus:rw,noexec,nosuid,uid=65534,gid=65534", compose_text)

        self.assertIn("psc_net:", compose_text)
        self.assertIn("internal: true", compose_text)
        self.assertIn("host.docker.internal:host-gateway", compose_text)

        proc = subprocess.run(
            ["docker", "compose", "-f", "local-sim/docker-compose.yml", "config", "--quiet"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"docker compose config failed: {proc.stderr}")

    def test_normal_02_infra_configs_and_cli_ast_wiring(self) -> None:
        """kind, FRR, HAProxy, Prometheus, init-worm.sh, and run_local_sim.py satisfy all invariants."""
        kind_text = (REPO_ROOT / "local-sim/kind/cluster-config.yaml").read_text(encoding="utf-8")
        self.assertIn("kind.x-k8s.io/v1alpha4", kind_text)
        self.assertIn("role: control-plane", kind_text)
        for pool in ("ws-web", "grpc-desktop", "mobile-delta", "system-auth"):
            self.assertIn(pool, kind_text)
        if "extraPortMappings" in kind_text:
            self.assertIn("protocol: TCP", kind_text)

        daemons_text = (REPO_ROOT / "local-sim/frr/daemons").read_text(encoding="utf-8")
        self.assertIn("bgpd=yes", daemons_text)
        self.assertIn("bfdd=yes", daemons_text)

        frr_onprem = (REPO_ROOT / "local-sim/frr/frr-onprem.conf").read_text(encoding="utf-8")
        self.assertIn("router bgp 65000", frr_onprem)
        self.assertIn("10.106.0.0/16", frr_onprem)
        self.assertIn("deny 0.0.0.0/0", frr_onprem)
        self.assertIn("transmit-interval 300", frr_onprem)
        self.assertIn("receive-interval 300", frr_onprem)
        self.assertIn("detect-multiplier 3", frr_onprem)

        frr_cloud = (REPO_ROOT / "local-sim/frr/frr-cloud.conf").read_text(encoding="utf-8")
        self.assertIn("router bgp 65010", frr_cloud)
        self.assertIn("10.16.0.0/16", frr_cloud)
        self.assertNotIn("65020", frr_cloud)

        frr_failover = (REPO_ROOT / "local-sim/frr/frr-cloud-failover.conf").read_text(encoding="utf-8")
        self.assertIn("router bgp 65020", frr_failover)
        self.assertIn("neighbor 169.254.24.2 remote-as 65000", frr_failover)
        self.assertIn("10.26.0.0/16", frr_failover)
        self.assertIn("10.27.0.0/16", frr_failover)
        self.assertIn("deny 0.0.0.0/0", frr_failover)

        haproxy_text = (REPO_ROOT / "local-sim/haproxy/haproxy.cfg").read_text(encoding="utf-8")
        self.assertIn("balance random", haproxy_text)
        self.assertNotIn("balance roundrobin", haproxy_text)
        self.assertIn("host.docker.internal:19090", haproxy_text)
        self.assertIn("host.docker.internal:29090", haproxy_text)
        self.assertIn("us-east-1", haproxy_text)
        self.assertIn("us-west-2", haproxy_text)

        prom_text = (REPO_ROOT / "local-sim/prometheus/prometheus.yml").read_text(encoding="utf-8")
        self.assertIn("omnichannel_alerts.yml", prom_text)
        for job in ("ws-web-gateway", "desktop-grpc-gw", "mobile-delta-gw", "system-auth-gateway"):
            self.assertIn(job, prom_text)

        worm_sh = (REPO_ROOT / "local-sim/localstack/init-worm.sh").read_text(encoding="utf-8")
        self.assertTrue(worm_sh.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail", worm_sh)
        self.assertIn("COMPLIANCE", worm_sh)
        self.assertIn("AccessDenied", worm_sh)

        runner_text = (REPO_ROOT / "scripts/run_local_sim.py").read_text(encoding="utf-8")
        self.assertIn('importlib.import_module("app.desktop-grpc-gw.desktop_grpc_sim")', runner_text)
        self.assertIn('importlib.import_module("app.risk-fix-sequencer.risk_sequencer_sim")', runner_text)

        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "scripts/run_local_sim.py", "--mode", "full", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"run_local_sim.py failed: {proc.stderr}\n{proc.stdout}")
        report = json.loads(proc.stdout)
        self.assertEqual(report["status"], "PASS")

    def test_normal_03_live_slo_and_cross_plane_e2e(self) -> None:
        """Execute sim_harness full suite and verify all SLOs and cross-plane integrations."""
        sim_harness = importlib.import_module("local-sim.sim_harness")
        report = sim_harness.run_full_simulation(mode="full")
        self.assertEqual(report["status"], "PASS")
        slos = report["slos"]
        self.assertEqual(slos["total_clients"], 500)
        self.assertEqual(slos["pool_breakdown"], {"desktop": 100, "mobile": 250, "web": 150})
        self.assertGreaterEqual(slos["sustained_orders_per_sec"], 50.0)
        self.assertLessEqual(slos["order_ack_p99_ms"], 250.0)
        self.assertLessEqual(slos["desktop_p99_burst_delta_pct"], 5.0)
        self.assertGreater(slos["mobile_burst_stats"]["shed_429"], 0)
        self.assertEqual(slos["missed_fills_anycast_failover"], 0)
        self.assertLess(slos["anycast_failover_ms"], 30_000)
        self.assertEqual(slos["missed_fills_cellular_disconnect"], 0)
        self.assertEqual(slos["fcm_fallback_status"], 503)
        self.assertGreaterEqual(slos["mobile_delta_reduction_pct"], 70.0)
        self.assertTrue(report["cross_plane"]["loopback_grpc_roundtrip"])
        self.assertTrue(report["cross_plane"]["risk_breaker_fail_closed_503"])
        self.assertTrue(report["cross_plane"]["risk_breaker_mfa_reset_worm"])
        self.assertTrue(report["cross_plane"]["mongo_psc_read_only_fallback_zero_spanner_ui"])
        self.assertTrue(report["cross_plane"]["worm_delete_access_denied"])

    def test_edge_01_unisolated_burst_negative_control(self) -> None:
        """Negative control proves unisolated shared-queue mobile burst degrades Desktop p99 > 5%."""
        sim_harness = importlib.import_module("local-sim.sim_harness")
        neg = sim_harness.run_unisolated_burst_negative_control()
        self.assertGreater(neg["desktop_p99_burst_delta_pct"], 5.0)

    def test_edge_02_idempotency_24h_and_quick_cli_mode(self) -> None:
        """Web Idempotency-Key caches 24h on identical replay and returns 409 on payload mismatch."""
        sim_harness = importlib.import_module("local-sim.sim_harness")
        cache = sim_harness.WebIdempotencyStore()
        payload = {"symbol": "ACME", "side": "BUY", "quantity": 10}
        first = cache.submit("idem-edge-1", payload, now_s=1000.0)
        self.assertEqual(first["status"], 200)
        replay = cache.submit("idem-edge-1", payload, now_s=1000.0 + 3600.0)
        self.assertEqual(replay["status"], 200)
        self.assertTrue(replay["cached"])
        conflict = cache.submit("idem-edge-1", {"symbol": "NOVA", "side": "BUY", "quantity": 10}, now_s=1001.0)
        self.assertEqual(conflict["status"], 409)

        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "scripts/run_local_sim.py", "--mode", "quick", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_adversarial_01_rbac_attest_and_spanner_ui_guards(self) -> None:
        """Unauthorized breaker reset (403), missing Mobile App Check (401), and Spanner UI layout fail closed."""
        risk_mod = importlib.import_module("app.risk-fix-sequencer.risk_sequencer_sim")
        desk_mod = importlib.import_module("app.desktop-grpc-gw.desktop_grpc_sim")
        contracts = importlib.import_module("app.proto.schemas.trading_contracts")

        signer = risk_mod.HsmPkcs11Signer(slot_id=1, key_handle="hsm-k1", secret_bytes=b"sim-secret-key")
        breaker = risk_mod.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=2500)
        breaker.inject_link_loss()

        with self.assertRaises(risk_mod.ResetForbiddenError) as ctx_trader:
            breaker.reset(
                actor_id="trader-1",
                role="TRADER",
                mfa_challenge_digest="fido2-valid-digest-1234",
                mfa_verified=True,
            )
        self.assertEqual(ctx_trader.exception.http_status, 403)

        with self.assertRaises(contracts.ContractValidationError) as ctx_mobile:
            contracts.decode_order_intent(
                {
                    "schema_version": "1.0.0",
                    "idempotency_key": "mob-adv-1",
                    "account_id": "acct-adv",
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 1,
                    "limit_price_micros": 10_000_000,
                    "channel": "MOBILE",
                    "app_check_digest": "",
                }
            )
        self.assertEqual(ctx_mobile.exception.code, contracts.ERR_ATTEST_FAIL)

        gw = desk_mod.DesktopGrpcGateway()
        with self.assertRaises(contracts.ContractValidationError) as ctx_ui:
            gw.submit_order(
                {
                    "schema_version": "1.0.0",
                    "idempotency_key": "desk-adv-1",
                    "account_id": "acct-adv",
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 1,
                    "limit_price_micros": 10_000_000,
                    "channel": "DESKTOP",
                    "ui_layout": {"panels": 4},
                }
            )
        self.assertEqual(ctx_ui.exception.code, desk_mod.ERR_UI_LAYOUT_FORBIDDEN)


if __name__ == "__main__":
    unittest.main()
