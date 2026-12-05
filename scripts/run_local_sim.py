#!/usr/bin/env python3
"""Clean-room operator CLI entrypoint for the hybrid-stock omnichannel local-sim suite."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run hybrid-stock omnichannel local-sim suite")
    parser.add_argument("--mode", choices=("quick", "full"), default="full", help="Simulation mode")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    # Direct module bindings for the Desktop gRPC and On-Premises Risk/FIX simulators
    importlib.import_module("app.desktop-grpc-gw.desktop_grpc_sim")
    importlib.import_module("app.risk-fix-sequencer.risk_sequencer_sim")
    sim_harness = importlib.import_module("local-sim.sim_harness")

    report = sim_harness.run_full_simulation(mode=args.mode)
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"local-sim status={report['status']} "
            f"orders/s={report['slos']['sustained_orders_per_sec']} "
            f"p99={report['slos']['order_ack_p99_ms']}ms "
            f"delta={report['slos']['desktop_p99_burst_delta_pct']}%"
        )
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
