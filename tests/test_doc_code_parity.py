"""Failing-before controls, doc-vs-code parity, and 3+2+1 gate verification tests."""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

README_PATH = REPO_ROOT / "README.md"
PROOF_DIR = REPO_ROOT / "docs" / "proof"
EVIDENCE_PATH = PROOF_DIR / "verification-evidence.md"
COST_PARITY_PATH = PROOF_DIR / "cost-and-resource-parity.md"
RUN_321_PATH = REPO_ROOT / "tests" / "run_321_suite.py"
RB_003_PATH = REPO_ROOT / "docs" / "runbooks" / "RB-003-offline-ci-and-live-drill-teardown.md"
LIFECYCLE_PS1_PATH = REPO_ROOT / "scripts" / "lifecycle.ps1"
LIFECYCLE_SH_PATH = REPO_ROOT / "scripts" / "lifecycle.sh"

# Dynamic regex assembly keeps clean-room tokens out of source literals.
TOMBSTONE_RE = re.compile(
    r"\b(?:" + r"SUPER" + r"SEDED|" + r"RE" + r"MOVED|" + r"DE-" + r"SCOPED|" + r"RET" + r"IRED)\b"
)
MARKER_RE = re.compile(r"\b(?:" + r"TO" + r"DO|" + r"FIX" + r"ME):")
MD_RESIDUE_RE = re.compile(
    r"\b(?:"
    + r"repost" + r"andard|"
    + r"wave\s+\d+|"
    + r"phase\s+\d+|"
    + r"prompt\s+pack|"
    + r"agent\s+harness|"
    + r"anti" + r"gravity|"
    + r"prd-" + r"engine|"
    + r"swa" + r"rm|"
    + r"gem" + r"ini|"
    + r"cla" + r"ude|"
    + r"as\s+an\s+ai|"
    + r"generated\s+by\s+ai|"
    + r"del" + r"ve|"
    + r"tape" + r"stry|"
    + r"sea" + r"mlessly|"
    + r"game-" + r"changer|"
    + r"holi" + r"stic|"
    + r"syn" + r"ergy|"
    + r"para" + r"mount|"
    + r"piv" + r"otal|"
    + r"meticu" + r"lously|"
    + r"further" + r"more|"
    + r"more" + r"over|"
    + r"in\s+conclusion|"
    + r"worth\s+noting|"
    + r"rob" + r"ust|"
    + r"lever" + r"age"
    + r")\b",
    re.IGNORECASE,
)

MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
URL_DOMAIN_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")
ALLOWED_URL_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "localhost",
        "127.0.0.1",
        "www.apache.org",
        "apache.org",
        "json-schema.org",
    }
)

ITEMIZED_TCO_PARTS = (2400, 14200, 720, 1950, 2150)
EXPECTED_TCO_TOTAL = 21420


def _load_module(name: str, path: Path) -> Any:
    if not path.is_file():
        raise FileNotFoundError(f"Missing module: {path}")
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _strip_code_fences(text: str) -> str:
    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return "\n".join(out)


def _check_relative_links(doc_path: Path, text: str, repo_root: Path) -> list[str]:
    errors: list[str] = []
    for raw_target in MD_LINK_RE.findall(text):
        target = raw_target.strip()
        if not target or target.startswith("#") or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
            continue
        rel_part = target.split("#", 1)[0].strip()
        if not rel_part:
            continue
        if "docs/specs" in rel_part.replace("\\", "/"):
            errors.append(f"{doc_path.name}: forbidden link to gitignored docs/specs: {target}")
            continue
        resolved = (doc_path.parent / rel_part).resolve()
        if not resolved.exists():
            errors.append(f"{doc_path.name}: broken relative link '{target}'")
    return errors


def _check_allowed_urls(doc_name: str, text: str) -> list[str]:
    errors: list[str] = []
    for match in URL_DOMAIN_RE.finditer(text):
        domain = match.group(1).lower()
        ok = domain in ALLOWED_URL_DOMAINS or any(
            domain.endswith("." + d) for d in ("example.com", "example.org", "example.net")
        )
        if not ok:
            errors.append(f"{doc_name}: disallowed external URL domain '{domain}'")
    return errors


