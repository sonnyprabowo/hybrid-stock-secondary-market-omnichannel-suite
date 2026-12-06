"""Verification tests for Keyless OIDC WIF CI/CD, 4-OS IaC lockfiles, K8s image refs, ADRs, and Runbooks."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
CI_WORKFLOW = WORKFLOWS_DIR / "ci-lint-security.yml"
CD_WORKFLOW = WORKFLOWS_DIR / "cd-oidc-wif-deploy.yml"

INFRA_DIR = REPO_ROOT / "infra"
INFRA_ROOTS = ("aws", "gcp", "atlas")
REQUIRED_PLATFORMS = ("linux_amd64", "windows_amd64", "darwin_amd64", "darwin_arm64")

ADR_FILES = (
    REPO_ROOT / "docs" / "adr" / "ADR-001-protocol-tiering-grpc-vs-delta-ws.md",
    REPO_ROOT / "docs" / "adr" / "ADR-002-mongodb-atlas-gcp-psc-vs-vpc-peering.md",
    REPO_ROOT / "docs" / "adr" / "ADR-003-aws-global-accelerator-anycast-vs-dns-failover.md",
    REPO_ROOT / "docs" / "adr" / "ADR-004-monotonic-seq-spanner-gap-replay.md",
)

RUNBOOK_FILES = (
    REPO_ROOT / "docs" / "runbooks" / "RB-001-risk-breaker-halt-and-mfa-reset.md",
    REPO_ROOT / "docs" / "runbooks" / "RB-002-anycast-failover-and-psc-degraded-mode.md",
    REPO_ROOT / "docs" / "runbooks" / "RB-003-offline-ci-and-live-drill-teardown.md",
)

ACTIONLINT_IMAGE = (
    "rhysd/actionlint:1.7.12"
    "@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667"
)

USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
SHA40_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*@[0-9a-f]{40}$")
RUNS_ON_RE = re.compile(r"^\s*runs-on:\s*([^\s#]+)")
REPEATED_DIGEST_RE = re.compile(r"@sha256:([0-9a-f])\1{63}\b")


def _to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    if resolved.drive:
        drive = resolved.drive.rstrip(":").lower()
        rest = resolved.as_posix().split(":", 1)[1]
        return f"/mnt/{drive}{rest}"
    return resolved.as_posix()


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


def validate_workflow_text(text: str, filename: str, require_wif_deploy: bool = False) -> list[str]:
    """Validate GitHub Actions workflow security controls (SHA pins, least privilege, OIDC WIF)."""
    violations: list[str] = []
    lines = text.splitlines()

    if not re.search(r"^permissions:\s*\n\s+contents:\s*read\b", text, re.MULTILINE):
        violations.append(f"{filename}: missing least-privilege top-level 'permissions: contents: read'")
    if re.search(r"^permissions:\s*write-all\b", text, re.MULTILINE):
        violations.append(f"{filename}: forbidden top-level 'permissions: write-all'")

    for lineno, line in enumerate(lines, start=1):
        m_runs = RUNS_ON_RE.match(line)
        if m_runs:
            runner = m_runs.group(1).strip("'\"")
            if "self-hosted" in runner.lower():
                violations.append(f"{filename}:{lineno}: forbidden self-hosted runner '{runner}'")
            elif runner != "ubuntu-latest":
                violations.append(f"{filename}:{lineno}: runner must be ubuntu-latest, got '{runner}'")

        m_uses = USES_RE.match(line)
        if m_uses:
            target = m_uses.group(1).strip("'\"")
            if not target.startswith("./") and not SHA40_RE.match(target):
                violations.append(f"{filename}:{lineno}: unpinned external action '{target}'")

    if "actions/checkout@" in text and "persist-credentials: false" not in text:
        violations.append(f"{filename}: actions/checkout must set 'persist-credentials: false'")

    for secret_key in ("credentials_json", "AWS_SECRET_ACCESS_KEY", "GOOGLE_CREDENTIALS"):
        if secret_key in text:
            violations.append(f"{filename}: forbidden static credential token '{secret_key}'")
    if re.search(r'"type"\s*:\s*"service_account"', text):
        violations.append(f"{filename}: forbidden static service_account JSON key")

    if require_wif_deploy:
        if "id-token: write" not in text:
            violations.append(f"{filename}: missing job-level 'id-token: write' for keyless OIDC WIF")
        if "vars.ENABLE_WIF_DEPLOY == 'true'" not in text:
            violations.append(f"{filename}: missing fork-safe 'vars.ENABLE_WIF_DEPLOY == \\'true\\'' guard")
        if "pull_request.head.repo.fork" not in text and "github.event_name == 'workflow_dispatch'" not in text:
            violations.append(f"{filename}: missing fork-safe event guard alongside ENABLE_WIF_DEPLOY")
        if "google-github-actions/auth@" not in text:
            violations.append(f"{filename}: missing google-github-actions/auth OIDC step")
        if "aws-actions/configure-aws-credentials@" not in text:
            violations.append(f"{filename}: missing aws-actions/configure-aws-credentials OIDC step")

    return violations


def validate_lockfile_text(text: str, filename: str) -> list[str]:
    """Validate .terraform.lock.hcl contains all 4 OS platforms and real h1:/zh: hashes."""
    violations: list[str] = []
    if 'provider "' not in text:
        violations.append(f"{filename}: missing provider block")
        return violations

    provider_blocks = re.findall(r'provider\s+"([^"]+)"\s*\{(.*?)\n\}', text, re.DOTALL)
    if not provider_blocks:
        violations.append(f"{filename}: could not parse provider block")
        return violations

    for prov_name, body in provider_blocks:
        if "h1:" not in body or "zh:" not in body:
            violations.append(f"{filename}: provider {prov_name} missing h1:/zh: hashes")
        if "constraints" not in body or "version" not in body:
            violations.append(f"{filename}: provider {prov_name} missing version/constraints")

    if "h1:" not in text or "zh:" not in text:
        violations.append(f"{filename}: missing cryptographic h1:/zh: hashes")

    zh_count = len(re.findall(r'"zh:[0-9a-f]{64}"', text))
    h1_count = len(re.findall(r'"h1:[^"]+"', text))
    if zh_count == 0 or h1_count < 4 * len(provider_blocks):
        violations.append(
            f"{filename}: expected >= {4 * len(provider_blocks)} h1: hashes (4 OS platforms per provider), got {h1_count}"
        )

    return violations


def validate_doc_text(text: str, filename: str) -> list[str]:
    """Validate ADR/Runbook markdown structure (Mermaid diagram and CLI snippets)."""
    violations: list[str] = []
    if "```mermaid" not in text or "flowchart TD" not in text:
        violations.append(f"{filename}: missing flowchart TD Mermaid diagram")
    if "../diagrams/" in text or re.search(r"(?:docs|\.\.)/(?:diagrams|assets)/[^)\s\"']+\.html", text):
        violations.append(f"{filename}: forbidden legacy ../diagrams/ or .html diagram link")
    if not re.search(r"\\\r?\n", text):
        violations.append(f"{filename}: missing multi-line backslash-continued CLI command")
    return violations


class TestWorkflowsAndIaC(unittest.TestCase):
    """Verification suite for CI/CD workflows, IaC lockfiles, K8s images, and operational docs."""

    def test_workflows_exist_with_utf8_lf_and_security_controls(self) -> None:
        for wf, require_wif in ((CI_WORKFLOW, False), (CD_WORKFLOW, True)):
            with self.subTest(workflow=wf.name):
                self.assertTrue(wf.is_file(), f"Missing workflow: {wf}")
                raw = wf.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{wf.name} must not have UTF-8 BOM")
                self.assertNotIn(b"\r\n", raw, f"{wf.name} must use LF line endings")
                text = raw.decode("utf-8")
                self.assertEqual(
                    validate_workflow_text(text, wf.name, require_wif_deploy=require_wif),
                    [],
                )

        cd_text = CD_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("- plan\n", cd_text)
        self.assertIn("- plan-destroy\n", cd_text)
        self.assertNotIn("- apply\n", cd_text)

    def test_k8s_image_refs_have_no_latest_or_placeholder_digests(self) -> None:
        nodepools_dir = REPO_ROOT / "k8s" / "nodepools"
        for manifest in sorted(nodepools_dir.glob("*.yaml")):
            text = manifest.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"image:\s*\S+:latest\b", f"{manifest.name} must not use :latest")
            self.assertIsNone(
                REPEATED_DIGEST_RE.search(text),
                f"{manifest.name} contains repeated-character placeholder @sha256 digest",
            )

        grafana_manifest = REPO_ROOT / "k8s" / "observability" / "grafana-deployment.yaml"
        grafana_text = grafana_manifest.read_text(encoding="utf-8")
        self.assertRegex(grafana_text, r"@sha256:[0-9a-f]{64}\b", "grafana-deployment.yaml must pin a real @sha256 digest")
        self.assertIsNone(
            REPEATED_DIGEST_RE.search(grafana_text),
            "grafana-deployment.yaml contains repeated-character placeholder @sha256 digest",
        )

    def test_live_actionlint_passes_both_workflows(self) -> None:
        self.assertTrue(CI_WORKFLOW.is_file(), f"Missing {CI_WORKFLOW}")
        self.assertTrue(CD_WORKFLOW.is_file(), f"Missing {CD_WORKFLOW}")

        actionlint_bin = shutil.which("actionlint")
        if actionlint_bin:
            cmd = [actionlint_bin, str(CI_WORKFLOW), str(CD_WORKFLOW)]
        elif _docker_daemon_ready():
            cmd = [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{WORKFLOWS_DIR.resolve().as_posix()}:/workflows:ro",
                ACTIONLINT_IMAGE,
                "/workflows/ci-lint-security.yml",
                "/workflows/cd-oidc-wif-deploy.yml",
            ]
        else:
            self.skipTest("Docker daemon is not running and actionlint binary is not installed")

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(
            proc.returncode,
            0,
            f"actionlint failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )

    def test_versions_tf_and_4os_lockfiles_across_all_roots(self) -> None:
        aws_versions = INFRA_DIR / "aws" / "versions.tf"
        gcp_versions = INFRA_DIR / "gcp" / "versions.tf"
        atlas_versions = INFRA_DIR / "atlas" / "versions.tf"
        for vf in (aws_versions, gcp_versions, atlas_versions):
            self.assertTrue(vf.is_file(), f"Missing versions.tf: {vf}")
            raw = vf.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{vf} has UTF-8 BOM")
            self.assertNotIn(b"\r\n", raw, f"{vf} must use LF line endings")

        aws_v_text = aws_versions.read_text(encoding="utf-8")
        self.assertIn("hashicorp/aws", aws_v_text)
        self.assertNotRegex(
            aws_v_text,
            r'^\s*provider\s+"aws"',
            'infra/aws/versions.tf must NOT duplicate provider "aws" defined in global_accelerator.tf',
        )

        gcp_v_text = gcp_versions.read_text(encoding="utf-8")
        self.assertIn("hashicorp/google", gcp_v_text)

        for root_name in INFRA_ROOTS:
            root_dir = INFRA_DIR / root_name
            lock_path = root_dir / ".terraform.lock.hcl"
            with self.subTest(root=root_name):
                self.assertTrue(lock_path.is_file(), f"Missing 4-OS lockfile: {lock_path}")
                raw = lock_path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{lock_path} has UTF-8 BOM")
                self.assertNotIn(b"\r\n", raw, f"{lock_path} must use LF line endings")
                lock_text = raw.decode("utf-8")
                self.assertEqual(validate_lockfile_text(lock_text, str(lock_path)), [])
                self.assertFalse(
                    (root_dir / ".terraform").exists(),
                    f"Temporary .terraform directory must be removed from {root_dir}",
                )

    def test_iac_fmt_and_tflint_zero_disabled_rules(self) -> None:
        tf_bin = shutil.which("terraform")
        wsl_bin = shutil.which("wsl")
        tofu_bin = shutil.which("tofu")
        tflint_bin = shutil.which("tflint")

        if tf_bin:
            fmt_proc = subprocess.run(
                [tf_bin, "fmt", "-check", "-recursive", str(INFRA_DIR)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(fmt_proc.returncode, 0, f"terraform fmt failed: {fmt_proc.stdout}{fmt_proc.stderr}")

        if wsl_bin and os.name == "nt":
            tofu_fmt = subprocess.run(
                [wsl_bin, "tofu", "fmt", "-check", "-recursive", _to_wsl_path(INFRA_DIR)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(tofu_fmt.returncode, 0, f"tofu fmt failed: {tofu_fmt.stdout}{tofu_fmt.stderr}")
            for root_name in INFRA_ROOTS:
                wsl_root = _to_wsl_path(INFRA_DIR / root_name)
                lint_proc = subprocess.run(
                    [wsl_bin, "tflint", f"--chdir={wsl_root}"],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                self.assertEqual(
                    lint_proc.returncode,
                    0,
                    f"wsl tflint failed in infra/{root_name}: {lint_proc.stdout}{lint_proc.stderr}",
                )
        elif tofu_bin and tflint_bin:
            tofu_fmt = subprocess.run(
                [tofu_bin, "fmt", "-check", "-recursive", str(INFRA_DIR)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(tofu_fmt.returncode, 0, f"tofu fmt failed: {tofu_fmt.stdout}{tofu_fmt.stderr}")
            for root_name in INFRA_ROOTS:
                lint_proc = subprocess.run(
                    [tflint_bin, f"--chdir={INFRA_DIR / root_name}"],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                self.assertEqual(
                    lint_proc.returncode,
                    0,
                    f"tflint failed in infra/{root_name}: {lint_proc.stdout}{lint_proc.stderr}",
                )
        else:
            self.fail("Neither WSL tofu/tflint nor native tofu/tflint is available")

    def test_adrs_and_runbooks_complete_and_clean(self) -> None:
        for doc_path in (*ADR_FILES, *RUNBOOK_FILES):
            with self.subTest(doc=doc_path.name):
                self.assertTrue(doc_path.is_file(), f"Missing doc: {doc_path}")
                raw = doc_path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{doc_path.name} has UTF-8 BOM")
                self.assertNotIn(b"\r\n", raw, f"{doc_path.name} must use LF line endings")
                text = raw.decode("utf-8")
                self.assertEqual(validate_doc_text(text, doc_path.name), [])

        rb1 = RUNBOOK_FILES[0].read_text(encoding="utf-8")
        self.assertIn("5 s", rb1)
        self.assertIn("MFA", rb1)

        rb2 = RUNBOOK_FILES[1].read_text(encoding="utf-8")
        self.assertIn("Global Accelerator", rb2)
        self.assertIn("10.16.200.0/24", rb2)
        self.assertIn("30 s", rb2)

        rb3 = RUNBOOK_FILES[2].read_text(encoding="utf-8")
        self.assertIn("$0.00", rb3)
        self.assertIn("$50.00", rb3)
        self.assertIn("$21,420", rb3)
        self.assertIn("scripts/lifecycle.sh destroy --env dev --dry-run", rb3)
        self.assertIn("scripts/lifecycle.ps1 destroy --env dev --dry-run", rb3)

        scan_proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / "check_repo_hygiene.py"), "--root", ".", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(scan_proc.returncode, 0, f"check_repo_hygiene failed: {scan_proc.stdout}{scan_proc.stderr}")
        report = json.loads(scan_proc.stdout)
        self.assertEqual(report["findings_count"], 0)

    def test_adversarial_insecure_workflows_lockfiles_and_docs_rejected(self) -> None:
        unpinned_wf = (
            "name: bad\non: [push]\npermissions:\n  contents: read\n"
            "jobs:\n  lint:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: actions/checkout@v4\n        with:\n          persist-credentials: false\n"
        )
        self.assertTrue(
            any("unpinned" in v for v in validate_workflow_text(unpinned_wf, "unpinned.yml")),
            "Must reject unpinned @v4 Action tag",
        )

        static_key_wf = (
            "name: bad\non: [workflow_dispatch]\npermissions:\n  contents: read\n"
            "jobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
            "        with:\n          persist-credentials: false\n"
            "      - env:\n          AWS_SECRET_ACCESS_KEY: bad\n"
        )
        self.assertTrue(
            any("AWS_SECRET_ACCESS_KEY" in v for v in validate_workflow_text(static_key_wf, "key.yml")),
            "Must reject static credentials",
        )

        self_hosted_wf = (
            "name: bad\non: [push]\npermissions:\n  contents: read\n"
            "jobs:\n  lint:\n    runs-on: self-hosted\n    steps:\n"
            "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
            "        with:\n          persist-credentials: false\n"
        )
        self.assertTrue(
            any("self-hosted" in v for v in validate_workflow_text(self_hosted_wf, "sh.yml")),
            "Must reject self-hosted runner",
        )

        unguarded_cd = (
            "name: bad-cd\non: [workflow_dispatch]\npermissions:\n  contents: read\n"
            "jobs:\n  deploy:\n    runs-on: ubuntu-latest\n    permissions:\n      contents: read\n      id-token: write\n"
            "    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
            "        with:\n          persist-credentials: false\n"
        )
        self.assertTrue(
            any("ENABLE_WIF_DEPLOY" in v for v in validate_workflow_text(unguarded_cd, "cd.yml", require_wif_deploy=True)),
            "Must reject deploy workflow missing ENABLE_WIF_DEPLOY guard",
        )

        single_os_lock = (
            'provider "registry.opentofu.org/hashicorp/aws" {\n'
            '  version = "6.75.0"\n'
            '  constraints = "~> 6.0"\n'
            '  hashes = [\n'
            '    "h1:onlyonehash=",\n'
            '    "zh:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",\n'
            '  ]\n'
            '}\n'
        )
        self.assertTrue(
            any("4 OS platforms" in v for v in validate_lockfile_text(single_os_lock, "bad.lock.hcl")),
            "Must reject 1-OS lockfile with fewer than 4 h1: platform hashes",
        )

        bad_doc = "# ADR-999\nPlain text without diagram or CLI snippet.\n"
        doc_errs = validate_doc_text(bad_doc, "bad.md")
        self.assertTrue(any("Mermaid" in e for e in doc_errs))
        self.assertTrue(any("CLI" in e for e in doc_errs))

        legacy_diag_doc = "# ADR-998\n```mermaid\nflowchart TD\n  A[\"A\"] --> B[\"B\"]\n```\n[h](../diagrams/arch.html)\n```\nx \\\ny\n```\n"
        self.assertTrue(any("legacy" in e for e in validate_doc_text(legacy_diag_doc, "legacy.md")))


if __name__ == "__main__":
    unittest.main()
