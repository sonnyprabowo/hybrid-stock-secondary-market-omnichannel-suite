import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OBS_DIR = REPO_ROOT / "k8s" / "observability"
RULES_DIR = OBS_DIR / "rules"
ALERTS_YML = RULES_DIR / "omnichannel_alerts.yml"
ALERTS_TEST_YML = RULES_DIR / "omnichannel_alerts_test.yml"
MONITORING_TF = REPO_ROOT / "infra" / "gcp" / "monitoring.tf"
GCP_VARS_TF = REPO_ROOT / "infra" / "gcp" / "variables.tf"

PROM_IMAGE = (
    "prom/prometheus:v3.16.0"
    "@sha256:e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06"
)
GRAFANA_IMAGE = (
    "grafana/grafana:11.3.0"
    "@sha256:a0f881232a6fb71a0554a47d0fe2203b6888fe77f4cefb7ea62bed7eb54e13c3"
)

EXPECTED_OBS_FILES = (
    "kustomization.yaml",
    "prometheus-deployment.yaml",
    "prometheus-config.yaml",
    "grafana-deployment.yaml",
    "grafana-datasources.yaml",
    "grafana-dashboard.yaml",
    "observability-networkpolicy.yaml",
    "rules/omnichannel_alerts.yml",
    "rules/omnichannel_alerts_test.yml",
)

EXPECTED_ALERTS = (
    "OrderApiFastBurnRate",
    "OrderApiSlowBurnRate",
    "RiskBreakerLatencyWarn",
    "RiskBreakerLatencyCrit",
    "OrderAckLatencyProdHigh",
    "OrderAckLatencyLocalSimHigh",
    "MissedExecutionFills",
    "ScrapeTargetDown",
)

PII_LABEL_DROP_REGEX = (
    r"(email|user_email|account_id|client_ip|bearer|token|authorization|ssn|phone)"
)


def _to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    posix = resolved.as_posix()
    if os.name != "nt" or ":" not in posix:
        return posix
    drive, rest = posix.split(":", 1)
    return f"/mnt/{drive.lower()}{rest}"


def _docker_daemon_ready() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        proc = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return proc.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def inspect_observability_security(yaml_text: str) -> list[str]:
    """Static security inspector for rendered observability YAML."""
    violations: list[str] = []
    if re.search(r"\bprivileged\s*:\s*true\b", yaml_text):
        violations.append("Forbidden privileged: true detected")
    if re.search(r"\bhostNetwork\s*:\s*true\b", yaml_text):
        violations.append("Forbidden hostNetwork: true detected")
    if re.search(r"\bhostPID\s*:\s*true\b", yaml_text):
        violations.append("Forbidden hostPID: true detected")
    if re.search(r"\bhostIPC\s*:\s*true\b", yaml_text):
        violations.append("Forbidden hostIPC: true detected")
    if re.search(r"\brunAsUser\s*:\s*0\b", yaml_text):
        violations.append("Forbidden root runAsUser: 0 detected")
    if re.search(r"\brunAsGroup\s*:\s*0\b", yaml_text):
        violations.append("Forbidden root runAsGroup: 0 detected")
    if re.search(r"\ballowPrivilegeEscalation\s*:\s*true\b", yaml_text):
        violations.append("Forbidden allowPrivilegeEscalation: true detected")
    if re.search(r"\breadOnlyRootFilesystem\s*:\s*false\b", yaml_text):
        violations.append("Forbidden readOnlyRootFilesystem: false detected")
    if re.search(r"\b(?:curl|wget)\b", yaml_text, flags=re.IGNORECASE):
        violations.append("Forbidden curl/wget binary reference detected")
    if "0.0.0.0/0" in yaml_text:
        violations.append("Forbidden public CIDR 0.0.0.0/0 detected")
    if "medium: Memory" not in yaml_text:
        violations.append("Missing bounded tmpfs emptyDir (medium: Memory)")
    if PII_LABEL_DROP_REGEX not in yaml_text:
        violations.append("Missing PII metric_relabel_configs labeldrop regex")
    if re.search(r"\buser_email\s*:\s*\{\{", yaml_text):
        violations.append("Forbidden PII label interpolation in alert definition")
    return violations


