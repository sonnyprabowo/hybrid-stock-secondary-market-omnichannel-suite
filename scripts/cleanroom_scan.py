#!/usr/bin/env python3
"""Clean-room repository scanner for tickers, non-RFC-2606 domains, local paths, secrets, and Policy A2 files."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".prd-state",
    "__pycache__",
    ".venv",
    ".pytest_cache",
    "node_modules",
    ".terraform",
    "target",
    "dist",
}

FORBIDDEN_TICKERS = (
    "AA" + "PL",
    "MS" + "FT",
    "GOO" + "GL",
    "NV" + "DA",
    "AM" + "ZN",
    "TS" + "LA",
    "ME" + "TA",
)
TICKER_RE = re.compile(r"\b(?:" + "|".join(FORBIDDEN_TICKERS) + r")\b")
A11Y_SCREEN_READER_RE = re.compile(
    r"\bNV" + r"DA(?:/VoiceOver|\s+screen\s+reader)\b",
    re.IGNORECASE,
)

URL_DOMAIN_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")
ALLOWED_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "127.0.0.1",
    "www.apache.org",
    "apache.org",
    "json-schema.org",
    "www.w3.org",
}

PATH_RE = re.compile(
    r"(?:[A-Za-z]:[/\\](?:Us" + r"ers|GD)\b|/ho" + r"me/[A-Za-z0-9_-]+)"
)

SECRET_PATTERNS = (
    ("CR-SECRET", re.compile(r"AK" + r"IA[0-9A-Z]{16}")),
    ("CR-SECRET", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRI" + r"VATE KEY-----")),
    ("CR-SECRET", re.compile(r'"type"\s*:\s*"service_' + r'account"')),
)

FORBIDDEN_POLICY_A2_RELPATHS = {
    ".github/dependabot.yml",
    "CONTRIBUTING.md",
}


def scan_tree(root: Path) -> list[dict[str, object]]:
    """Scan root directory and return findings with rule_id, path, and line (never secret values)."""
    findings: list[dict[str, object]] = []
    root = root.resolve()

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        if ".specify" in rel_dir.parts:
            findings.append(
                {
                    "rule_id": "CR-POLICY-A2",
                    "path": rel_dir.as_posix(),
                    "line": 1,
                }
            )
            dirnames[:] = []
            continue

        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)

        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            rel_posix = fpath.relative_to(root).as_posix()

            if rel_posix in FORBIDDEN_POLICY_A2_RELPATHS:
                findings.append(
                    {
                        "rule_id": "CR-POLICY-A2",
                        "path": rel_posix,
                        "line": 1,
                    }
                )

            try:
                raw = fpath.read_bytes()
            except OSError:
                continue

            if b"\x00" in raw:
                continue

            text = raw.decode("utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), start=1):
                ticker_matches = [m.group(0) for m in TICKER_RE.finditer(line)]
                if ticker_matches:
                    non_a11y = [
                        t
                        for t in ticker_matches
                        if not (t == ("NV" + "DA") and A11Y_SCREEN_READER_RE.search(line))
                    ]
                    if non_a11y:
                        findings.append({"rule_id": "CR-TICKER", "path": rel_posix, "line": lineno})

                for m in URL_DOMAIN_RE.finditer(line):
                    domain = m.group(1).lower()
                    if domain not in ALLOWED_DOMAINS and not any(
                        domain.endswith("." + d) for d in ("example.com", "example.org", "example.net")
                    ):
                        findings.append({"rule_id": "CR-DOMAIN", "path": rel_posix, "line": lineno})
                        break

                if PATH_RE.search(line):
                    findings.append({"rule_id": "CR-PATH", "path": rel_posix, "line": lineno})

                for rule_id, pattern in SECRET_PATTERNS:
                    if pattern.search(line):
                        findings.append({"rule_id": rule_id, "path": rel_posix, "line": lineno})

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clean-room repository scanner")
    parser.add_argument("--root", type=Path, default=Path("."), help="Directory to scan")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    args = parser.parse_args(argv)

    findings = scan_tree(args.root)
    status = "clean" if not findings else "dirty"

    if args.as_json:
        print(
            json.dumps(
                {
                    "status": status,
                    "findings_count": len(findings),
                    "findings": findings,
                },
                separators=(",", ":"),
            )
        )
    else:
        for item in findings:
            print(f"{item['rule_id']} {item['path']}:{item['line']}")

    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
