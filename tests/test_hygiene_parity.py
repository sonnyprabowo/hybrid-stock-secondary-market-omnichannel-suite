import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
PS1_SCRIPT = SCRIPTS_DIR / "lifecycle.ps1"
SH_SCRIPT = SCRIPTS_DIR / "lifecycle.sh"
LIB_SH = SCRIPTS_DIR / "lib.sh"
SCANNER_SCRIPT = SCRIPTS_DIR / "cleanroom_scan.py"

PS_EXE = shutil.which("pwsh") or (shutil.which("powershell.exe") if os.name == "nt" else None)
WSL_EXE = shutil.which("wsl")
BASH_EXE = shutil.which("bash")


def _to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    rest = resolved.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{rest}"


def _run_ps1(args: list[str]) -> subprocess.CompletedProcess:
    cmd = [PS_EXE, "-NoProfile", "-File", str(PS1_SCRIPT), *args]
    return subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=30)


def _run_sh(args: list[str]) -> subprocess.CompletedProcess:
    if WSL_EXE:
        cmd = [WSL_EXE, "bash", _to_wsl_path(SH_SCRIPT), *args]
    else:
        cmd = [BASH_EXE, str(SH_SCRIPT), *args]
    return subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=30)


class TestHygieneAndParity(unittest.TestCase):
    def test_license_single_canonical_apache2(self) -> None:
        license_path = REPO_ROOT / "LICENSE"
        self.assertTrue(license_path.is_file(), "Root LICENSE file must exist")
        raw = license_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "LICENSE must not have UTF-8 BOM")
        self.assertNotIn(b"\r\n", raw, "LICENSE must use LF line endings")
        text = raw.decode("utf-8")
        self.assertIn("Apache License", text)
        self.assertIn("Version 2.0", text)
        self.assertIn("Copyright 2026 Sonny Ariyanto Prabowo", text)
        for forbidden in ("LICENSE.txt", "LICENSE_CHOICE.md", "LICENSE.md"):
            self.assertFalse((REPO_ROOT / forbidden).exists(), f"Duplicate license {forbidden} forbidden")

    def test_gitattributes_policy_a3(self) -> None:
        ga_path = REPO_ROOT / ".gitattributes"
        self.assertTrue(ga_path.is_file(), ".gitattributes must exist")
        raw = ga_path.read_bytes()
        self.assertNotIn(b"\r\n", raw, ".gitattributes must use LF line endings")
        lines = [line.strip() for line in raw.decode("utf-8").splitlines() if line.strip() and not line.strip().startswith("#")]
        self.assertIn("* text=auto eol=lf", lines)
        self.assertIn("*.ps1 text eol=crlf", lines)
        self.assertIn("*.sh text eol=lf", lines)
        generated_lines = [line for line in lines if "linguist-generated=true" in line]
        self.assertEqual(generated_lines, ["**/.terraform.lock.hcl linguist-generated=true"])

    def test_gitignore_required_entries(self) -> None:
        gi_path = REPO_ROOT / ".gitignore"
        self.assertTrue(gi_path.is_file(), ".gitignore must exist")
        raw = gi_path.read_bytes()
        self.assertNotIn(b"\r\n", raw, ".gitignore must use LF line endings")
        text = raw.decode("utf-8")
        for pattern in (
            "__pycache__/",
            "*.pyc",
            ".terraform/",
            ".venv/",
            "*.tfstate*",
            ".env",
            ".env.*",
            "node_modules/",
            "target/",
            ".pytest_cache/",
            "dist/",
        ):
            self.assertIn(pattern, text, f".gitignore missing {pattern}")

    def test_script_line_endings_and_shebang(self) -> None:
        for sh_file in (LIB_SH, SH_SCRIPT):
            self.assertTrue(sh_file.is_file(), f"{sh_file} must exist")
            raw = sh_file.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{sh_file.name} must not have BOM")
            self.assertNotIn(b"\r\n", raw, f"{sh_file.name} must use LF line endings")

        sh_text = SH_SCRIPT.read_text(encoding="utf-8")
        self.assertTrue(sh_text.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail", sh_text)

        self.assertTrue(PS1_SCRIPT.is_file(), "scripts/lifecycle.ps1 must exist")
        ps_raw = PS1_SCRIPT.read_bytes()
        self.assertIn(b"\r\n", ps_raw, "scripts/lifecycle.ps1 must use CRLF line endings")
        ps_text = ps_raw.decode("utf-8")
        self.assertNotIn("ExecutionPolicy Bypass", ps_text)

    @unittest.skipUnless(PS_EXE is not None, "PowerShell executable not available")
    @unittest.skipUnless(WSL_EXE is not None or BASH_EXE is not None, "Bash/WSL not available")
    def test_lifecycle_parity_valid_verbs_and_envs(self) -> None:
        self.assertTrue(PS1_SCRIPT.is_file(), "lifecycle.ps1 missing")
        self.assertTrue(SH_SCRIPT.is_file(), "lifecycle.sh missing")
        for verb in ("preview", "create", "change", "destroy"):
            for env in ("dev", "prod"):
                with self.subTest(verb=verb, env=env):
                    args = [verb, "--env", env, "--dry-run", "--json"]
                    ps_res = _run_ps1(args)
                    sh_res = _run_sh(args)
                    self.assertEqual(ps_res.returncode, 0, f"ps1 failed: {ps_res.stderr}")
                    self.assertEqual(sh_res.returncode, 0, f"sh failed: {sh_res.stderr}")
                    ps_norm = ps_res.stdout.replace("\r\n", "\n").strip()
                    sh_norm = sh_res.stdout.replace("\r\n", "\n").strip()
                    self.assertEqual(ps_norm, sh_norm, "Normalized JSON stdout mismatch between ps1 and sh")
                    payload = json.loads(ps_norm)
                    self.assertEqual(payload["verb"], verb)
                    self.assertEqual(payload["env"], env)
                    self.assertEqual(payload["project_slug"], "hybrid-stock-omnichannel-suite")
                    self.assertEqual(payload["teardown_label"], "app=hybrid-stock-omnichannel-suite")
                    self.assertEqual(payload["deletion_protection"], env == "prod")
                    self.assertEqual(payload["budget_cap_usd"], 50)
                    self.assertIs(payload["dry_run"], True)

    @unittest.skipUnless(PS_EXE is not None, "PowerShell executable not available")
    @unittest.skipUnless(WSL_EXE is not None or BASH_EXE is not None, "Bash/WSL not available")
    def test_lifecycle_parity_invalid_inputs(self) -> None:
        self.assertTrue(PS1_SCRIPT.is_file(), "lifecycle.ps1 missing")
        self.assertTrue(SH_SCRIPT.is_file(), "lifecycle.sh missing")
        invalid_cases = [
            ["bogus", "--env", "dev", "--json"],
            ["preview", "--env", "staging", "--json"],
            ["preview", "--json"],
        ]
        for args in invalid_cases:
            with self.subTest(args=args):
                ps_res = _run_ps1(args)
                sh_res = _run_sh(args)
                self.assertEqual(ps_res.returncode, 2, f"ps1 expected exit 2, got {ps_res.returncode}")
                self.assertEqual(sh_res.returncode, 2, f"sh expected exit 2, got {sh_res.returncode}")

    def test_cleanroom_scan_clean_temp_dir(self) -> None:
        self.assertTrue(SCANNER_SCRIPT.is_file(), "scripts/cleanroom_scan.py must exist")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "app.py").write_text(
                'ENDPOINT = "https://api.example.com/v1/orders"\nTICKER = "SYNTH-ALPHA"\n',
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCANNER_SCRIPT), "--root", str(tmp_path), "--json"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["findings_count"], 0)

    def test_cleanroom_scan_poisoned_temp_dirs(self) -> None:
        self.assertTrue(SCANNER_SCRIPT.is_file(), "scripts/cleanroom_scan.py must exist")
        fake_aws = "AK" + "IA1234567890ABCDEF12"
        fake_ticker = "AA" + "PL"
        fake_win_path = "C:\\Use" + "rs\\alice\\workspace"

        cases = [
            ("fixture.json", f'{{"symbol": "{fake_ticker}"}}\n', "CR-TICKER", None),
            ("creds.env.sample", f"AWS_ACCESS_KEY_ID={fake_aws}\n", "CR-SECRET", fake_aws),
            ("notes.txt", f"path={fake_win_path}\n", "CR-PATH", None),
            (".github/dependabot.yml", "version: 2\n", "CR-POLICY-A2", None),
            (".specify/plan.md", "# spec\n", "CR-POLICY-A2", None),
        ]
        for rel_path, content, expected_rule, redacted_secret in cases:
            with self.subTest(rel_path=rel_path, expected_rule=expected_rule):
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / rel_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                    res = subprocess.run(
                        [sys.executable, "-X", "utf8", str(SCANNER_SCRIPT), "--root", str(tmp), "--json"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(res.returncode, 1, f"Expected exit 1 for {rel_path}, got {res.returncode}")
                    if redacted_secret:
                        self.assertNotIn(redacted_secret, res.stdout, "Secret value must never be echoed")
                        self.assertNotIn(redacted_secret, res.stderr, "Secret value must never be echoed")
                    data = json.loads(res.stdout)
                    rules = {f["rule_id"] for f in data["findings"]}
                    self.assertIn(expected_rule, rules)

    def test_cleanroom_scan_a11y_screen_reader_vs_ticker(self) -> None:
        self.assertTrue(SCANNER_SCRIPT.is_file(), "scripts/cleanroom_scan.py must exist")
        sr_name = "NV" + "DA"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "accessibility.md").write_text(
                f"Tested with {sr_name}/VoiceOver and {sr_name} screen reader for WCAG 2.2 AA.\n",
                encoding="utf-8",
            )
            res_ok = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCANNER_SCRIPT), "--root", str(tmp_path), "--json"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_ok.returncode, 0, f"Accessibility prose falsely flagged: {res_ok.stdout}")

            (tmp_path / "order_fixture.json").write_text(
                f'{{"symbol": "{sr_name}"}}\n',
                encoding="utf-8",
            )
            res_fail = subprocess.run(
                [sys.executable, "-X", "utf8", str(SCANNER_SCRIPT), "--root", str(tmp_path), "--json"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_fail.returncode, 1, "Trading ticker fixture must still fail")
            data = json.loads(res_fail.stdout)
            self.assertIn("CR-TICKER", {f["rule_id"] for f in data["findings"]})

    def test_cleanroom_scan_live_repo_root(self) -> None:
        self.assertTrue(SCANNER_SCRIPT.is_file(), "scripts/cleanroom_scan.py must exist")
        res = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCANNER_SCRIPT), "--root", str(REPO_ROOT), "--json"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"Live repo failed cleanroom scan: {res.stdout}")
        data = json.loads(res.stdout)
        self.assertEqual(data["findings_count"], 0)


if __name__ == "__main__":
    unittest.main()