class TestPrometheusAlertsAndObservability(unittest.TestCase):
    """Verification for Private-Plane Prometheus + Grafana and GCP Monitoring fallback."""

    def test_required_files_exist_utf8_no_bom_lf(self) -> None:
        all_files = [OBS_DIR / rel for rel in EXPECTED_OBS_FILES] + [MONITORING_TF]
        for path in all_files:
            self.assertTrue(path.is_file(), f"Missing required file: {path}")
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path}")
            self.assertNotIn(b"\r\n", raw, f"CRLF line ending found in {path}")
            raw.decode("utf-8")

    def test_promtool_check_and_test_rules_live(self) -> None:
        if not _docker_daemon_ready():
            self.skipTest("Docker daemon is not running")
        self.assertTrue(ALERTS_YML.is_file(), f"Missing {ALERTS_YML}")
        self.assertTrue(ALERTS_TEST_YML.is_file(), f"Missing {ALERTS_TEST_YML}")
        mount = f"{RULES_DIR.resolve().as_posix()}:/rules:ro"
        for subcmd, target in (
            ("check", "/rules/omnichannel_alerts.yml"),
            ("test", "/rules/omnichannel_alerts_test.yml"),
        ):
            proc = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--entrypoint",
                    "promtool",
                    "-v",
                    mount,
                    PROM_IMAGE,
                    subcmd,
                    "rules",
                    target,
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"promtool {subcmd} rules failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )

    def test_kubectl_kustomize_renders_and_hardened(self) -> None:
        self.assertTrue((OBS_DIR / "kustomization.yaml").is_file(), "Missing kustomization.yaml")
        kubectl_bin = shutil.which("kubectl")
        if kubectl_bin:
            cmd = [kubectl_bin, "kustomize", str(OBS_DIR)]
        elif os.name == "nt" and shutil.which("wsl"):
            cmd = ["wsl", "kubectl", "kustomize", _to_wsl_path(OBS_DIR)]
        else:
            self.fail("kubectl must be installed natively or via WSL")
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"kubectl kustomize failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        rendered = proc.stdout
        self.assertEqual(inspect_observability_security(rendered), [])

        for required_fragment in (
            "namespace: system-auth",
            "workload-pool: system-auth",
            "priorityClassName: pool-system-auth-priority",
            "automountServiceAccountToken: false",
            "runAsNonRoot: true",
            "runAsUser: 65534",
            "runAsGroup: 65534",
            "fsGroup: 65534",
            "allowPrivilegeEscalation: false",
            "readOnlyRootFilesystem: true",
            "type: RuntimeDefault",
            "--storage.tsdb.retention.time=30d",
            "mountPath: /prometheus",
            "medium: Memory",
            "/-/ready",
            "/-/healthy",
            "/api/health",
            "GF_ANALYTICS_REPORTING_ENABLED",
            "GF_ANALYTICS_CHECK_FOR_UPDATES",
            "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES",
            PROM_IMAGE,
            GRAFANA_IMAGE,
            "http://prometheus.internal.example.com:9090",
        ):
            self.assertIn(required_fragment, rendered, f"Missing rendered fragment: {required_fragment}")

    def test_dual_alerting_rules_present_and_pii_free(self) -> None:
        text = ALERTS_YML.read_text(encoding="utf-8")
        for alert_name in EXPECTED_ALERTS:
            self.assertIn(f"alert: {alert_name}", text, f"Missing alert rule: {alert_name}")
        self.assertIn("14.4 * 0.0005", text)
        self.assertIn("6 * 0.0005", text)
        self.assertIn("risk_breaker_trip_latency_seconds >= 3", text)
        self.assertIn("risk_breaker_trip_latency_seconds >= 5", text)
        self.assertIn('env="prod"', text)
        self.assertIn('env="local-sim"', text)
        self.assertIn("increase(missed_fills_total[5m]) > 0", text)
        self.assertIn("up == 0", text)
        for pii_word in ("user_email", "client_ip", "account_id", "bearer", "ssn"):
            self.assertNotIn(pii_word, text, f"PII label {pii_word} must not appear in alert rules")

    def test_gcp_monitoring_tf_fallback_and_lint(self) -> None:
        self.assertTrue(MONITORING_TF.is_file(), f"Missing {MONITORING_TF}")
        self.assertTrue(GCP_VARS_TF.is_file(), f"Missing {GCP_VARS_TF}")
        tf_text = MONITORING_TF.read_text(encoding="utf-8")
        gcp_vars_text = GCP_VARS_TF.read_text(encoding="utf-8")
        self.assertNotRegex(tf_text, r"(?m)^\s*terraform\s*\{")
        self.assertNotRegex(tf_text, r"(?m)^\s*provider\s+\"")
        self.assertEqual(re.findall(r'variable\s+"([^"]+)"', tf_text), [])
        declared_vars = [
            v for v in re.findall(r'variable\s+"([^"]+)"', gcp_vars_text) if v.startswith("monitoring_")
        ]
        self.assertGreaterEqual(len(declared_vars), 4)
        for required_resource in (
            '"monitoring.googleapis.com"',
            "google_monitoring_notification_channel",
            "google_monitoring_alert_policy",
            "google_monitoring_monitored_project",
        ):
            self.assertIn(required_resource, tf_text)
        self.assertIn("@example.com", gcp_vars_text)

        ran_fmt = False
        tf_bin = shutil.which("terraform")
        if tf_bin:
            tf_fmt = subprocess.run(
                [tf_bin, "fmt", "-check", str(MONITORING_TF)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(tf_fmt.returncode, 0, f"terraform fmt failed: {tf_fmt.stderr}")
            ran_fmt = True

        tofu_bin = shutil.which("tofu")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        if tofu_bin:
            tofu_fmt = subprocess.run(
                [tofu_bin, "fmt", "-check", str(MONITORING_TF)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(tofu_fmt.returncode, 0, f"tofu fmt failed: {tofu_fmt.stderr}")
            ran_fmt = True
        elif wsl_bin:
            wsl_tf = _to_wsl_path(MONITORING_TF)
            tofu_fmt = subprocess.run(
                [wsl_bin, "tofu", "fmt", "-check", wsl_tf],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(tofu_fmt.returncode, 0, f"wsl tofu fmt failed: {tofu_fmt.stderr}")
            ran_fmt = True

        self.assertTrue(ran_fmt, "terraform or tofu CLI must be installed natively or via WSL")

        tflint_bin = shutil.which("tflint")
        if tflint_bin:
            tflint_cmd = [
                tflint_bin,
                f"--chdir={MONITORING_TF.parent}",
                "--disable-rule=terraform_required_version",
                "--disable-rule=terraform_required_providers",
            ]
        elif wsl_bin:
            wsl_gcp_dir = _to_wsl_path(MONITORING_TF.parent)
            tflint_cmd = [
                wsl_bin,
                "tflint",
                f"--chdir={wsl_gcp_dir}",
                "--disable-rule=terraform_required_version",
                "--disable-rule=terraform_required_providers",
            ]
        else:
            self.fail("tflint must be installed natively or via WSL")

        tflint = subprocess.run(
            tflint_cmd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            tflint.returncode,
            0,
            f"tflint failed:\nSTDOUT:\n{tflint.stdout}\nSTDERR:\n{tflint.stderr}",
        )

    def test_adversarial_rejects_root_uid_and_missing_tmpfs(self) -> None:
        bad_root = (
            f"runAsUser: 0\nmedium: Memory\n{PII_LABEL_DROP_REGEX}\n"
        )
        self.assertTrue(
            any("runAsUser: 0" in v for v in inspect_observability_security(bad_root))
        )
        bad_tmpfs = f"runAsUser: 65534\n{PII_LABEL_DROP_REGEX}\n"
        self.assertTrue(
            any("medium: Memory" in v for v in inspect_observability_security(bad_tmpfs))
        )

    def test_adversarial_rejects_curl_wget_and_pii_labels(self) -> None:
        bad_curl = (
            f"command: [\"sh\", \"-c\", \"curl -f http://localhost:9090/-/ready\"]\n"
            f"medium: Memory\n{PII_LABEL_DROP_REGEX}\n"
        )
        self.assertTrue(
            any("curl/wget" in v for v in inspect_observability_security(bad_curl))
        )
        bad_pii = "medium: Memory\nuser_email: {{ $labels.user_email }}\n"
        violations = inspect_observability_security(bad_pii)
        self.assertTrue(any("labeldrop" in v for v in violations))
        self.assertTrue(any("PII label" in v for v in violations))

    def test_repo_hygiene_zero_findings(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "scripts/check_repo_hygiene.py", "--root", ".", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"check_repo_hygiene failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_scrape_port_and_networkpolicy_parity(self) -> None:
        prom_cfg = (OBS_DIR / "prometheus-config.yaml").read_text(encoding="utf-8")
        self.assertIn(
            "mobile-delta-gw.mobile-delta.svc.cluster.local:8081",
            prom_cfg,
            "mobile-delta-gw must be scraped on port 8081",
        )
        netpol = (OBS_DIR / "observability-networkpolicy.yaml").read_text(encoding="utf-8")
        self.assertRegex(
            netpol,
            r"-\s*protocol:\s*TCP\s*\n\s*port:\s*8081\b",
            "allow-prometheus-observability must allow TCP egress to port 8081",
        )


if __name__ == "__main__":
    unittest.main()