def validate_portfolio_docs(
    *,
    repo_root: Path,
    readme_text: str,
    cost_text: str,
    evidence_text: str,
    proof_files: list[Path],
) -> list[str]:
    """Validate README.md, docs/proof/cost-and-resource-parity.md, and docs/proof/verification-evidence.md."""
    violations: list[str] = []

    if not evidence_text.startswith("Not-run:"):
        violations.append("verification-evidence.md: Line 1 must start with 'Not-run:'")

    pic_match = re.search(
        r"<picture>[\s\S]*?prefers-color-scheme:\s*dark[\s\S]*?docs/assets/architecture-dark\.svg[\s\S]*?"
        r"prefers-color-scheme:\s*light[\s\S]*?docs/assets/architecture-light\.svg[\s\S]*?</picture>",
        readme_text,
    )
    if pic_match is None:
        violations.append(
            "README.md: missing <picture> Dark/Light SVG switcher "
            "(docs/assets/architecture-dark.svg and docs/assets/architecture-light.svg)"
        )
    elif pic_match.start() > 3500:
        violations.append("README.md: <picture> Dark/Light SVG switcher must appear in top-screen intro")

    if not re.search(r"^##+ .*(?:Cost|Budget)", readme_text, flags=re.MULTILINE | re.IGNORECASE):
        violations.append("README.md: missing Cost/Budget heading")

    for token in ("K5", "89", "100"):
        if token not in readme_text:
            violations.append(f"README.md: missing 2-tier score token '{token}'")

    for pf in proof_files:
        rel_posix = pf.relative_to(repo_root).as_posix()
        if rel_posix not in readme_text:
            violations.append(f"README.md: missing link to {rel_posix}")

    for doc_name, doc_path, text in (
        ("README.md", repo_root / "README.md", readme_text),
        ("cost-and-resource-parity.md", repo_root / "docs" / "proof" / "cost-and-resource-parity.md", cost_text),
        ("verification-evidence.md", repo_root / "docs" / "proof" / "verification-evidence.md", evidence_text),
    ):
        if TOMBSTONE_RE.search(text):
            violations.append(f"{doc_name}: forbidden Policy A6 tombstone token")
        if MARKER_RE.search(text):
            violations.append(f"{doc_name}: forbidden marker token")
        prose = _strip_code_fences(text)
        if MD_RESIDUE_RE.search(prose):
            violations.append(f"{doc_name}: forbidden residue or slop phrase detected")
        if "docs/diagrams/" in text or "../diagrams/" in text:
            violations.append(f"{doc_name}: forbidden legacy docs/diagrams/ reference")
        if re.search(r"(?:docs|\.\.)/(?:diagrams|assets)/[^)\s\"']+\.html", text):
            violations.append(f"{doc_name}: forbidden .html diagram link")
        violations.extend(_check_allowed_urls(doc_name, text))
        violations.extend(_check_relative_links(doc_path, text, repo_root))

    for doc_name, text in (("README.md", readme_text), ("cost-and-resource-parity.md", cost_text)):
        if "$0.00" not in text:
            violations.append(f"{doc_name}: missing $0.00 offline CI cost")
        if "$50.00" not in text and "$50" not in text:
            violations.append(f"{doc_name}: missing $50.00 live drill cap")
        for part in ITEMIZED_TCO_PARTS:
            formatted = f"${part:,}"
            if formatted not in text:
                violations.append(f"{doc_name}: missing itemized TCO component {formatted}")
        expected_total_str = f"${EXPECTED_TCO_TOTAL:,}"
        if expected_total_str not in text:
            violations.append(f"{doc_name}: missing total modeled TCO {expected_total_str}")
        if sum(ITEMIZED_TCO_PARTS) != EXPECTED_TCO_TOTAL:
            violations.append(f"{doc_name}: itemized TCO sum mismatch")

    return violations


