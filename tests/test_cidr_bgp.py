"""Tests for AWS Global Accelerator, TGW VPN, GCP NCC, CIDR disjointness, and BGP/BFD."""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GLOBAL_ACCEL_TF = REPO_ROOT / "infra" / "aws" / "global_accelerator.tf"
TGW_VPN_TF = REPO_ROOT / "infra" / "aws" / "tgw_vpn.tf"
AWS_VARS_TF = REPO_ROOT / "infra" / "aws" / "variables.tf"
AWS_OUTS_TF = REPO_ROOT / "infra" / "aws" / "outputs.tf"
NCC_NETWORK_TF = REPO_ROOT / "infra" / "gcp" / "ncc_network.tf"
GCP_VARS_TF = REPO_ROOT / "infra" / "gcp" / "variables.tf"
GCP_OUTS_TF = REPO_ROOT / "infra" / "gcp" / "outputs.tf"

OWNED_TF_FILES = (GLOBAL_ACCEL_TF, TGW_VPN_TF, NCC_NETWORK_TF)
ALL_NETWORK_TF_FILES = (*OWNED_TF_FILES, AWS_VARS_TF, AWS_OUTS_TF, GCP_VARS_TF, GCP_OUTS_TF)


def find_overlapping_cidrs(cidrs: list[str]) -> list[tuple[str, str]]:
    """Return all pairs of CIDRs that overlap."""
    networks = [(c, ipaddress.ip_network(c, strict=True)) for c in cidrs]
    overlaps: list[tuple[str, str]] = []
    for i in range(len(networks)):
        for j in range(i + 1, len(networks)):
            if networks[i][1].overlaps(networks[j][1]):
                overlaps.append((networks[i][0], networks[j][0]))
    return overlaps


def find_uncontained_subnets(parent_cidr: str, child_cidrs: list[str]) -> list[str]:
    """Return any child CIDRs not strictly contained within parent_cidr."""
    parent = ipaddress.ip_network(parent_cidr, strict=True)
    bad: list[str] = []
    for child in child_cidrs:
        net = ipaddress.ip_network(child, strict=True)
        if not net.subnet_of(parent):
            bad.append(child)
    return bad


def find_colliding_asns(asn_map: dict[str, int]) -> list[tuple[str, str, int]]:
    """Return pairs of planes sharing the same BGP ASN."""
    items = list(asn_map.items())
    collisions: list[tuple[str, str, int]] = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i][1] == items[j][1]:
                collisions.append((items[i][0], items[j][0], items[i][1]))
    return collisions


def extract_variable_names(tf_text: str) -> list[str]:
    """Extract Terraform variable block names."""
    return re.findall(r'variable\s+"([A-Za-z0-9_]+)"', tf_text)


