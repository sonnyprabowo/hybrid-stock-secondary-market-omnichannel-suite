import importlib.util
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INFRA_GCP_DIR = REPO_ROOT / "infra" / "gcp"
GKE_TF = INFRA_GCP_DIR / "gke_4pools.tf"
APPCHECK_TF = INFRA_GCP_DIR / "firebase_appcheck.tf"
GCP_VARS_TF = INFRA_GCP_DIR / "variables.tf"
GCP_OUTS_TF = INFRA_GCP_DIR / "outputs.tf"
NODEPOOLS_DIR = REPO_ROOT / "k8s" / "nodepools"
POLICIES_DIR = REPO_ROOT / "k8s" / "policies"
POLICY_PY = POLICIES_DIR / "rbac_appcheck_policy.py"

POOLS = ("ws-web", "grpc-desktop", "mobile-delta", "system-auth")
ROLES = ("trader", "read-only-auditor", "risk-platform-operator", "cicd-workload-identity")

NODEPOOL_FILES = (
    "kustomization.yaml",
    "ws-web.yaml",
    "grpc-desktop.yaml",
    "mobile-delta.yaml",
    "system-auth.yaml",
)

POLICY_FILES = (
    "kustomization.yaml",
    "default-deny-networkpolicy.yaml",
    "allow-pool-mesh-networkpolicy.yaml",
    "rbac-4roles.yaml",
    "rbac_appcheck_policy.py",
)


def _to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    posix = resolved.as_posix()
    if os.name != "nt" or ":" not in posix:
        return posix
    drive, rest = posix.split(":", 1)
    return f"/mnt/{drive.lower()}{rest}"


def _load_policy_module():
    if not POLICY_PY.is_file():
        raise FileNotFoundError(f"Missing policy module: {POLICY_PY}")
    spec = importlib.util.spec_from_file_location("rbac_appcheck_policy", POLICY_PY)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load spec for {POLICY_PY}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["rbac_appcheck_policy"] = module
    spec.loader.exec_module(module)
    return module


def inspect_k8s_security_and_rbac(rendered_yaml: str) -> list[str]:
    """Static inspector for rendered Kubernetes YAML security & RBAC invariants."""
    violations: list[str] = []
    if re.search(r"\bprivileged\s*:\s*true\b", rendered_yaml):
        violations.append("Forbidden privileged: true detected")
    if re.search(r"\bhostNetwork\s*:\s*true\b", rendered_yaml):
        violations.append("Forbidden hostNetwork: true detected")
    if re.search(r"\bhostPID\s*:\s*true\b", rendered_yaml):
        violations.append("Forbidden hostPID: true detected")
    if re.search(r"\bhostIPC\s*:\s*true\b", rendered_yaml):
        violations.append("Forbidden hostIPC: true detected")
    if "0.0.0.0/0" in rendered_yaml:
        violations.append("Forbidden public CIDR 0.0.0.0/0 detected")
    if re.search(r"^\s*-\s*['\"]?\*['\"]?\s*$", rendered_yaml, flags=re.MULTILINE):
        violations.append("Forbidden RBAC wildcard '*' list item detected")
    if re.search(r"\b(?:apiGroups|resources|verbs)\s*:\s*\[[^\]]*['\"]\*['\"][^\]]*\]", rendered_yaml):
        violations.append("Forbidden RBAC inline wildcard '*' detected")
    return violations