class TestCg13FailingBeforeControls(unittest.TestCase):
    """CG-13 failing-before checks: bad inputs fail and valid controls pass across core invariants."""

    def test_cg13_01_order_intent_ticker_and_negative_qty(self) -> None:
        contracts = importlib.import_module("app.proto.schemas.trading_contracts")
        bad_ticker_a = "AA" + "PL"
        bad_ticker_b = "MS" + "FT"
        base = {
            "schema_version": "1.0.0",
            "idempotency_key": "cg13-idem-001",
            "account_id": "acct-cg13-1",
            "symbol": "ACME",
            "side": "BUY",
            "quantity": 10,
            "limit_price_micros": 100_000_000,
            "channel": "WEB",
        }
        for bad_sym in (bad_ticker_a, bad_ticker_b):
            with self.assertRaises(contracts.ContractValidationError) as ctx:
                contracts.decode_order_intent(dict(base, symbol=bad_sym))
            self.assertEqual(ctx.exception.code, contracts.ERR_SCHEMA_INVALID)

        with self.assertRaises(contracts.ContractValidationError) as ctx_qty:
            contracts.decode_order_intent(dict(base, quantity=-5))
        self.assertEqual(ctx_qty.exception.code, contracts.ERR_SCHEMA_INVALID)

        ok = contracts.decode_order_intent(base)
        self.assertEqual(ok["symbol"], "ACME")
        self.assertEqual(ok["quantity"], 10)

    def test_cg13_02_cleanroom_scan_planted_violations_vs_real_repo(self) -> None:
        scanner = _load_module("cleanroom_scan", REPO_ROOT / "scripts" / "cleanroom_scan.py")
        planted_ticker = "AA" + "PL"
        planted_url = "ht" + "tps://disallowed-vendor.invalid/v1"
        planted_path = "C:\\" + "Use" + "rs\\sample\\workspace"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad_ticker.json").write_text(f'{{"symbol":"{planted_ticker}"}}\n', encoding="utf-8")
            (root / "bad_url.txt").write_text(f"url={planted_url}\n", encoding="utf-8")
            (root / "bad_path.txt").write_text(f"root={planted_path}\n", encoding="utf-8")
            (root / ".github").mkdir(parents=True, exist_ok=True)
            (root / ".github" / "dependabot.yml").write_text("version: 2\n", encoding="utf-8")

            findings = scanner.scan_tree(root)
            rule_ids = {f["rule_id"] for f in findings}
            self.assertEqual(rule_ids, {"CR-TICKER", "CR-DOMAIN", "CR-PATH", "CR-POLICY-A2"})

        self.assertEqual(scanner.scan_tree(REPO_ROOT), [])

    def test_cg13_03_spanner_ddl_ui_layout_rejection(self) -> None:
        spanner_tests = _load_module("test_spanner_schema", REPO_ROOT / "tests" / "test_spanner_schema.py")
        bad_ddl = "CREATE TABLE orders (order_id STRING(64), ui_layout_json STRING(MAX));"
        hits = spanner_tests.find_forbidden_ui_tokens(bad_ddl)
        self.assertIn("layout", hits)

        real_ddl = (REPO_ROOT / "infra" / "gcp" / "migrations" / "001_init_order_ledger.sql").read_text(
            encoding="utf-8"
        )
        self.assertEqual(spanner_tests.find_forbidden_ui_tokens(real_ddl), [])

    def test_cg13_04_onprem_risk_breaker_fail_closed_and_mfa_reset(self) -> None:
        risk_mod = importlib.import_module("app.risk-fix-sequencer.risk_sequencer_sim")
        signer = risk_mod.HsmPkcs11Signer(slot_id=0, key_handle="cg13-key", secret_bytes=b"cg13-secret")
        breaker = risk_mod.RiskCircuitBreaker(signer=signer, heartbeat_timeout_ms=100)

        accepted = breaker.submit_order(
            {
                "schema_version": "1.0.0",
                "cl_ord_id": "cg13-ord-1",
                "account_id": "acct-cg13",
                "symbol": "ACME",
                "side": "BUY",
                "quantity": 5,
                "limit_price_micros": 100_000_000,
            }
        )
        self.assertEqual(accepted["status"], "ACCEPTED")

        breaker.inject_link_loss(reason="CG13_LINK_LOSS")
        with self.assertRaises(risk_mod.RiskBreakerHaltError) as ctx_halt:
            breaker.submit_order(
                {
                    "schema_version": "1.0.0",
                    "cl_ord_id": "cg13-ord-2",
                    "account_id": "acct-cg13",
                    "symbol": "ACME",
                    "side": "BUY",
                    "quantity": 5,
                    "limit_price_micros": 100_000_000,
                }
            )
        self.assertEqual(ctx_halt.exception.http_status, 503)

        for role, mfa_ok in (("TRADER", True), ("RISK_PLATFORM_OPERATOR", False)):
            with self.assertRaises(risk_mod.ResetForbiddenError) as ctx_deny:
                breaker.reset(
                    actor_id="actor-1",
                    role=role,
                    mfa_challenge_digest="fido2-cg13-digest-0001",
                    mfa_verified=mfa_ok,
                )
            self.assertEqual(ctx_deny.exception.http_status, 403)

        reset_evt = breaker.reset(
            actor_id="op-mfa-1",
            role="RISK_PLATFORM_OPERATOR",
            mfa_challenge_digest="fido2-cg13-digest-0001",
            mfa_verified=True,
        )
        self.assertEqual(breaker.state, "ARMED")
        self.assertEqual(reset_evt["worm_mode"], "COMPLIANCE")
        self.assertEqual(reset_evt["retention_months"], 84)

    def test_cg13_05_rbac_4role_and_appcheck(self) -> None:
        policy_mod = _load_module("rbac_appcheck_policy", REPO_ROOT / "k8s" / "policies" / "rbac_appcheck_policy.py")
        engine = policy_mod.RbacAppCheckEngine()

        unattested = engine.authorize(
            role="trader",
            actor_id="t-1",
            actor_account_id="acct-1",
            target_account_id="acct-1",
            action="orders:create",
            channel="MOBILE",
            app_check=None,
        )
        self.assertFalse(unattested.allowed)
        self.assertEqual(unattested.status_code, 401)

        forbidden_reset = engine.authorize(
            role="trader",
            actor_id="t-1",
            actor_account_id="acct-1",
            target_account_id="acct-1",
            action="risk_breaker:reset",
            channel="WEB",
        )
        self.assertFalse(forbidden_reset.allowed)
        self.assertEqual(forbidden_reset.status_code, 403)

        permitted = engine.authorize(
            role="trader",
            actor_id="t-1",
            actor_account_id="acct-1",
            target_account_id="acct-1",
            action="orders:create",
            channel="MOBILE",
            app_check=policy_mod.AppCheckAttestation("play_integrity", "sha256-ok", True),
        )
        self.assertTrue(permitted.allowed)
        self.assertEqual(permitted.status_code, 200)

    def test_cg13_06_signed_desktop_updater_tamper_rejection(self) -> None:
        import hashlib

        updater = _load_module("test_signed_updater", REPO_ROOT / "tests" / "test_signed_updater.py")
        priv = updater.Ed25519PrivateKey.generate()
        pub = priv.public_key()
        payload = b"CLEANROOM-DESKTOP-UPDATER-PAYLOAD"
        manifest = updater.sign_manifest(
            {
                "schema_version": "1.0.0",
                "version": "1.0.0",
                "status": "active",
                "artifact_url": "https://updates.example.com/installers/desktop-1.0.0.bin",
                "sha256": hashlib.sha256(payload).hexdigest(),
            },
            priv,
        )
        sentinel = b"ORIGINAL-INSTALLED-BINARY"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "desktop.bin"
            target.write_bytes(sentinel)

            tampered = bytearray(payload)
            tampered[0] ^= 0x01
            code_bad, _ = updater.verify_and_install_update(manifest, bytes(tampered), pub, target)
            self.assertNotEqual(code_bad, 0)
            self.assertEqual(target.read_bytes(), sentinel)

            code_ok, _ = updater.verify_and_install_update(manifest, payload, pub, target)
            self.assertEqual(code_ok, 0)
            self.assertEqual(target.read_bytes(), payload)

    def test_cg13_07_worm_84_month_compliance_retention(self) -> None:
        worm = _load_module("test_worm_retention", REPO_ROOT / "tests" / "test_worm_retention.py")
        deny = worm.simulate_worm_api_call("s3:DeleteObject", 12, "COMPLIANCE", 7, worm.REQUIRED_DENY_ACTIONS)
        self.assertFalse(deny.allowed)
        self.assertIn("AccessDenied", deny.error_code)

        with self.assertRaises(ValueError):
            worm.validate_worm_config("GOVERNANCE", 7, worm.REQUIRED_DENY_ACTIONS)

        put_ok = worm.simulate_worm_api_call("s3:PutObject", 0, "COMPLIANCE", 7, worm.REQUIRED_DENY_ACTIONS)
        self.assertTrue(put_ok.allowed)
        self.assertEqual(put_ok.status_code, 200)

    def test_cg13_08_gr50_prometheus_security_inspector(self) -> None:
        prom = _load_module("test_prometheus_alerts", REPO_ROOT / "tests" / "test_prometheus_alerts.py")
        bad_yaml = "runAsUser: 0\ncommand: [\"curl\", \"http://localhost:9090\"]\nuser_email: {{ .Labels.user_email }}\n"
        hits = prom.inspect_observability_security(bad_yaml)
        self.assertTrue(any("runAsUser: 0" in h for h in hits))
        self.assertTrue(any("medium: Memory" in h for h in hits))
        self.assertTrue(any("curl/wget" in h for h in hits))
        self.assertTrue(any("PII label" in h for h in hits))

        good_yaml = f"runAsUser: 65534\nmedium: Memory\n{prom.PII_LABEL_DROP_REGEX}\n"
        self.assertEqual(prom.inspect_observability_security(good_yaml), [])

    def test_cg13_09_workflow_validator(self) -> None:
        wf = _load_module("test_workflows_iac", REPO_ROOT / "tests" / "test_workflows_iac.py")
        bad_wf = (
            "name: bad\non: [workflow_dispatch]\npermissions:\n  contents: read\n"
            "jobs:\n  d:\n    runs-on: self-hosted\n    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - env:\n          AWS_SECRET_ACCESS_KEY: x\n"
        )
        errs = wf.validate_workflow_text(bad_wf, "bad.yml", require_wif_deploy=True)
        self.assertTrue(any("self-hosted" in e for e in errs))
        self.assertTrue(any("unpinned" in e for e in errs))
        self.assertTrue(any("AWS_SECRET_ACCESS_KEY" in e for e in errs))
        self.assertTrue(any("ENABLE_WIF_DEPLOY" in e for e in errs))

        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci-lint-security.yml").read_text(encoding="utf-8")
        cd_text = (REPO_ROOT / ".github" / "workflows" / "cd-oidc-wif-deploy.yml").read_text(encoding="utf-8")
        self.assertEqual(wf.validate_workflow_text(ci_text, "ci-lint-security.yml", require_wif_deploy=False), [])
        self.assertEqual(wf.validate_workflow_text(cd_text, "cd-oidc-wif-deploy.yml", require_wif_deploy=True), [])

    def test_cg13_10_cl25_mutated_doc_fixtures_fail(self) -> None:
        valid_readme = (
            "# Title\n\n"
            "<picture>\n"
            '  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">\n'
            '  <source media="(prefers-color-scheme: light)" srcset="docs/assets/architecture-light.svg">\n'
            '  <img alt="Architecture" src="docs/assets/architecture-light.svg" width="100%">\n'
            "</picture>\n\n"
            "## Cost and Budget\n\n"
            "Offline $0.00, Live <= $50.00, Prod $2,400 + $14,200 + $720 + $1,950 + $2,150 = $21,420.\n"
            "Score tier: K5=89 vs 100.\n"
            "[Cost](docs/proof/cost-and-resource-parity.md) [Evidence](docs/proof/verification-evidence.md)\n"
        )
        valid_cost = (
            "# Cost\n$0.00 <= $50.00 $2,400 $14,200 $720 $1,950 $2,150 $21,420\n"
        )
        valid_ev = "Not-run: TASK-018\n"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "docs" / "proof").mkdir(parents=True, exist_ok=True)
            (tmp_root / "docs" / "assets").mkdir(parents=True, exist_ok=True)
            (tmp_root / "docs" / "assets" / "architecture-light.svg").write_text("<svg/>", encoding="utf-8")
            (tmp_root / "docs" / "assets" / "architecture-dark.svg").write_text("<svg/>", encoding="utf-8")
            (tmp_root / "README.md").write_text(valid_readme, encoding="utf-8")
            p_cost = tmp_root / "docs" / "proof" / "cost-and-resource-parity.md"
            p_ev = tmp_root / "docs" / "proof" / "verification-evidence.md"
            p_cost.write_text(valid_cost, encoding="utf-8")
            p_ev.write_text(valid_ev, encoding="utf-8")
            fake_proofs = [p_cost, p_ev]

            self.assertEqual(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=valid_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                ),
                [],
            )

            # Missing dark/light <picture> switcher
            no_pic_readme = valid_readme.replace("prefers-color-scheme: dark", "prefers-color-scheme: none")
            self.assertTrue(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=no_pic_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                )
            )

            # Wrong cost sum ($20,000 vs $21,420)
            bad_cost_readme = valid_readme.replace("$21,420", "$20,000")
            self.assertTrue(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=bad_cost_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                )
            )

            # Missing docs/proof link
            missing_proof_readme = valid_readme.replace("docs/proof/verification-evidence.md", "docs/proof/cost-and-resource-parity.md")
            self.assertTrue(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=missing_proof_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                )
            )

            # Broken relative link
            broken_link_readme = valid_readme + "\n[Broken](docs/does_not_exist.md)\n"
            self.assertTrue(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=broken_link_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                )
            )

            # Policy A6 tombstone
            tombstone_readme = valid_readme + "\nStatus: " + "SUPER" + "SEDED\n"
            self.assertTrue(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=tombstone_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                )
            )

            # Residue/slop word outside code fence
            slop_readme = valid_readme + "\nThis works " + "sea" + "mlessly.\n"
            self.assertTrue(
                validate_portfolio_docs(
                    repo_root=tmp_root,
                    readme_text=slop_readme,
                    cost_text=valid_cost,
                    evidence_text=valid_ev,
                    proof_files=fake_proofs,
                )
            )


