#!/usr/bin/env python3
"""Unified cross-OS Python 3.10+ stdlib 3+2+1 verification orchestrator (COMP-014)."""

from __future__ import annotations

import argparse
import hashlib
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
TESTS_DIR = REPO_ROOT / "tests"

TEST_MANIFEST: tuple[tuple[str, str, str], ...] = (
    ("test_proto_schemas.py", "TASK-001", "E1"),
    ("test_hygiene_parity.py", "TASK-002", "E2"),
    ("test_spanner_schema.py", "TASK-003", "E2"),
    ("test_atlas_psc.py", "TASK-004", "E2"),
    ("test_cidr_bgp.py", "TASK-005", "E2"),
    ("test_risk_breaker.py", "TASK-006", "E2"),
    ("test_worm_retention.py", "TASK-007", "E2"),
    ("test_rbac_appcheck.py", "TASK-008", "E2"),
    ("test_signed_updater.py", "TASK-009", "E2"),
    ("test_desktop_grpc_gw.py", "TASK-010", "E2"),
    ("test_mobile_delta_gw.py", "TASK-011", "E2"),
    ("test_web_ws_gw.py", "TASK-012", "E2"),
    ("test_prometheus_alerts.py", "TASK-013", "E2"),
    ("test_clients_a11y.py", "TASK-014", "E2"),
    ("test_workflows_iac.py", "TASK-015", "E2"),
    ("test_local_sim_e2e.py", "TASK-016", "E2"),
    ("test_doc_code_parity.py", "TASK-017", "E2"),
)

RUST_CRATES: tuple[tuple[str, str], ...] = (
    ("app/risk-fix-sequencer", "TASK-006"),
    ("app/desktop-grpc-gw", "TASK-010"),
    ("app/clients/desktop/rust-core", "TASK-014"),
)

RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+")
FAIL_ERR_RE = re.compile(r"(failures|errors|skipped)=(\d+)")


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    timeout: int = 120,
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


def _wsl_has(binary_name: str) -> bool:
    if os.name != "nt":
        return False
    wsl_bin = shutil.which("wsl")
    if not wsl_bin:
        return False
    rc, _, _, _ = _run_cmd([wsl_bin, "which", binary_name], timeout=8)
    return rc == 0


def probe_tools() -> dict[str, bool]:
    """Probe cross-OS E2 runtime tools and Docker daemon honestly."""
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
        "tofu": shutil.which("tofu") is not None or _wsl_has("tofu"),
        "tflint": shutil.which("tflint") is not None or _wsl_has("tflint"),
        "kubectl": shutil.which("kubectl") is not None or _wsl_has("kubectl"),
        "terraform": shutil.which("terraform") is not None,
        "npm": shutil.which("npm") is not None,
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


def _run_filtered_unittest(
    module_name: str,
    exclude_method: str,
    env: dict[str, str],
) -> tuple[int | None, str, str, float]:
    runner_code = (
        "import sys, unittest\n"
        "loader = unittest.TestLoader()\n"
        f"suite = loader.loadTestsFromName({module_name!r})\n"
        "filtered = unittest.TestSuite()\n"
        "def walk(s):\n"
        "    for item in s:\n"
        "        if isinstance(item, unittest.TestSuite):\n"
        "            walk(item)\n"
        f"        elif getattr(item, '_testMethodName', '') != {exclude_method!r}:\n"
        "            filtered.addTest(item)\n"
        "walk(suite)\n"
        "res = unittest.TextTestRunner(verbosity=2).run(filtered)\n"
        "raise SystemExit(0 if res.wasSuccessful() and not res.skipped else 1)\n"
    )
    return _run_cmd([sys.executable, "-B", "-X", "utf8", "-c", runner_code], timeout=120, env=env)


def _make_check(
    *,
    name: str,
    task_id: str,
    e_level: str,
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
        "task_id": task_id,
        "e_level": e_level,
        "status": status,
        "method": "not-run" if status == "NOT-RUN" else "executed",
        "exit_code": exit_code,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "tests_skipped": tests_skipped,
        "tests_total": tests_total,
        "duration_s": duration_s,
        "reason": reason,
    }


