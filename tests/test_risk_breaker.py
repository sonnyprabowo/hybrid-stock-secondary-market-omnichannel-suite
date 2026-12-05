import importlib.util
import io
import logging
import re
import sys
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUST_DIR = REPO_ROOT / "app" / "risk-fix-sequencer"
ONPREM_DIR = REPO_ROOT / "infra" / "onprem"
SIM_PATH = RUST_DIR / "risk_sequencer_sim.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.proto.schemas import (  # noqa: E402
    ERR_SCHEMA_INVALID,
    WORM_MIN_RETENTION_MONTHS,
    WORM_MODE_COMPLIANCE,
    ContractValidationError,
    decode_worm_envelope,
)


def _load_sim():
    if not SIM_PATH.is_file():
        raise FileNotFoundError(f"Missing Python protocol mirror: {SIM_PATH}")
    spec = importlib.util.spec_from_file_location("risk_sequencer_sim", str(SIM_PATH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["risk_sequencer_sim"] = mod
    spec.loader.exec_module(mod)
    return mod


def validate_frr_airgap_config(frr_text: str) -> list[str]:
    """Static validator checking air-gapped FRR BGP+BFD invariants."""
    errors: list[str] = []
    if not re.search(r"^\s*router\s+bgp\s+65000\b", frr_text, re.MULTILINE):
        errors.append("Missing router bgp 65000")
    if "10.106.0.0/16" not in frr_text:
        errors.append("Missing on-prem supernet 10.106.0.0/16")
    if "remote-as 65010" not in frr_text:
        errors.append("Missing GCP NCC remote-as 65010")
    if not re.search(r"169\.254\.23\.[12]", frr_text) or not re.search(r"169\.254\.24\.[12]", frr_text):
        errors.append("Missing tunnel peers in 169.254.23.0/30 and 169.254.24.0/30")
    if not re.search(r"transmit-interval\s+300", frr_text) or not re.search(r"receive-interval\s+300", frr_text):
        errors.append("Missing BFD 300ms timers")
    if not re.search(r"detect-multiplier\s+3\b", frr_text):
        errors.append("Missing BFD detect-multiplier 3")
    if not re.search(r"ip\s+prefix-list\s+\S+\s+seq\s+\d+\s+deny\s+0\.0\.0\.0/0\b", frr_text):
        errors.append("Missing explicit deny 0.0.0.0/0 prefix-list rule")
    if re.search(r"ip\s+prefix-list\s+\S+\s+seq\s+\d+\s+permit\s+0\.0\.0\.0/0\b", frr_text):
        errors.append("Forbidden permit 0.0.0.0/0 in FRR prefix-list")
    if not re.search(r"ip\s+prefix-list\s+\S+\s+seq\s+\d+\s+permit\s+10\.16\.0\.0/16\b", frr_text):
        errors.append("Missing inbound permit 10.16.0.0/16")
    return errors


def validate_nftables_airgap_config(nft_text: str) -> list[str]:
    """Static validator checking default-drop air-gapped nftables invariants."""
    errors: list[str] = []
    for hook in ("input", "forward", "output"):
        pattern = rf"hook\s+{hook}\s+priority\s+[^;]+;\s*policy\s+drop\s*;"
        if not re.search(pattern, nft_text):
            errors.append(f"Chain {hook} missing 'policy drop;'")
    if re.search(r"policy\s+accept\s*;", nft_text):
        errors.append("Forbidden 'policy accept;' found in nftables config")
    if "0.0.0.0/0" in nft_text:
        errors.append("Forbidden 0.0.0.0/0 public CIDR found in nftables config")
    for required_token in ("10.16.0.0/16", "10.106.10.0/24", "10.106.20.0/24", "10.106.30.0/24"):
        if required_token not in nft_text:
            errors.append(f"Missing segment CIDR {required_token}")
    for required_port in ("8443", "9443", "179", "3784", "4784"):
        if required_port not in nft_text:
            errors.append(f"Missing required port {required_port}")
    return errors


class TestRiskBreakerFilesAndRustCrate(unittest.TestCase):
    REQUIRED_FILES = [
        RUST_DIR / "Cargo.toml",
        RUST_DIR / "Cargo.lock",
        RUST_DIR / "src" / "lib.rs",
        RUST_DIR / "src" / "main.rs",
        RUST_DIR / "src" / "fix44.rs",
        RUST_DIR / "src" / "hsm_pkcs11.rs",
        RUST_DIR / "src" / "risk_breaker.rs",
        SIM_PATH,
        ONPREM_DIR / "daemons",
        ONPREM_DIR / "frr.conf",
        ONPREM_DIR / "nftables.conf",
    ]

    def test_required_files_exist_utf8_no_bom_lf(self) -> None:
        for path in self.REQUIRED_FILES:
            with self.subTest(path=str(path)):
                self.assertTrue(path.is_file(), f"Missing required file: {path}")
                raw = path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM forbidden in {path.name}")
                self.assertNotIn(b"\r\n", raw, f"CRLF forbidden in {path.name}")
                raw.decode("utf-8")

    def test_rust_crate_zero_external_deps_and_unit_tests(self) -> None:
        cargo_toml = (RUST_DIR / "Cargo.toml").read_text(encoding="utf-8")
        self.assertIn('name = "risk-fix-sequencer"', cargo_toml)
        self.assertIn('edition = "2021"', cargo_toml)
        deps_section = cargo_toml.split("[dependencies]", 1)[1] if "[dependencies]" in cargo_toml else ""
        non_comment_deps = [
            ln.strip()
            for ln in deps_section.splitlines()
            if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("[")
        ]
        self.assertEqual(non_comment_deps, [], f"Expected zero external deps, found: {non_comment_deps}")

        cargo_lock = (RUST_DIR / "Cargo.lock").read_text(encoding="utf-8")
        self.assertIn('name = "risk-fix-sequencer"', cargo_lock)

        all_rs = "\n".join(
            (RUST_DIR / "src" / name).read_text(encoding="utf-8")
            for name in ("lib.rs", "main.rs", "fix44.rs", "hsm_pkcs11.rs", "risk_breaker.rs")
        )
        self.assertIn("#[cfg(test)]", all_rs)
        self.assertIn("ERR_RISK_HALT", all_rs)
        self.assertIn("ERR_RESET_FORBIDDEN", all_rs)
        self.assertIn("COMPLIANCE", all_rs)
        self.assertIn("84", all_rs)
        self.assertIn("5000", all_rs)
        self.assertIn("pkcs11-sha256-", all_rs)


class TestFix44AndHsmSequencerNormal(unittest.TestCase):
    def test_fix44_new_order_and_drop_copy_roundtrip(self) -> None:
        sim = _load_sim()
        seq = sim.AccountSequencer()
        s1 = seq.next_seq("acct-001")
        s2 = seq.next_seq("acct-001")
        self.assertEqual((s1, s2), (1, 2))

        raw_order = sim.encode_fix44_new_order_single(
            cl_ord_id="ord-1001",
            account_id="acct-001",
            symbol="ACME",
            side="BUY",
            quantity=100,
            price_micros=142500000,
            account_seq_id=s1,
        )
        decoded_order = sim.decode_fix44_message(raw_order)
        self.assertEqual(decoded_order["8"], "FIX.4.4")
        self.assertEqual(decoded_order["35"], "D")
        self.assertEqual(decoded_order["55"], "ACME")
        self.assertEqual(decoded_order["5001"], "1")
        self.assertEqual(decoded_order["5002"], "1.0.0")

        raw_exec = sim.encode_fix44_execution_report(
            order_id="ord-1001",
            exec_id="exec-9001",
            account_id="acct-001",
            symbol="VRTX-SIM",
            side="SELL",
            filled_qty=50,
            fill_price_micros=99500000,
            account_seq_id=s2,
        )
        decoded_exec = sim.decode_fix44_message(raw_exec)
        self.assertEqual(decoded_exec["35"], "8")
        self.assertEqual(decoded_exec["55"], "VRTX-SIM")
        self.assertEqual(decoded_exec["5001"], "2")

    def test_hsm_pkcs11_signing_and_zero_secret_leak(self) -> None:
        sim = _load_sim()
        secret_marker = b"hsm-slot0-key-material-do-not-log"
        signer = sim.HsmPkcs11Signer(slot_id=0, key_handle="risk-core-key-01", secret_bytes=secret_marker)

        log_buf = io.StringIO()
        handler = logging.StreamHandler(log_buf)
        logger = logging.getLogger("risk_sequencer_sim")
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        try:
            sig = signer.sign(b"acct-001:1:ACME:100")
            self.assertTrue(sig.startswith("pkcs11-sha256-"))
            self.assertEqual(len(sig), len("pkcs11-sha256-") + 64)
            self.assertTrue(signer.verify(b"acct-001:1:ACME:100", sig))
            self.assertFalse(signer.verify(b"acct-001:1:ACME:101", sig))

            repr_str = repr(signer) + " " + str(signer) + " " + log_buf.getvalue()
            self.assertNotIn("do-not-log", repr_str)
            self.assertNotIn(secret_marker.hex(), repr_str)
        finally:
            logger.removeHandler(handler)

    def test_real_clock_link_severance_trips_under_5s_and_mfa_operator_resets(self) -> None:
        sim = _load_sim()
        signer = sim.HsmPkcs11Signer(slot_id=1, key_handle="breaker-key-01", secret_bytes=b"hsm-test-key-01")
        breaker = sim.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=150)
        self.assertEqual(breaker.state, "ARMED")

        accepted = breaker.submit_order(
            {
                "schema_version": "1.0.0",
                "cl_ord_id": "ord-ok-1",
                "account_id": "acct-alpha",
                "symbol": "NOVA",
                "side": "BUY",
                "quantity": 10,
                "limit_price_micros": 10000000,
            }
        )
        self.assertEqual(accepted["status"], "ACCEPTED")
        self.assertEqual(accepted["account_seq_id"], 1)

        t0 = time.monotonic()
        time.sleep(0.22)
        with self.assertRaises(sim.RiskBreakerHaltError) as halt_ctx:
            breaker.submit_order(
                {
                    "schema_version": "1.0.0",
                    "cl_ord_id": "ord-post-loss",
                    "account_id": "acct-alpha",
                    "symbol": "NOVA",
                    "side": "BUY",
                    "quantity": 10,
                    "limit_price_micros": 10000000,
                }
            )
        elapsed_s = time.monotonic() - t0
        self.assertLess(elapsed_s, 5.0)
        self.assertEqual(halt_ctx.exception.http_status, 503)
        self.assertEqual(halt_ctx.exception.code, "ERR_RISK_HALT")
        self.assertEqual(breaker.state, "TRIPPED")

        trip_event = breaker.worm_ledger[-1]
        validated_trip = decode_worm_envelope(trip_event)
        self.assertEqual(validated_trip["worm_mode"], WORM_MODE_COMPLIANCE)
        self.assertEqual(validated_trip["retention_months"], WORM_MIN_RETENTION_MONTHS)
        self.assertEqual(validated_trip["event_type"], "RISK_BREAKER_TRIP")

        reset_event = breaker.reset(
            actor_id="op-mfa-001",
            role="RISK_PLATFORM_OPERATOR",
            mfa_challenge_digest="fido2-sha256-0123456789abcdef",
            mfa_verified=True,
        )
        validated_reset = decode_worm_envelope(reset_event)
        self.assertEqual(validated_reset["event_type"], "RISK_BREAKER_RESET")
        self.assertEqual(validated_reset["retention_months"], 84)
        self.assertEqual(breaker.state, "ARMED")

        resumed = breaker.submit_order(
            {
                "schema_version": "1.0.0",
                "cl_ord_id": "ord-resumed-2",
                "account_id": "acct-alpha",
                "symbol": "GLOB",
                "side": "SELL",
                "quantity": 5,
                "limit_price_micros": 25000000,
            }
        )
        self.assertEqual(resumed["status"], "ACCEPTED")
        self.assertEqual(resumed["account_seq_id"], 2)


class TestRiskBreakerEdge(unittest.TestCase):
    def test_timeout_deadline_strictly_under_5000ms(self) -> None:
        sim = _load_sim()
        signer = sim.HsmPkcs11Signer(slot_id=0, key_handle="k0", secret_bytes=b"k0-secret")
        b_ok = sim.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=4999)
        self.assertEqual(b_ok.heartbeat_timeout_ms, 4999)

        for bad_ms in (0, -100, 5000, 5001, 10000):
            with self.subTest(bad_ms=bad_ms):
                with self.assertRaises(ValueError):
                    sim.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=bad_ms)

    def test_per_account_monotonic_seq_isolation_and_fix_checksum_tamper(self) -> None:
        sim = _load_sim()
        seq = sim.AccountSequencer()
        self.assertEqual(seq.next_seq("acct-a"), 1)
        self.assertEqual(seq.next_seq("acct-b"), 1)
        self.assertEqual(seq.next_seq("acct-a"), 2)

        raw = sim.encode_fix44_new_order_single(
            cl_ord_id="ord-chk-1",
            account_id="acct-a",
            symbol="ACME",
            side="BUY",
            quantity=1,
            price_micros=100,
            account_seq_id=1,
        )
        tampered = raw.replace("55=ACME", "55=NOVA")
        with self.assertRaises(ValueError):
            sim.decode_fix44_message(tampered)