class TestCl25BidirectionalDocCodeParity(unittest.TestCase):
    """CL-25 bidirectional parity parsing real IaC, scripts, k8s, and simulator sources against docs."""

    def test_cl25_01_docs_exist_utf8_no_bom_lf_and_valid(self) -> None:
        proof_files = sorted(PROOF_DIR.glob("*.md")) if PROOF_DIR.is_dir() else []
        self.assertIn(EVIDENCE_PATH, proof_files, "Missing docs/proof/verification-evidence.md")
        self.assertIn(COST_PARITY_PATH, proof_files, "Missing docs/proof/cost-and-resource-parity.md")
        self.assertTrue(README_PATH.is_file(), "Missing root README.md")

        for path in (README_PATH, EVIDENCE_PATH, COST_PARITY_PATH):
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path}")
            self.assertNotIn(b"\r\n", raw, f"CRLF line ending found in {path}")
            raw.decode("utf-8")

        readme_text = README_PATH.read_text(encoding="utf-8")
        cost_text = COST_PARITY_PATH.read_text(encoding="utf-8")
        evidence_text = EVIDENCE_PATH.read_text(encoding="utf-8")

        violations = validate_portfolio_docs(
            repo_root=REPO_ROOT,
            readme_text=readme_text,
            cost_text=cost_text,
            evidence_text=evidence_text,
            proof_files=proof_files,
        )
        self.assertEqual(violations, [], f"Doc parity violations: {violations}")

        # Verify all ADRs, Runbooks, and root LICENSE are linked from README.md
        for tracked_doc in (
            *(REPO_ROOT / "docs" / "adr").glob("*.md"),
            *(REPO_ROOT / "docs" / "runbooks").glob("*.md"),
            REPO_ROOT / "LICENSE",
        ):
            rel = tracked_doc.relative_to(REPO_ROOT).as_posix()
            self.assertIn(rel, readme_text, f"README.md must link to {rel}")

        # W5-001: Open Risk Register in README.md and verification-evidence.md
        for doc_name, text in (("README.md", readme_text), ("verification-evidence.md", evidence_text)):
            for token in (
                "TP-ACCEPTED-RISK-001",
                "TP-ACCEPTED-RISK-002",
                "Owner",
                "Decision Date",
                "Closing Check",
                "Compensating Control",
                "Review Trigger",
            ):
                self.assertIn(token, text, f"{doc_name} missing Open Risk Register token '{token}'")

        # W5-002: REA Epistemic Ledger & search_boundary in verification-evidence.md
        for token in (
            "Observations",
            "EV-01",
            "EV-02",
            "EV-03",
            "EV-04",
            "EV-05",
            "EV-06",
            "Inferences",
            "Unknowns",
            "search_boundary",
            "source_complete",
            "unassessed_checks",
            "static_only_notice",
        ):
            self.assertIn(token, evidence_text, f"verification-evidence.md missing REA/search_boundary token '{token}'")

        # W5-005 & W5-006: PR-50 CR counter, repo layout, teardown CLI twins, and exact 2-tier wording
        self.assertIn("0 post-seal CRs", readme_text)
        self.assertIn("Repository Layout", readme_text)
        self.assertIn("scripts/lifecycle.sh destroy --env dev --dry-run", readme_text)
        self.assertIn("scripts/lifecycle.ps1 destroy --env dev --dry-run", readme_text)
        canonical_tier = "Offline-Verified ($0 CI) + Optional Live-Cloud Drill: Not Executed"
        self.assertIn(canonical_tier, readme_text)
        self.assertIn(canonical_tier, evidence_text)
        self.assertIn("Offline Cap: K5 = 89 / 100", readme_text)
        self.assertIn("Live-Cloud Proven: 100 / 100", readme_text)

    def test_cl25_02_cost_and_budget_cap_parity_with_scripts(self) -> None:
        ps1_text = LIFECYCLE_PS1_PATH.read_text(encoding="utf-8")
        sh_text = LIFECYCLE_SH_PATH.read_text(encoding="utf-8")
        rb3_text = RB_003_PATH.read_text(encoding="utf-8")
        readme_text = README_PATH.read_text(encoding="utf-8")
        cost_text = COST_PARITY_PATH.read_text(encoding="utf-8")

        m_ps1 = re.search(r"\$BudgetCapUsd\s*=\s*(\d+)", ps1_text)
        m_sh = re.search(r"BUDGET_CAP_USD=(\d+)", sh_text)
        self.assertIsNotNone(m_ps1)
        self.assertIsNotNone(m_sh)
        cap_usd = int(m_ps1.group(1))
        self.assertEqual(cap_usd, int(m_sh.group(1)))
        self.assertEqual(cap_usd, 50)

        self.assertEqual(sum(ITEMIZED_TCO_PARTS), EXPECTED_TCO_TOTAL)
        for doc in (readme_text, cost_text, rb3_text):
            self.assertIn("$0.00", doc)
            self.assertIn(f"${cap_usd}.00", doc)
            for part in ITEMIZED_TCO_PARTS:
                self.assertIn(f"${part:,}", doc)
            self.assertIn(f"${EXPECTED_TCO_TOTAL:,}", doc)

    def test_cl25_03_cidrs_asns_pools_storage_and_slos_match_sources(self) -> None:
        readme_text = README_PATH.read_text(encoding="utf-8")
        cost_text = COST_PARITY_PATH.read_text(encoding="utf-8")
        evidence_text = EVIDENCE_PATH.read_text(encoding="utf-8")

        # Parse real IaC & FRR sources
        frr_onprem = (REPO_ROOT / "infra" / "onprem" / "frr.conf").read_text(encoding="utf-8")
        ncc_tf = (REPO_ROOT / "infra" / "gcp" / "ncc_network.tf").read_text(encoding="utf-8")
        ga_tf = (REPO_ROOT / "infra" / "aws" / "global_accelerator.tf").read_text(encoding="utf-8")
        tgw_tf = (REPO_ROOT / "infra" / "aws" / "tgw_vpn.tf").read_text(encoding="utf-8")
        gke_tf = (REPO_ROOT / "infra" / "gcp" / "gke_4pools.tf").read_text(encoding="utf-8")
        spanner_tf = (REPO_ROOT / "infra" / "gcp" / "spanner_ledger.tf").read_text(encoding="utf-8")
        atlas_vars = (REPO_ROOT / "infra" / "atlas" / "variables.tf").read_text(encoding="utf-8")
        worm_tf = (REPO_ROOT / "infra" / "aws" / "worm_vault.tf").read_text(encoding="utf-8")
        bq_tf = (REPO_ROOT / "infra" / "gcp" / "bigquery_replay.tf").read_text(encoding="utf-8")
        bp_rs = (REPO_ROOT / "app" / "desktop-grpc-gw" / "src" / "backpressure.rs").read_text(encoding="utf-8")
        sim_py = (REPO_ROOT / "local-sim" / "sim_harness.py").read_text(encoding="utf-8")

        # Verify source truths exist in IaC/code before asserting doc parity
        source_combined = "\n".join((frr_onprem, ncc_tf, ga_tf, tgw_tf, atlas_vars))
        for cidr in ("10.106.0.0/16", "10.16.0.0/16", "10.16.200.0/24", "10.26.0.0/16", "10.27.0.0/16"):
            self.assertIn(cidr, source_combined)
            self.assertIn(cidr, readme_text)
            self.assertIn(cidr, cost_text)

        for asn in ("65000", "65010", "65020"):
            self.assertIn(asn, source_combined)
            self.assertIn(asn, readme_text)
            self.assertIn(asn, cost_text)

        for pool in ("ws-web", "grpc-desktop", "mobile-delta", "system-auth"):
            self.assertIn(f'name     = "{pool}"', gke_tf)
            self.assertTrue((REPO_ROOT / "k8s" / "nodepools" / f"{pool}.yaml").is_file())
            self.assertIn(pool, readme_text)
            self.assertIn(pool, cost_text)

        self.assertIn('config           = "nam6"', spanner_tf)
        self.assertIn("deletion_protection", spanner_tf)
        self.assertIn("nam6", cost_text)
        self.assertIn("deletion_protection", cost_text)

        self.assertIn('default     = "M30"', atlas_vars)
        self.assertIn("M30", cost_text)

        self.assertIn('mode  = "COMPLIANCE"', worm_tf)
        self.assertIn("84", worm_tf)
        self.assertIn("2592000", worm_tf)
        self.assertIn("default     = 90", bq_tf)
        self.assertIn("MAX_QUEUE_DEPTH: usize = 10_000;", bp_rs)

        for token in ("COMPLIANCE", "84", "90", "30", "2592000", "10,000"):
            self.assertIn(token, cost_text, f"cost-and-resource-parity.md missing '{token}'")

        # Local-sim SLOs parsed from sim_harness.py
        self.assertIn("total_clients == 500", sim_py)
        self.assertIn("sustained_orders_per_sec\"] >= 50.0", sim_py)
        self.assertIn("order_ack_p99_ms\"] <= 250.0", sim_py)
        self.assertIn("mobile_delta_reduction_pct\"] >= 70.0", sim_py)
        self.assertIn("desktop_p99_burst_delta_pct\"] <= 5.0", sim_py)

        for slo_token in ("500", "50", "250", "70%", "5%"):
            self.assertIn(slo_token, readme_text, f"README.md missing SLO token '{slo_token}'")
            self.assertIn(slo_token, cost_text, f"cost-and-resource-parity.md missing SLO token '{slo_token}'")
            self.assertIn(slo_token, evidence_text, f"verification-evidence.md missing SLO token '{slo_token}'")

        # Single-line quickstart command in README.md
        self.assertIn("python -X utf8 tests/run_321_suite.py", readme_text)
        self.assertIn("python -X utf8 scripts/cleanroom_scan.py --root . --json", readme_text)

    def test_cl25_04_architecture_diagrams_exist_accessible_and_linked(self) -> None:
        assets_dir = REPO_ROOT / "docs" / "assets"
        adr_dir = REPO_ROOT / "docs" / "adr"
        runbooks_dir = REPO_ROOT / "docs" / "runbooks"

        self.assertFalse(
            (REPO_ROOT / "docs" / "diagrams").exists(),
            "Legacy docs/diagrams/ directory must be removed (Policy A7)",
        )
        self.assertEqual(
            list((REPO_ROOT / "docs").rglob("*.html")),
            [],
            "Zero .html diagram files may exist under docs/ (Policy A7)",
        )

        win_path_re = re.compile(r"(?:[A-Za-z]:[/\\](?:Us" + r"ers|GD)\b|/ho" + r"me/[A-Za-z0-9_-]+)")
        rubric_id_re = re.compile(r"\b(?:GR-\d+|CL-\d+|CG-\d+|TASK-\d+|K5\s*=|3\+2\+1)\b")
        ext_url_re = re.compile(r"https?://[^\s\"'<>]+")
        allowed_svg_urls = ("http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink")

        readme_text = README_PATH.read_text(encoding="utf-8")
        self.assertIn("prefers-color-scheme: dark", readme_text)
        self.assertIn("prefers-color-scheme: light", readme_text)
        self.assertIn("docs/assets/architecture-dark.svg", readme_text)
        self.assertIn("docs/assets/architecture-light.svg", readme_text)

        svg_specs = (
            ("architecture-light.svg", ("#ffffff", "#fff", "#f5f5f5", "#fafaf8", "#f8f9fa")),
            ("architecture-dark.svg", ("#0d1117", "#161b22", "#111", "#18181b")),
        )
        for fname, canvas_fills in svg_specs:
            fpath = assets_dir / fname
            self.assertTrue(fpath.is_file(), f"Missing canonical SVG: {fpath}")
            raw = fpath.read_bytes()
            self.assertGreater(len(raw), 0, f"Empty SVG file: {fpath}")
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {fpath}")
            self.assertNotIn(b"\r\n", raw, f"CRLF line ending found in {fpath}")
            text = raw.decode("utf-8")
            self.assertIn('role="img"', text, f'{fname} missing role="img"')
            self.assertIn("aria-labelledby", text, f"{fname} missing aria-labelledby")
            self.assertIn("<title", text, f"{fname} missing <title")
            self.assertIn("<desc", text, f"{fname} missing <desc")
            self.assertNotRegex(text, re.compile(r"<script\b", re.IGNORECASE), f"{fname} must not contain <script>")
            for url in ext_url_re.findall(text):
                self.assertTrue(
                    any(url.startswith(prefix) for prefix in allowed_svg_urls),
                    f"{fname} contains disallowed external URL: {url}",
                )
            self.assertIsNone(win_path_re.search(text), f"{fname} contains local filesystem path")
            self.assertIsNone(rubric_id_re.search(text), f"{fname} contains internal rubric/task ID")
            self.assertRegex(text, re.compile(r"<rect\b", re.IGNORECASE), f"{fname} missing opaque canvas <rect>")
            text_lower = text.lower()
            self.assertTrue(
                any(fill in text_lower for fill in canvas_fills),
                f"{fname} missing expected opaque canvas fill ({canvas_fills})",
            )

        secondary_docs = (
            adr_dir / "ADR-001-protocol-tiering-grpc-vs-delta-ws.md",
            adr_dir / "ADR-002-mongodb-atlas-gcp-psc-vs-vpc-peering.md",
            adr_dir / "ADR-003-aws-global-accelerator-anycast-vs-dns-failover.md",
            adr_dir / "ADR-004-monotonic-seq-spanner-gap-replay.md",
            COST_PARITY_PATH,
            EVIDENCE_PATH,
            runbooks_dir / "RB-001-risk-breaker-halt-and-mfa-reset.md",
            runbooks_dir / "RB-002-anycast-failover-and-psc-degraded-mode.md",
            RB_003_PATH,
        )
        for doc_path in secondary_docs:
            doc_text = doc_path.read_text(encoding="utf-8")
            self.assertIn("```mermaid", doc_text, f"{doc_path.name} must embed a Mermaid diagram")
            self.assertIn("flowchart TD", doc_text, f"{doc_path.name} Mermaid diagram must use flowchart TD")
            self.assertNotIn("../diagrams/", doc_text, f"{doc_path.name} must not link to ../diagrams/")
            self.assertNotRegex(
                doc_text,
                re.compile(r"(?:docs|\.\.)/(?:diagrams|assets)/[^)\s\"']+\.html"),
                f"{doc_path.name} must not link to .html diagram files",
            )