class TestCidrBgpAndAnycast(unittest.TestCase):
    def test_required_files_exist_utf8_lf(self) -> None:
        for path in ALL_NETWORK_TF_FILES:
            self.assertTrue(path.is_file(), f"Missing {path}")
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path}")
            self.assertNotIn(b"\r\n", raw, f"CRLF line endings found in {path}")

    def test_terraform_tofu_fmt_and_tflint(self) -> None:
        for path in OWNED_TF_FILES:
            self.assertTrue(path.is_file(), f"Missing {path}")

        ran_fmt = False
        tf_bin = shutil.which("terraform")
        if tf_bin:
            fmt_proc = subprocess.run(
                [tf_bin, "fmt", "-check", *(str(p) for p in OWNED_TF_FILES)],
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
            for path in OWNED_TF_FILES:
                tofu_proc = subprocess.run(
                    [tofu_bin, "fmt", "-check", str(path)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tofu_proc.returncode,
                    0,
                    f"tofu fmt -check failed for {path.name}:\n{tofu_proc.stdout}\n{tofu_proc.stderr}",
                )
            ran_fmt = True
        elif wsl_bin:
            for path in OWNED_TF_FILES:
                tofu_proc = subprocess.run(
                    [wsl_bin, "--cd", str(path.parent), "tofu", "fmt", "-check", path.name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tofu_proc.returncode,
                    0,
                    f"wsl tofu fmt -check failed for {path.name}:\n{tofu_proc.stdout}\n{tofu_proc.stderr}",
                )
            ran_fmt = True

        self.assertTrue(ran_fmt, "terraform or tofu CLI must be installed natively or via WSL")

        tflint_bin = shutil.which("tflint")
        if tflint_bin:
            for path in OWNED_TF_FILES:
                tflint_proc = subprocess.run(
                    [
                        tflint_bin,
                        f"--chdir={path.parent}",
                        f"--filter={path.name}",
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
                    f"tflint failed for {path.name}:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
                )
        elif wsl_bin:
            for path in OWNED_TF_FILES:
                tflint_proc = subprocess.run(
                    [
                        wsl_bin,
                        "--cd",
                        str(path.parent),
                        "tflint",
                        f"--filter={path.name}",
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
                    f"wsl tflint failed for {path.name}:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
                )
        else:
            self.fail("tflint must be installed natively or via WSL")

    def test_shared_root_coexistence_contracts(self) -> None:
        ga_text = GLOBAL_ACCEL_TF.read_text(encoding="utf-8")
        tgw_text = TGW_VPN_TF.read_text(encoding="utf-8")
        ncc_text = NCC_NETWORK_TF.read_text(encoding="utf-8")
        aws_vars_text = AWS_VARS_TF.read_text(encoding="utf-8")
        gcp_vars_text = GCP_VARS_TF.read_text(encoding="utf-8")

        # No terraform {} block in any of the 3 files (owned by versions.tf)
        for path, text in (
            (GLOBAL_ACCEL_TF, ga_text),
            (TGW_VPN_TF, tgw_text),
            (NCC_NETWORK_TF, ncc_text),
        ):
            self.assertNotRegex(text, r"(?m)^\s*terraform\s*\{", f"{path.name} must not declare terraform {{}}")
            self.assertIn('app       = "hybrid-stock-omnichannel-suite"', re.sub(r"\s*=\s*", "       = ", text))
            self.assertIn('component = "edge-network"', re.sub(r"\s*=\s*", " = ", text))

        # AWS provider ownership: ONLY global_accelerator.tf declares provider "aws"
        self.assertRegex(ga_text, r'provider\s+"aws"\s*\{')
        self.assertRegex(ga_text, r'alias\s*=\s*"failover"')
        self.assertNotRegex(tgw_text, r'provider\s+"aws"\s*\{')

        self.assertEqual(extract_variable_names(ga_text), [])
        self.assertEqual(extract_variable_names(tgw_text), [])
        self.assertEqual(extract_variable_names(ncc_text), [])

        aws_vars = extract_variable_names(aws_vars_text)
        self.assertIn("aws_primary_region", aws_vars)
        self.assertIn("aws_failover_region", aws_vars)
        ga_vars = [v for v in aws_vars if v.startswith("aws_ga_")]
        self.assertGreater(len(ga_vars), 0)

        tgw_vars = [v for v in aws_vars if v.startswith("aws_tgw_")]
        self.assertGreater(len(tgw_vars), 0)

        # GCP provider non-collision: ncc_network.tf must NOT declare provider "google"
        self.assertNotRegex(ncc_text, r'provider\s+"google"\s*\{')
        gcp_vars = extract_variable_names(gcp_vars_text)
        ncc_vars = [v for v in gcp_vars if v.startswith("ncc_")]
        for req_var in ("ncc_project_id", "ncc_region", "ncc_environment"):
            self.assertIn(req_var, ncc_vars)
        self.assertGreater(len(ncc_vars), 0)

        self.assertIn('resource "google_project_service" "ncc_compute_api"', ncc_text)
        self.assertIn('resource "google_project_service" "ncc_api"', ncc_text)
        self.assertIn("compute.googleapis.com", ncc_text)
        self.assertIn("networkconnectivity.googleapis.com", ncc_text)
        self.assertGreaterEqual(len(re.findall(r"disable_on_destroy\s*=\s*false", ncc_text)), 2)

    def test_cidr_disjointness_and_subnet_containment(self) -> None:
        ga_text = GLOBAL_ACCEL_TF.read_text(encoding="utf-8")
        tgw_text = TGW_VPN_TF.read_text(encoding="utf-8")
        ncc_text = NCC_NETWORK_TF.read_text(encoding="utf-8")
        aws_vars_text = AWS_VARS_TF.read_text(encoding="utf-8")
        gcp_vars_text = GCP_VARS_TF.read_text(encoding="utf-8")
        combined = "\n".join((ga_text, tgw_text, ncc_text, aws_vars_text, gcp_vars_text))

        required_cidrs = (
            "10.106.0.0/16",
            "10.16.0.0/16",
            "10.16.0.0/20",
            "10.16.64.0/18",
            "10.16.128.0/20",
            "10.16.200.0/24",
            "10.26.0.0/16",
            "10.26.1.0/24",
            "10.26.16.0/20",
            "10.27.0.0/16",
            "10.27.1.0/24",
            "10.27.16.0/20",
            "169.254.21.0/30",
            "169.254.22.0/30",
            "169.254.23.0/30",
            "169.254.24.0/30",
        )
        for cidr in required_cidrs:
            self.assertIn(cidr, combined, f"Missing required CIDR {cidr} in IaC")

        plane_cidrs = [
            "10.106.0.0/16",
            "10.16.0.0/16",
            "10.26.0.0/16",
            "10.27.0.0/16",
            "169.254.21.0/30",
            "169.254.22.0/30",
            "169.254.23.0/30",
            "169.254.24.0/30",
        ]
        self.assertEqual(find_overlapping_cidrs(plane_cidrs), [])

        gcp_subnets = ["10.16.0.0/20", "10.16.64.0/18", "10.16.128.0/20", "10.16.200.0/24"]
        self.assertEqual(find_uncontained_subnets("10.16.0.0/16", gcp_subnets), [])
        self.assertEqual(find_overlapping_cidrs(gcp_subnets), [])

        aws_primary_subnets = ["10.26.1.0/24", "10.26.16.0/20"]
        self.assertEqual(find_uncontained_subnets("10.26.0.0/16", aws_primary_subnets), [])
        self.assertEqual(find_overlapping_cidrs(aws_primary_subnets), [])

        aws_failover_subnets = ["10.27.1.0/24", "10.27.16.0/20"]
        self.assertEqual(find_uncontained_subnets("10.27.0.0/16", aws_failover_subnets), [])
        self.assertEqual(find_overlapping_cidrs(aws_failover_subnets), [])

    def test_bgp_asns_and_bfd_timers(self) -> None:
        tgw_text = TGW_VPN_TF.read_text(encoding="utf-8")
        ncc_text = NCC_NETWORK_TF.read_text(encoding="utf-8")
        aws_vars_text = AWS_VARS_TF.read_text(encoding="utf-8")
        gcp_vars_text = GCP_VARS_TF.read_text(encoding="utf-8")

        self.assertIn("65020", tgw_text)
        self.assertIn("65020", aws_vars_text)
        self.assertIn("65010", ncc_text)
        self.assertIn("65010", gcp_vars_text)
        self.assertIn("65000", ncc_text)
        self.assertIn("65000", gcp_vars_text)

        asn_map = {"onprem": 65000, "gcp_ncc": 65010, "aws_tgw": 65020}
        self.assertEqual(find_colliding_asns(asn_map), [])

        self.assertRegex(ncc_text, r'session_initialization_mode\s*=\s*"ACTIVE"')
        self.assertRegex(ncc_text, r"min_transmit_interval\s*=\s*300\b")
        self.assertRegex(ncc_text, r"min_receive_interval\s*=\s*300\b")
        self.assertRegex(ncc_text, r"multiplier\s*=\s*3\b")

    def test_global_accelerator_rto_route53_waf_shield_and_envoy(self) -> None:
        ga_text = GLOBAL_ACCEL_TF.read_text(encoding="utf-8")

        self.assertIn("aws_globalaccelerator_accelerator", ga_text)
        self.assertIn("aws_globalaccelerator_listener", ga_text)
        self.assertIn("aws_globalaccelerator_endpoint_group", ga_text)

        intervals = [int(m) for m in re.findall(r"health_check_interval_seconds\s*=\s*(\d+)", ga_text)]
        thresholds = [int(m) for m in re.findall(r"threshold_count\s*=\s*(\d+)", ga_text)]
        self.assertGreaterEqual(len(intervals), 2)
        self.assertGreaterEqual(len(thresholds), 2)
        for interval, threshold in zip(intervals, thresholds):
            self.assertEqual(interval, 10)
            self.assertEqual(threshold, 2)
            self.assertLess(interval * threshold, 30, "Anycast RTO must be < 30s")

        self.assertIn("aws_route53_zone", ga_text)
        self.assertIn("aws_route53_record", ga_text)
        self.assertIn("trade.example.com", ga_text)
        self.assertIn("grpc.example.com", ga_text)
        self.assertIn("aws_wafv2_web_acl", ga_text)
        self.assertIn("aws_shield_protection", ga_text)
        self.assertIn("aws_lb", ga_text)
        self.assertIn("aws_ecs_task_definition", ga_text)
        self.assertIn("aws_ecs_service", ga_text)
        self.assertRegex(AWS_VARS_TF.read_text(encoding="utf-8"), r"@sha256:[0-9a-f]{64}")
        self.assertRegex(ga_text, r'"user"\s*:\s*"10001:10001"|user\s*=\s*"10001:10001"')

    def test_adversarial_overlapping_cidrs_and_colliding_asns(self) -> None:
        bad_cidrs = ["10.16.0.0/16", "10.16.200.0/24", "10.26.0.0/16"]
        overlaps = find_overlapping_cidrs(bad_cidrs)
        self.assertIn(("10.16.0.0/16", "10.16.200.0/24"), overlaps)

        bad_children = find_uncontained_subnets("10.26.0.0/16", ["10.26.1.0/24", "10.27.1.0/24"])
        self.assertEqual(bad_children, ["10.27.1.0/24"])

        bad_asns = {"onprem": 65010, "gcp_ncc": 65010, "aws_tgw": 65020}
        collisions = find_colliding_asns(bad_asns)
        self.assertEqual(collisions, [("onprem", "gcp_ncc", 65010)])


if __name__ == "__main__":
    unittest.main()