class TestRiskBreakerAdversarial(unittest.TestCase):
    def test_unauthorized_roles_and_missing_mfa_rejected_403(self) -> None:
        sim = _load_sim()
        signer = sim.HsmPkcs11Signer(slot_id=0, key_handle="k1", secret_bytes=b"k1-secret")
        breaker = sim.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=1000)
        breaker.inject_link_loss(actor_id="watchdog", reason="BGP_BFD_DOWN")
        self.assertEqual(breaker.state, "TRIPPED")

        bad_attempts = [
            ("trader-01", "TRADER", "fido2-sha256-0123456789abcdef", True),
            ("auditor-01", "READ_ONLY_AUDITOR", "fido2-sha256-0123456789abcdef", True),
            ("op-01", "RISK_PLATFORM_OPERATOR", "", True),
            ("op-01", "RISK_PLATFORM_OPERATOR", "short", True),
            ("op-01", "RISK_PLATFORM_OPERATOR", "fido2-sha256-0123456789abcdef", False),
        ]
        for actor_id, role, digest, verified in bad_attempts:
            with self.subTest(actor_id=actor_id, role=role, verified=verified):
                with self.assertRaises(sim.ResetForbiddenError) as ctx:
                    breaker.reset(
                        actor_id=actor_id,
                        role=role,
                        mfa_challenge_digest=digest,
                        mfa_verified=verified,
                    )
                self.assertEqual(ctx.exception.http_status, 403)
                self.assertEqual(ctx.exception.code, "ERR_RESET_FORBIDDEN")
                self.assertEqual(breaker.state, "TRIPPED")

    def test_real_ticker_rejected_in_fix_and_breaker(self) -> None:
        sim = _load_sim()
        signer = sim.HsmPkcs11Signer(slot_id=0, key_handle="k2", secret_bytes=b"k2-secret")
        breaker = sim.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=1000)

        bad_ticker_a = "AA" + "PL"
        bad_ticker_b = "MS" + "FT"
        for sym in (bad_ticker_a, bad_ticker_b, "UNKNOWN"):
            with self.subTest(sym=sym):
                with self.assertRaises(ContractValidationError) as ctx:
                    breaker.submit_order(
                        {
                            "schema_version": "1.0.0",
                            "cl_ord_id": "ord-bad-tkr",
                            "account_id": "acct-1",
                            "symbol": sym,
                            "side": "BUY",
                            "quantity": 10,
                            "limit_price_micros": 1000,
                        }
                    )
                self.assertEqual(ctx.exception.code, ERR_SCHEMA_INVALID)

    def test_onprem_frr_and_nftables_pass_and_reject_poisoned(self) -> None:
        daemons_text = (ONPREM_DIR / "daemons").read_text(encoding="utf-8")
        self.assertIn("zebra=yes", daemons_text)
        self.assertIn("bgpd=yes", daemons_text)
        self.assertIn("bfdd=yes", daemons_text)

        frr_text = (ONPREM_DIR / "frr.conf").read_text(encoding="utf-8")
        self.assertEqual(validate_frr_airgap_config(frr_text), [])

        nft_text = (ONPREM_DIR / "nftables.conf").read_text(encoding="utf-8")
        self.assertEqual(validate_nftables_airgap_config(nft_text), [])

        poisoned_frr = frr_text.replace("deny 0.0.0.0/0", "permit 0.0.0.0/0")
        self.assertTrue(validate_frr_airgap_config(poisoned_frr))

        poisoned_nft = nft_text.replace("policy drop;", "policy accept;")
        self.assertTrue(validate_nftables_airgap_config(poisoned_nft))


if __name__ == "__main__":
    unittest.main()