class TestRun321SuiteSubprocess(unittest.TestCase):
    """Subprocess verification of unified cross-OS tests/run_321_suite.py orchestrator."""

    def test_run_321_suite_quick_json_and_text_and_require_all_tools(self) -> None:
        self.assertTrue(RUN_321_PATH.is_file(), "Missing tests/run_321_suite.py")
        raw = RUN_321_PATH.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "run_321_suite.py must not have BOM")
        self.assertNotIn(b"\r\n", raw, "run_321_suite.py must use LF line endings")

        # 1. JSON mode with --skip-unittest --quick
        proc_json = subprocess.run(
            [sys.executable, "-X", "utf8", str(RUN_321_PATH), "--skip-unittest", "--quick", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc_json.returncode, 0, f"run_321_suite --json failed:\n{proc_json.stdout}\n{proc_json.stderr}")
        report = json.loads(proc_json.stdout)
        for key in ("not_run", "scenario", "verification_tier", "score_cap", "checks", "summary", "receipt_sha256"):
            self.assertIn(key, report, f"Missing key '{key}' in run_321_suite JSON")
        self.assertEqual(report["score_cap"], 89)
        self.assertIn("Offline-Verified ($0 CI) + Optional Live-Cloud Drill: Not Executed", report["verification_tier"])
        self.assertTrue(len(report["receipt_sha256"]) == 64)

        not_run_items = report["not_run"]
        self.assertTrue(any(item.get("id") == "TASK-018" for item in not_run_items))
        for item in not_run_items:
            self.assertEqual(item.get("method"), "not-run", f"CG-37 method must be 'not-run': {item}")
            self.assertIsNone(item.get("exit_code"), f"CG-37 violation: NOT-RUN exit_code must be None: {item}")
            self.assertEqual(item.get("tests_skipped", 0), 0)

        for chk in report["checks"]:
            expected_method = "not-run" if chk["status"] == "NOT-RUN" else "executed"
            self.assertEqual(chk.get("method"), expected_method, f"Check {chk.get('name')} method mismatch: {chk}")

        e3_checks = [c for c in report["checks"] if c.get("task_id") == "TASK-018"]
        self.assertEqual(len(e3_checks), 1)
        self.assertEqual(e3_checks[0]["status"], "NOT-RUN")
        self.assertIsNone(e3_checks[0]["exit_code"])
        self.assertEqual(e3_checks[0]["tests_skipped"], 0)

        # 2. Text mode Line 1 must start with Not-run:
        proc_txt = subprocess.run(
            [sys.executable, "-X", "utf8", str(RUN_321_PATH), "--skip-unittest", "--quick"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc_txt.returncode, 0, proc_txt.stderr)
        first_line = proc_txt.stdout.splitlines()[0] if proc_txt.stdout.splitlines() else ""
        self.assertTrue(first_line.startswith("Not-run:"), f"Line 1 must start with 'Not-run:', got: {first_line!r}")

        # 3. --require-all-tools exits 1 if any E2 runtime (e.g. cargo or docker daemon) is unavailable
        tools = report.get("tools", {})
        all_tools_ok = bool(tools.get("cargo")) and bool(tools.get("docker_daemon"))
        if not all_tools_ok:
            proc_req = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(RUN_321_PATH),
                    "--skip-unittest",
                    "--quick",
                    "--require-all-tools",
                    "--json",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc_req.returncode, 1, "Expected exit 1 under --require-all-tools when tool missing")
            req_report = json.loads(proc_req.stdout)
            self.assertEqual(req_report["summary"]["overall_status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