def run_suite(*, quick: bool = False, skip_unittest: bool = False, require_all_tools: bool = False) -> dict[str, Any]:
    """Execute the unified 3+2+1 offline verification suite and build deterministic JSON receipt."""
    tools = probe_tools()
    checks: list[dict[str, Any]] = []
    recursion_guarded = skip_unittest or os.environ.get("RUN_321_ACTIVE") == "1"

    child_env = dict(os.environ)
    child_env["RUN_321_ACTIVE"] = "1"
    child_env["PYTHONDONTWRITEBYTECODE"] = "1"

    # 1. Python unittest suites
    if recursion_guarded:
        checks.append(
            _make_check(
                name="unittest_suite",
                task_id="TASK-001..TASK-017",
                e_level="E2",
                status="NOT-RUN",
                exit_code=None,
                reason="Skipped via --skip-unittest / RUN_321_ACTIVE=1 recursion guard",
            )
        )
    else:
        for fname, task_id, e_level in TEST_MANIFEST:
            fpath = TESTS_DIR / fname
            if not fpath.is_file():
                checks.append(
                    _make_check(
                        name=fname,
                        task_id=task_id,
                        e_level=e_level,
                        status="FAIL",
                        exit_code=1,
                        tests_failed=1,
                        tests_total=1,
                        reason=f"Missing test file: {fname}",
                    )
                )
                continue

            if fname == "test_prometheus_alerts.py" and not tools["docker_daemon"]:
                rc, _, err, dur = _run_filtered_unittest(
                    "tests.test_prometheus_alerts",
                    "test_promtool_check_and_test_rules_live",
                    child_env,
                )
                passed, failed, skipped, total = _parse_unittest_counts(err, rc)
                checks.append(
                    _make_check(
                        name=fname,
                        task_id=task_id,
                        e_level=e_level,
                        status="PASS" if rc == 0 and failed == 0 and skipped == 0 else "FAIL",
                        exit_code=rc if rc is not None else 1,
                        tests_passed=passed,
                        tests_failed=failed,
                        tests_skipped=skipped,
                        tests_total=total,
                        duration_s=dur,
                        reason="" if rc == 0 else err.strip()[-400:],
                    )
                )
                checks.append(
                    _make_check(
                        name="test_promtool_check_and_test_rules_live",
                        task_id=task_id,
                        e_level=e_level,
                        status="NOT-RUN",
                        exit_code=None,
                        reason="Docker daemon stopped (docker info failed)",
                    )
                )
                continue

            if fname == "test_workflows_iac.py" and not tools["docker_daemon"] and not tools["actionlint"]:
                rc, _, err, dur = _run_filtered_unittest(
                    "tests.test_workflows_iac",
                    "test_live_actionlint_passes_both_workflows",
                    child_env,
                )
                passed, failed, skipped, total = _parse_unittest_counts(err, rc)
                checks.append(
                    _make_check(
                        name=fname,
                        task_id=task_id,
                        e_level=e_level,
                        status="PASS" if rc == 0 and failed == 0 and skipped == 0 else "FAIL",
                        exit_code=rc if rc is not None else 1,
                        tests_passed=passed,
                        tests_failed=failed,
                        tests_skipped=skipped,
                        tests_total=total,
                        duration_s=dur,
                        reason="" if rc == 0 else err.strip()[-400:],
                    )
                )
                checks.append(
                    _make_check(
                        name="test_live_actionlint_passes_both_workflows",
                        task_id=task_id,
                        e_level=e_level,
                        status="NOT-RUN",
                        exit_code=None,
                        reason="Docker daemon stopped and actionlint binary unavailable",
                    )
                )
                continue

            rc, _, err, dur = _run_cmd(
                [sys.executable, "-B", "-X", "utf8", "-m", "unittest", "-v", f"tests.{fpath.stem}"],
                timeout=180,
                env=child_env,
            )
            passed, failed, skipped, total = _parse_unittest_counts(err, rc)
            checks.append(
                _make_check(
                    name=fname,
                    task_id=task_id,
                    e_level=e_level,
                    status="PASS" if rc == 0 and failed == 0 and skipped == 0 else "FAIL",
                    exit_code=rc if rc is not None else 1,
                    tests_passed=passed,
                    tests_failed=failed,
                    tests_skipped=skipped,
                    tests_total=total,
                    duration_s=dur,
                    reason="" if rc == 0 else err.strip()[-400:],
                )
            )

    # 2. Rust cargo tests (when cargo is available, else honest NOT-RUN)
    if tools["cargo"]:
        cargo_bin = shutil.which("cargo")
        for rel_crate, task_id in RUST_CRATES:
            crate_dir = REPO_ROOT / rel_crate
            if cargo_bin:
                cmd = [cargo_bin, "test", "--locked"]
                cwd = crate_dir
            elif os.name == "nt":
                drive = crate_dir.drive.rstrip(":").lower()
                wsl_path = f"/mnt/{drive}{crate_dir.as_posix().split(':', 1)[1]}"
                cmd = ["wsl", "bash", "-lc", f"cd '{wsl_path}' && cargo test --locked"]
                cwd = REPO_ROOT
            else:
                raise RuntimeError("cargo reported available but binary not found on PATH")
            rc, out, err, dur = _run_cmd(cmd, cwd=cwd, timeout=120)
            checks.append(
                _make_check(
                    name=f"cargo_test:{rel_crate}",
                    task_id=task_id,
                    e_level="E2",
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
        for rel_crate, task_id in RUST_CRATES:
            checks.append(
                _make_check(
                    name=f"cargo_test:{rel_crate}",
                    task_id=task_id,
                    e_level="E2",
                    status="NOT-RUN",
                    exit_code=None,
                    reason=f"cargo/rustc not installed locally ({task_id}: {rel_crate})",
                )
            )

    # 3. Clean-room IP & Policy A2 hygiene scan
    rc_scan, out_scan, err_scan, dur_scan = _run_cmd(
        [sys.executable, "-B", "-X", "utf8", str(REPO_ROOT / "scripts" / "cleanroom_scan.py"), "--root", ".", "--json"],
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
            name="cleanroom_scan",
            task_id="TASK-017",
            e_level="E2",
            status="PASS" if scan_ok else "FAIL",
            exit_code=rc_scan if rc_scan is not None else 1,
            tests_passed=1 if scan_ok else 0,
            tests_failed=0 if scan_ok else 1,
            tests_total=1,
            duration_s=dur_scan,
            reason="" if scan_ok else (out_scan or err_scan).strip()[-300:],
        )
    )

    # 4. Local-sim runner (--mode quick or full)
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
            task_id="TASK-016",
            e_level="E2",
            status="PASS" if sim_ok else "FAIL",
            exit_code=rc_sim if rc_sim is not None else 1,
            tests_passed=1 if sim_ok else 0,
            tests_failed=0 if sim_ok else 1,
            tests_total=1,
            duration_s=dur_sim,
            reason="" if sim_ok else (err_sim or out_sim).strip()[-300:],
        )
    )

    # 5. Docker Compose static config check
    if tools["docker_cli"]:
        rc_dc, out_dc, err_dc, dur_dc = _run_cmd(
            ["docker", "compose", "-f", "local-sim/docker-compose.yml", "config", "--quiet"],
            timeout=30,
        )
        checks.append(
            _make_check(
                name="docker_compose_config",
                task_id="TASK-016",
                e_level="E2",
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
                task_id="TASK-016",
                e_level="E2",
                status="NOT-RUN",
                exit_code=None,
                reason="docker CLI not installed locally",
            )
        )

    # 6. E3 Live-Cloud Failover Drill (TASK-018) ALWAYS NOT-RUN offline (K5=89 cap)
    checks.append(
        _make_check(
            name="TASK-018",
            task_id="TASK-018",
            e_level="E3",
            status="NOT-RUN",
            exit_code=None,
            reason="Optional E3 live-cloud failover drill (<= $50/mo cap) is NOT-RUN offline (K5=89 cap)",
        )
    )

    required_e2_tools = ["docker_daemon", "cargo", "go", "tofu", "tflint", "kubectl", "npm", "bash"]
    if os.name == "nt":
        required_e2_tools.append("powershell")
    missing_e2_tools = [t for t in required_e2_tools if not tools.get(t, False)]
    if not (tools.get("actionlint", False) or tools.get("docker_daemon", False)):
        missing_e2_tools.append("actionlint_or_docker_daemon")

    not_run = [
        {
            "id": c["name"],
            "task_id": c["task_id"],
            "e_level": c["e_level"],
            "method": "not-run",
            "exit_code": None,
            "tests_skipped": 0,
            "reason": c["reason"],
        }
        for c in checks
        if c["status"] == "NOT-RUN"
    ]

    passed_checks = sum(1 for c in checks if c["status"] == "PASS")
    failed_checks = sum(1 for c in checks if c["status"] == "FAIL")
    not_run_checks = sum(1 for c in checks if c["status"] == "NOT-RUN")
    tests_passed = sum(int(c["tests_passed"]) for c in checks)
    tests_failed = sum(int(c["tests_failed"]) for c in checks)
    tests_skipped = sum(int(c["tests_skipped"]) for c in checks)
    tests_total = sum(int(c["tests_total"]) for c in checks)

    overall_ok = (
        failed_checks == 0
        and tests_failed == 0
        and tests_skipped == 0
        and (not require_all_tools or len(missing_e2_tools) == 0)
    )

    summary = {
        "overall_status": "PASS" if overall_ok else "FAIL",
        "total_checks": len(checks),
        "passed_checks": passed_checks,
        "failed_checks": failed_checks,
        "not_run_checks": not_run_checks,
        "tests_passed": tests_passed,
        "tests_failed": tests_failed,
        "tests_skipped": tests_skipped,
        "tests_total": tests_total,
        "require_all_tools": require_all_tools,
        "missing_e2_tools": missing_e2_tools,
    }

    payload: dict[str, Any] = {
        "scenario": "3+2+1_offline_gate_quick" if quick else "3+2+1_offline_gate_full",
        "verification_tier": "Offline-Verified ($0 CI) + Optional Live-Cloud Drill: Not Executed (Offline Cap: K5 = 89 / 100)",
        "score_cap": 89,
        "completed_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tools": tools,
        "not_run": not_run,
        "checks": checks,
        "summary": summary,
    }
    digest_basis = json.dumps(
        {
            "scenario": payload["scenario"],
            "verification_tier": payload["verification_tier"],
            "score_cap": payload["score_cap"],
            "tools": payload["tools"],
            "not_run": payload["not_run"],
            "checks": payload["checks"],
            "summary": payload["summary"],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    payload["receipt_sha256"] = hashlib.sha256(digest_basis).hexdigest()
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unified cross-OS 3+2+1 offline verification suite")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON report")
    parser.add_argument("--quick", action="store_true", help="Run local-sim in quick mode")
    parser.add_argument("--skip-unittest", action="store_true", help="Skip recursive unittest execution")
    parser.add_argument(
        "--require-all-tools",
        action="store_true",
        help="Exit 1 if any E2 runtime (docker daemon, cargo, go, tofu, tflint, kubectl, npm, bash) is unavailable",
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
        not_run_line = "; ".join(f"{item['id']} ({item['reason']})" for item in report["not_run"]) or "none"
        print(f"Not-run: {not_run_line}")
        s = report["summary"]
        print(
            f"status={s['overall_status']} tier={report['verification_tier']} "
            f"checks={s['passed_checks']}/{s['total_checks']} "
            f"tests={s['tests_passed']}/{s['tests_total']} skipped={s['tests_skipped']} "
            f"not_run={s['not_run_checks']} receipt={report['receipt_sha256'][:16]}"
        )
        for chk in report["checks"]:
            print(
                f"  [{chk['status']}] {chk['name']} ({chk['task_id']} {chk['e_level']}) "
                f"rc={chk['exit_code']} tests={chk['tests_passed']}/{chk['tests_total']}"
            )

    return 0 if report["summary"]["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