class TestRbacAppCheckAndGke(unittest.TestCase):
    """Verification tests for 4-pool GKE, Firebase App Check, Kustomize, and 4-role RBAC."""

    def test_required_files_exist_utf8_no_bom_lf(self) -> None:
        expected_files = [
            GKE_TF,
            APPCHECK_TF,
            GCP_VARS_TF,
            GCP_OUTS_TF,
            *(NODEPOOLS_DIR / f for f in NODEPOOL_FILES),
            *(POLICIES_DIR / f for f in POLICY_FILES),
        ]
        for fpath in expected_files:
            with self.subTest(path=str(fpath.relative_to(REPO_ROOT))):
                self.assertTrue(fpath.is_file(), f"Missing owned file: {fpath}")
                raw = fpath.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{fpath.name} has UTF-8 BOM")
                self.assertNotIn(b"\r\n", raw, f"{fpath.name} must use LF line endings")
                raw.decode("utf-8")

    def test_terraform_fmt_tofu_fmt_and_tflint(self) -> None:
        for tf_file in (GKE_TF, APPCHECK_TF):
            self.assertTrue(tf_file.is_file(), f"Missing {tf_file}")

        ran_fmt = False
        tf_bin = shutil.which("terraform")
        if tf_bin:
            fmt_proc = subprocess.run(
                [tf_bin, "fmt", "-check", str(GKE_TF), str(APPCHECK_TF)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                fmt_proc.returncode,
                0,
                f"terraform fmt -check failed:\n{fmt_proc.stdout}\n{fmt_proc.stderr}",
            )
            ran_fmt = True

        tofu_bin = shutil.which("tofu")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        if tofu_bin:
            for tf_file in (GKE_TF, APPCHECK_TF):
                tofu_proc = subprocess.run(
                    [tofu_bin, "fmt", "-check", str(tf_file)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tofu_proc.returncode,
                    0,
                    f"tofu fmt -check failed for {tf_file.name}:\n{tofu_proc.stdout}\n{tofu_proc.stderr}",
                )
            ran_fmt = True
        elif wsl_bin:
            for tf_file in (GKE_TF, APPCHECK_TF):
                tofu_proc = subprocess.run(
                    [wsl_bin, "--cd", str(INFRA_GCP_DIR), "tofu", "fmt", "-check", tf_file.name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tofu_proc.returncode,
                    0,
                    f"wsl tofu fmt -check failed for {tf_file.name}:\n{tofu_proc.stdout}\n{tofu_proc.stderr}",
                )
            ran_fmt = True

        self.assertTrue(ran_fmt, "terraform or tofu CLI must be installed natively or via WSL")

        tflint_bin = shutil.which("tflint")
        if tflint_bin:
            for tf_file in (GKE_TF, APPCHECK_TF):
                tflint_proc = subprocess.run(
                    [
                        tflint_bin,
                        f"--chdir={INFRA_GCP_DIR}",
                        f"--filter={tf_file.name}",
                        "--disable-rule=terraform_required_version",
                        "--disable-rule=terraform_required_providers",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tflint_proc.returncode,
                    0,
                    f"tflint failed for {tf_file.name}:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
                )
        elif wsl_bin:
            for tf_file in (GKE_TF, APPCHECK_TF):
                tflint_proc = subprocess.run(
                    [
                        wsl_bin,
                        "--cd",
                        str(INFRA_GCP_DIR),
                        "tflint",
                        f"--filter={tf_file.name}",
                        "--disable-rule=terraform_required_version",
                        "--disable-rule=terraform_required_providers",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tflint_proc.returncode,
                    0,
                    f"wsl tflint failed for {tf_file.name}:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
                )
        else:
            self.fail("tflint must be installed natively or via WSL")

    def test_gcp_root_coexistence_and_gke_4pools_guardrails(self) -> None:
        gke_src = GKE_TF.read_text(encoding="utf-8")
        appcheck_src = APPCHECK_TF.read_text(encoding="utf-8")
        gcp_vars_src = GCP_VARS_TF.read_text(encoding="utf-8")

        for fname, src in ((GKE_TF.name, gke_src), (APPCHECK_TF.name, appcheck_src)):
            self.assertNotRegex(src, r"^\s*terraform\s*\{", f"{fname} must not declare terraform {{}}")
            self.assertNotRegex(src, r'^\s*provider\s+"google"', f"{fname} must not declare provider google")
            self.assertNotIn("google_service_account_key", src, f"{fname} must not create static SA keys")
            self.assertEqual(re.findall(r'variable\s+"([^"]+)"', src), [], f"{fname} must not duplicate variables.tf")

        all_gcp_vars = re.findall(r'variable\s+"([^"]+)"', gcp_vars_src)
        self.assertGreater(len([v for v in all_gcp_vars if v.startswith("gke_")]), 0)
        self.assertGreater(len([v for v in all_gcp_vars if v.startswith("appcheck_")]), 0)

        self.assertIn("prod-omnichannel-trading-gke", gcp_vars_src)
        self.assertRegex(gke_src, r"location\s*=\s*var\.gke_region")
        self.assertRegex(gcp_vars_src, r'default\s*=\s*"us-central1"')
        self.assertRegex(gke_src, r"remove_default_node_pool\s*=\s*true")
        self.assertRegex(gke_src, r"initial_node_count\s*=\s*1")
        self.assertRegex(gke_src, r"deletion_protection\s*=\s*var\.gke_deletion_protection")
        self.assertRegex(gke_src, r"enable_private_nodes\s*=\s*true")
        self.assertIn("workload_identity_config", gke_src)
        self.assertIn("ip_allocation_policy", gke_src)
        self.assertIn("10.16.64.0/18", gke_src)
        self.assertIn("10.16.128.0/20", gke_src)
        self.assertIn('app       = "hybrid-stock-omnichannel-suite"', gke_src)
        self.assertIn('component = "gke-platform"', gke_src)

        for svc in ("container.googleapis.com", "iamcredentials.googleapis.com", "sts.googleapis.com"):
            self.assertIn(svc, gke_src)
        self.assertRegex(gke_src, r"disable_on_destroy\s*=\s*false")

        node_pools = re.findall(r'resource\s+"google_container_node_pool"\s+"([^"]+)"', gke_src)
        self.assertEqual(len(node_pools), 4, f"Expected 4 node pools, found {node_pools}")
        for pool in POOLS:
            self.assertIn(f'name       = "{pool}"', re.sub(r"\s+", " ", gke_src).replace("name = ", "name       = "))
            self.assertIn(f'"workload-pool" = "{pool}"', gke_src)
            self.assertIn(f'value  = "{pool}"', re.sub(r"\s+", " ", gke_src).replace("value = ", "value  = "))
        self.assertEqual(len(re.findall(r"enable_secure_boot\s*=\s*true", gke_src)), 4)
        self.assertEqual(len(re.findall(r"enable_integrity_monitoring\s*=\s*true", gke_src)), 4)
        self.assertEqual(len(re.findall(r'effect\s*=\s*"NO_SCHEDULE"', gke_src)), 4)
        self.assertGreaterEqual(len(re.findall(r'resource\s+"google_service_account"', gke_src)), 4)

        self.assertIn("firebaseappcheck.googleapis.com", appcheck_src)
        self.assertIn("google_firebase_app_check_service_config", appcheck_src)
        self.assertIn('enforcement_mode = "ENFORCED"', appcheck_src)
        self.assertIn("google_firebase_app_check_play_integrity_config", appcheck_src)
        self.assertIn("google_firebase_app_check_app_attest_config", appcheck_src)
        self.assertIn("google_iam_workload_identity_pool", appcheck_src)
        self.assertIn("google_iam_workload_identity_pool_provider", appcheck_src)
        self.assertIn("https://oidc.example.com/ci", gcp_vars_src)
        self.assertGreaterEqual(len(re.findall(r'resource\s+"google_service_account"', appcheck_src)), 4)

    def test_kubectl_kustomize_nodepools_and_policies(self) -> None:
        kubectl_bin = shutil.which("kubectl")
        self.assertIsNotNone(kubectl_bin, "kubectl CLI must be installed on host")

        np_proc = subprocess.run(
            [kubectl_bin, "kustomize", str(NODEPOOLS_DIR)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            np_proc.returncode,
            0,
            f"kubectl kustomize k8s/nodepools failed:\n{np_proc.stdout}\n{np_proc.stderr}",
        )
        np_yaml = np_proc.stdout
        self.assertEqual(inspect_k8s_security_and_rbac(np_yaml), [])

        for pool in POOLS:
            self.assertIn(f"name: {pool}", np_yaml)
            self.assertIn(f"workload-pool: {pool}", np_yaml)
            self.assertIn(f"value: {pool}", np_yaml)
        self.assertEqual(len(re.findall(r"pod-security\.kubernetes\.io/enforce:\s*restricted", np_yaml)), 4)
        self.assertEqual(len(re.findall(r"pod-security\.kubernetes\.io/audit:\s*restricted", np_yaml)), 4)
        self.assertEqual(len(re.findall(r"pod-security\.kubernetes\.io/warn:\s*restricted", np_yaml)), 4)
        self.assertEqual(len(re.findall(r"kind:\s*ResourceQuota", np_yaml)), 4)
        self.assertEqual(len(re.findall(r"kind:\s*LimitRange", np_yaml)), 4)
        self.assertGreaterEqual(len(re.findall(r"runAsNonRoot:\s*true", np_yaml)), 4)
        self.assertGreaterEqual(len(re.findall(r"allowPrivilegeEscalation:\s*false", np_yaml)), 4)
        self.assertGreaterEqual(len(re.findall(r"readOnlyRootFilesystem:\s*true", np_yaml)), 4)
        self.assertGreaterEqual(len(re.findall(r"type:\s*RuntimeDefault", np_yaml)), 4)
        self.assertIn("ALL", np_yaml)
        self.assertIn("NoSchedule", np_yaml)

        pol_proc = subprocess.run(
            [kubectl_bin, "kustomize", str(POLICIES_DIR)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            pol_proc.returncode,
            0,
            f"kubectl kustomize k8s/policies failed:\n{pol_proc.stdout}\n{pol_proc.stderr}",
        )
        pol_yaml = pol_proc.stdout
        self.assertEqual(inspect_k8s_security_and_rbac(pol_yaml), [])

        for pool in POOLS:
            self.assertRegex(
                pol_yaml,
                rf"name:\s*default-deny-all[\s\S]{{0,120}}namespace:\s*{pool}\b",
            )
        self.assertIn("10.16.200.0/24", pol_yaml)
        self.assertIn("port: 27017", pol_yaml)
        self.assertIn("10.106.10.0/24", pol_yaml)
        self.assertIn("port: 8443", pol_yaml)
        self.assertIn("port: 9443", pol_yaml)
        self.assertIn("port: 53", pol_yaml)
        for role_name in ROLES:
            self.assertIn(role_name, pol_yaml)

    def test_adversarial_k8s_static_inspector_catches_violations(self) -> None:
        bad_yaml = (
            "securityContext:\n  privileged: true\n"
            "hostNetwork: true\n"
            "cidr: 0.0.0.0/0\n"
            "verbs: ['*']\n"
        )
        hits = inspect_k8s_security_and_rbac(bad_yaml)
        self.assertGreaterEqual(len(hits), 4, f"Expected all 4 adversarial violations caught, got {hits}")

    def test_rbac_appcheck_policy_3_2_1_matrix(self) -> None:
        mod = _load_policy_module()
        engine = mod.RbacAppCheckEngine()

        valid_play = mod.AppCheckAttestation(
            provider="play_integrity",
            token_digest="sha256-play-valid-001",
            is_valid=True,
        )
        valid_attest = mod.AppCheckAttestation(
            provider="app_attest",
            token_digest="sha256-ios-valid-001",
            is_valid=True,
        )

        # Normal 1: Trader reads/writes own account; mobile with valid Play Integrity & App Attest succeeds
        res_trader_web = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-100",
            action="orders:create",
            channel="WEB",
        )
        self.assertEqual(res_trader_web.status_code, 200)
        self.assertTrue(res_trader_web.allowed)

        res_mobile_play = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-100",
            action="orders:read",
            channel="MOBILE",
            app_check=valid_play,
        )
        self.assertEqual(res_mobile_play.status_code, 200)

        res_mobile_ios = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-100",
            action="fills:read",
            channel="MOBILE",
            app_check=valid_attest,
        )
        self.assertEqual(res_mobile_ios.status_code, 200)

        # Normal 2: Read-Only Auditor reads all via bounded cursor pagination <= 100
        res_auditor = engine.authorize(
            role="read-only-auditor",
            actor_id="auditor-01",
            actor_account_id="*",
            target_account_id="acct-999",
            action="audit:read",
            channel="WEB",
            page_size=100,
        )
        self.assertEqual(res_auditor.status_code, 200)
        sample_records = [{"seq": i} for i in range(1, 151)]
        page1 = engine.paginate(sample_records, cursor=None, page_size=100)
        self.assertEqual(len(page1["items"]), 100)
        self.assertEqual(page1["next_cursor"], "100")
        page2 = engine.paginate(sample_records, cursor=page1["next_cursor"], page_size=100)
        self.assertEqual(len(page2["items"]), 50)
        self.assertIsNone(page2["next_cursor"])

        # Normal 3: Risk/Platform Operator WITH hardware-backed MFA resets breaker (200); CI/CD deploys
        res_op_mfa = engine.authorize(
            role="risk-platform-operator",
            actor_id="op-mfa-001",
            actor_account_id="system",
            target_account_id="system",
            action="risk_breaker:reset",
            channel="SYSTEM",
            mfa_verified=True,
            mfa_type="FIDO2",
            mfa_assertion_digest="fido2-assert-sha256-001",
        )
        self.assertEqual(res_op_mfa.status_code, 200)
        self.assertTrue(res_op_mfa.allowed)

        res_cicd = engine.authorize(
            role="cicd-workload-identity",
            actor_id="gh-wif-runner",
            actor_account_id="cicd",
            target_account_id="cicd",
            action="infra:deploy",
            channel="SYSTEM",
        )
        self.assertEqual(res_cicd.status_code, 200)

        # Edge 1: Pagination > 100 or <= 0 rejected 400 ERR_PAGINATION_LIMIT
        res_over_page = engine.authorize(
            role="read-only-auditor",
            actor_id="auditor-01",
            actor_account_id="*",
            target_account_id="acct-999",
            action="audit:read",
            channel="WEB",
            page_size=101,
        )
        self.assertEqual(res_over_page.status_code, 400)
        self.assertEqual(res_over_page.error_code, "ERR_PAGINATION_LIMIT")

        # Edge 2: Default-deny on unauthenticated, unknown roles, Auditor write, CI/CD order read
        for bad_role, action in (
            (None, "orders:read"),
            ("guest-unknown", "orders:read"),
            ("read-only-auditor", "orders:create"),
            ("cicd-workload-identity", "orders:read"),
            ("risk-platform-operator", "orders:create"),
        ):
            res_deny = engine.authorize(
                role=bad_role,
                actor_id="actor-x",
                actor_account_id="acct-100",
                target_account_id="acct-100",
                action=action,
                channel="WEB",
            )
            self.assertIn(res_deny.status_code, (401, 403))
            self.assertFalse(res_deny.allowed)

        # Adversarial 1: Mobile without or with tampered App Check rejected 401 ERR_ATTEST_FAIL
        res_no_appcheck = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-100",
            action="orders:create",
            channel="MOBILE",
            app_check=None,
        )
        self.assertEqual(res_no_appcheck.status_code, 401)
        self.assertEqual(res_no_appcheck.error_code, "ERR_ATTEST_FAIL")

        tampered_appcheck = mod.AppCheckAttestation(
            provider="play_integrity",
            token_digest="sha256-tampered-000",
            is_valid=False,
        )
        res_tampered = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-100",
            action="orders:create",
            channel="MOBILE",
            app_check=tampered_appcheck,
        )
        self.assertEqual(res_tampered.status_code, 401)
        self.assertEqual(res_tampered.error_code, "ERR_ATTEST_FAIL")

        # Adversarial 2: Cross-account read, audit-admin read by Trader, and non-MFA / Trader / Auditor reset rejected 403
        res_cross = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-200",
            action="orders:read",
            channel="WEB",
        )
        self.assertEqual(res_cross.status_code, 403)

        res_trader_audit = engine.authorize(
            role="trader",
            actor_id="trader-01",
            actor_account_id="acct-100",
            target_account_id="acct-100",
            action="audit:read",
            channel="WEB",
        )
        self.assertEqual(res_trader_audit.status_code, 403)

        for role_name, mfa_ok, mfa_kind in (
            ("trader", True, "FIDO2"),
            ("read-only-auditor", True, "FIDO2"),
            ("risk-platform-operator", False, "NONE"),
            ("risk-platform-operator", True, "SMS_OTP"),
        ):
            res_reset_deny = engine.authorize(
                role=role_name,
                actor_id="actor-reset",
                actor_account_id="system",
                target_account_id="system",
                action="risk_breaker:reset",
                channel="SYSTEM",
                mfa_verified=mfa_ok,
                mfa_type=mfa_kind,
                mfa_assertion_digest="digest" if mfa_ok else "",
            )
            self.assertEqual(res_reset_deny.status_code, 403)
            self.assertFalse(res_reset_deny.allowed)


if __name__ == "__main__":
    unittest.main()
