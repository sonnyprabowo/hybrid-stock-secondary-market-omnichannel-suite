#!/usr/bin/env python3
"""Cross-OS Python 3.10+ stdlib repository verification runner."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

GO_MODULES: tuple[str, ...] = (
    "app/mobile-delta-gw",
    "app/web-ws-gw",
)

NODE_PACKAGES: tuple[str, ...] = (
    "app/clients/web",
    "app/clients/desktop",
)

RUST_CRATES: tuple[str, ...] = (
    "app/risk-fix-sequencer",
    "app/desktop-grpc-gw",
    "app/clients/desktop/rust-core",
)

RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+")
FAIL_ERR_RE = re.compile(r"(failures|errors|skipped)=(\d+)")


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    timeout: int = 180,
    env: dict[str, str] | None = None,
) -> tuple[int | None, str, str, float]:
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr, round(time.monotonic() - t0, 3)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return None, "", str(exc), round(time.monotonic() - t0, 3)


def _to_wsl_path(win_path: Path) -> str:
    resolved = win_path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    rest = resolved.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{rest}"


def _wsl_has(binary_name: str) -> bool:
    if os.name != "nt":
        return False
    wsl_bin = shutil.which("wsl")
    if not wsl_bin:
        return False
    rc, _, _, _ = _run_cmd([wsl_bin, "which", binary_name], timeout=8)
    return rc == 0


def probe_tools() -> dict[str, bool]:
    """Probe available local toolchains and Docker daemon."""
    docker_cli = shutil.which("docker") is not None
    docker_daemon = False
    if docker_cli:
        rc, _, _, _ = _run_cmd(["docker", "info"], timeout=8)
        docker_daemon = rc == 0

    return {
        "python": True,
        "docker_cli": docker_cli,
        "docker_daemon": docker_daemon,
        "cargo": shutil.which("cargo") is not None or _wsl_has("cargo"),
        "go": shutil.which("go") is not None or _wsl_has("go"),
        "node": shutil.which("node") is not None,
        "npm": shutil.which("npm") is not None,
        "tofu": shutil.which("tofu") is not None or _wsl_has("tofu"),
        "tflint": shutil.which("tflint") is not None or _wsl_has("tflint"),
        "kubectl": shutil.which("kubectl") is not None or _wsl_has("kubectl"),
        "bash": shutil.which("bash") is not None or _wsl_has("bash"),
        "powershell": (
            shutil.which("pwsh") is not None
            or (os.name == "nt" and shutil.which("powershell.exe") is not None)
        ),
        "actionlint": shutil.which("actionlint") is not None or _wsl_has("actionlint"),
    }


def _parse_unittest_counts(stderr_text: str, rc: int | None) -> tuple[int, int, int, int]:
    ran_m = RAN_RE.search(stderr_text)
    total = int(ran_m.group(1)) if ran_m else 0
    counts = {"failures": 0, "errors": 0, "skipped": 0}
    for kind, num_str in FAIL_ERR_RE.findall(stderr_text):
        counts[kind] = int(num_str)
    failed = counts["failures"] + counts["errors"]
    skipped = counts["skipped"]
    if rc == 0 and total > 0 and failed == 0:
        passed = total - skipped
    else:
        passed = max(0, total - failed - skipped)
    return passed, failed, skipped, total


def _make_check(
    *,
    name: str,
    category: str,
    status: str,
    exit_code: int | None,
    tests_passed: int = 0,
    tests_failed: int = 0,
    tests_skipped: int = 0,
    tests_total: int = 0,
    duration_s: float = 0.0,
    reason: str = "",
) -> dict[str, Any]:
    return {
        "name": name,
        "category": category,
        "status": status,
        "exit_code": exit_code,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "tests_skipped": tests_skipped,
        "tests_total": tests_total,
        "duration_s": duration_s,
        "reason": reason,
    }


def run_suite(*, quick: bool = False, skip_unittest: bool = False, require_all_tools: bool = False) -> dict[str, Any]:
    """Execute repository checks and return a structured report."""
    tools = probe_tools()
    checks: list[dict[str, Any]] = []
    recursion_guarded = skip_unittest or os.environ.get("VERIFY_REPO_ACTIVE") == "1"

    child_env = dict(os.environ)
    child_env["VERIFY_REPO_ACTIVE"] = "1"
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"

    # 1. Python unittest discovery suite
    if recursion_guarded:
        checks.append(
            _make_check(
                name="python_unittest",
                category="unit",
                status="SKIPPED",
                exit_code=None,
                reason="Skipped via --skip-unittest or recursion guard",
            )
        )
    else:
        rc, _, err, dur = _run_cmd(
            [sys.executable, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-v"],
            timeout=240,
            env=child_env,
        )
        passed, failed, skipped, total = _parse_unittest_counts(err, rc)
        checks.append(
            _make_check(
                name="python_unittest",
                category="unit",
                status="PASS" if rc == 0 and failed == 0 else "FAIL",
                exit_code=rc if rc is not None else 1,
                tests_passed=passed,
                tests_failed=failed,
                tests_skipped=skipped,
                tests_total=total,
                duration_s=dur,
                reason="" if rc == 0 else err.strip()[-400:],
            )
        )

    # 2. Repository hygiene scan
    rc_scan, out_scan, err_scan, dur_scan = _run_cmd(
        [sys.executable, "-B", "-X", "utf8", str(REPO_ROOT / "scripts" / "check_repo_hygiene.py"), "--root", ".", "--json"],
        timeout=30,
        env=child_env,
    )
    scan_ok = rc_scan == 0
    if scan_ok:
        try:
            scan_data = json.loads(out_scan)
            scan_ok = scan_data.get("findings_count") == 0
        except json.JSONDecodeError:
            scan_ok = False
    checks.append(
        _make_check(
            name="repo_hygiene",
            category="hygiene",
            status="PASS" if scan_ok else "FAIL",
            exit_code=rc_scan if rc_scan is not None else 1,
            tests_passed=1 if scan_ok else 0,
            tests_failed=0 if scan_ok else 1,
            tests_total=1,
            duration_s=dur_scan,
            reason="" if scan_ok else (out_scan or err_scan).strip()[-300:],
        )
    )

    # 3. Local protocol simulator
    sim_mode = "quick" if quick else "full"
    rc_sim, out_sim, err_sim, dur_sim = _run_cmd(
        [sys.executable, "-B", "-X", "utf8", str(REPO_ROOT / "scripts" / "run_local_sim.py"), "--mode", sim_mode, "--json"],
        timeout=90,
        env=child_env,
    )
    sim_ok = rc_sim == 0
    if sim_ok:
        try:
            sim_data = json.loads(out_sim)
            sim_ok = sim_data.get("status") == "PASS"
        except json.JSONDecodeError:
            sim_ok = False
    checks.append(
        _make_check(
            name=f"local_sim_{sim_mode}",
            category="simulation",
            status="PASS" if sim_ok else "FAIL",
            exit_code=rc_sim if rc_sim is not None else 1,
            tests_passed=1 if sim_ok else 0,
            tests_failed=0 if sim_ok else 1,
            tests_total=1,
            duration_s=dur_sim,
            reason="" if sim_ok else (err_sim or out_sim).strip()[-300:],
        )
    )

    # 4. Go service unit tests
    if tools["go"]:
        go_bin = shutil.which("go")
        for rel_mod in GO_MODULES:
            mod_dir = REPO_ROOT / rel_mod
            if go_bin:
                cmd = [go_bin, "test", "./..."]
                cwd = mod_dir
            else:
                wsl_path = _to_wsl_path(mod_dir)
                cmd = ["wsl", "bash", "-lc", f"cd '{wsl_path}' && go test ./..."]
                cwd = REPO_ROOT
            rc, out, err, dur = _run_cmd(cmd, cwd=cwd, timeout=120)
            checks.append(
                _make_check(
                    name=f"go_test:{rel_mod}",
                    category="go",
                    status="PASS" if rc == 0 else "FAIL",
                    exit_code=rc if rc is not None else 1,
                    tests_passed=1 if rc == 0 else 0,
                    tests_failed=0 if rc == 0 else 1,
                    tests_total=1,
                    duration_s=dur,
                    reason="" if rc == 0 else (err or out).strip()[-300:],
                )
            )
    else:
        for rel_mod in GO_MODULES:
            checks.append(
                _make_check(
                    name=f"go_test:{rel_mod}",
                    category="go",
                    status="SKIPPED",
                    exit_code=None,
                    reason="go toolchain not installed locally",
                )
            )

    # 5. Node client tests
    if tools["node"]:
        node_bin = shutil.which("node")
        for rel_pkg in NODE_PACKAGES:
            pkg_dir = REPO_ROOT / rel_pkg
            test_files = sorted((pkg_dir / "test").glob("*.test.mjs"))
            cmd = [node_bin, "--test", *[str(tf) for tf in test_files]]
            rc, out, err, dur = _run_cmd(cmd, cwd=pkg_dir, timeout=60)
            checks.append(
                _make_check(
                    name=f"node_test:{rel_pkg}",
                    category="node",
                    status="PASS" if rc == 0 else "FAIL",
                    exit_code=rc if rc is not None else 1,
                    tests_passed=1 if rc == 0 else 0,
                    tests_failed=0 if rc == 0 else 1,
                    tests_total=1,
                    duration_s=dur,
                    reason="" if rc == 0 else (err or out).strip()[-300:],
                )
            )
    else:
        for rel_pkg in NODE_PACKAGES:
            checks.append(
                _make_check(
                    name=f"node_test:{rel_pkg}",
                    category="node",
                    status="SKIPPED",
                    exit_code=None,
                    reason="node runtime not installed locally",
                )
            )

    # 6. Rust cargo tests
    if tools["cargo"]:
        cargo_bin = shutil.which("cargo")
        for rel_crate in RUST_CRATES:
            crate_dir = REPO_ROOT / rel_crate
            if cargo_bin:
                cmd = [cargo_bin, "test", "--locked"]
                cwd = crate_dir
            else:
                wsl_path = _to_wsl_path(crate_dir)
                cmd = ["wsl", "bash", "-lc", f"cd '{wsl_path}' && cargo test --locked"]
                cwd = REPO_ROOT
            rc, out, err, dur = _run_cmd(cmd, cwd=cwd, timeout=120)
            checks.append(
                _make_check(
                    name=f"cargo_test:{rel_crate}",
                    category="rust",
                    status="PASS" if rc == 0 else "FAIL",
                    exit_code=rc if rc is not None else 1,
                    tests_passed=1 if rc == 0 else 0,
                    tests_failed=0 if rc == 0 else 1,
                    tests_total=1,
                    duration_s=dur,
                    reason="" if rc == 0 else (err or out).strip()[-300:],
                )
            )
    else:
        for rel_crate in RUST_CRATES:
            checks.append(
                _make_check(
                    name=f"cargo_test:{rel_crate}",
                    category="rust",
                    status="SKIPPED",
                    exit_code=None,
                    reason="cargo not installed locally",
                )
            )

    # 7. Docker Compose static config check
    if tools["docker_cli"]:
        rc_dc, out_dc, err_dc, dur_dc = _run_cmd(
            ["docker", "compose", "-f", "local-sim/docker-compose.yml", "config", "--quiet"],
            timeout=30,
        )
        checks.append(
            _make_check(
                name="docker_compose_config",
                category="iac",
                status="PASS" if rc_dc == 0 else "FAIL",
                exit_code=rc_dc if rc_dc is not None else 1,
                tests_passed=1 if rc_dc == 0 else 0,
                tests_failed=0 if rc_dc == 0 else 1,
                tests_total=1,
                duration_s=dur_dc,
                reason="" if rc_dc == 0 else (err_dc or out_dc).strip()[-300:],
            )
        )
    else:
        checks.append(
            _make_check(
                name="docker_compose_config",
                category="iac",
                status="SKIPPED",
                exit_code=None,
                reason="docker CLI not installed locally",
            )
        )

    required_tools = ["docker_daemon", "cargo", "go", "node", "tofu", "tflint", "kubectl", "bash"]
    if os.name == "nt":
        required_tools.append("powershell")
    missing_tools = [t for t in required_tools if not tools.get(t, False)]

    passed_checks = sum(1 for c in checks if c["status"] == "PASS")
    failed_checks = sum(1 for c in checks if c["status"] == "FAIL")
    skipped_checks = sum(1 for c in checks if c["status"] == "SKIPPED")
    tests_passed = sum(int(c["tests_passed"]) for c in checks)
    tests_failed = sum(int(c["tests_failed"]) for c in checks)
    tests_skipped = sum(int(c["tests_skipped"]) for c in checks)
    tests_total = sum(int(c["tests_total"]) for c in checks)

    overall_ok = (
        failed_checks == 0
        and tests_failed == 0
        and (not require_all_tools or len(missing_tools) == 0)
    )
    overall_status = "PASS" if overall_ok else "FAIL"

    summary = {
        "overall_status": overall_status,
        "total_checks": len(checks),
        "passed_checks": passed_checks,
        "failed_checks": failed_checks,
        "skipped_checks": skipped_checks,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "tests_skipped": tests_skipped,
        "tests_total": tests_total,
        "require_all_tools": require_all_tools,
        "missing_tools": missing_tools,
    }

    return {
        "status": overall_status,
        "mode": sim_mode,
        "completed_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tools": tools,
        "checks": checks,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cross-OS repository verification runner")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON report")
    parser.add_argument("--quick", action="store_true", help="Run local simulator in quick mode")
    parser.add_argument("--skip-unittest", action="store_true", help="Skip recursive unittest execution")
    parser.add_argument(
        "--require-all-tools",
        action="store_true",
        help="Exit 1 if any optional local toolchain (docker daemon, cargo, go, node, tofu, tflint, kubectl) is missing",
    )
    args = parser.parse_args(argv)

    report = run_suite(
        quick=args.quick,
        skip_unittest=args.skip_unittest,
        require_all_tools=args.require_all_tools,
    )

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        s = report["summary"]
        print(
            f"status={s['overall_status']} mode={report['mode']} "
            f"checks={s['passed_checks']}/{s['total_checks']} "
            f"skipped_checks={s['skipped_checks']} "
            f"tests={s['tests_passed']}/{s['tests_total']} skipped={s['tests_skipped']}"
        )
        for chk in report["checks"]:
            suffix = f" ({chk['reason']})" if chk["reason"] else ""
            print(
                f"  [{chk['status']}] {chk['name']} ({chk['category']}) "
                f"rc={chk['exit_code']} tests={chk['tests_passed']}/{chk['tests_total']}{suffix}"
            )

    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
