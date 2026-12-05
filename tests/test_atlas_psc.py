import json
import os
import pathlib
import re
import shutil
import subprocess
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
ATLAS_DIR = REPO_ROOT / "infra" / "atlas"

REQUIRED_TF_FILES = [
    "versions.tf",
    "variables.tf",
    "atlas_cluster.tf",
    "psc_endpoint.tf",
    "outputs.tf",
]

REQUIRED_ALL_FILES = REQUIRED_TF_FILES + ["workspace_ttl_index.json"]


def check_private_egress(tf_sources: dict[str, str]) -> list[str]:
    """Inspect Terraform sources for public-internet hops or VPC peering violations."""
    violations: list[str] = []
    for filename, content in tf_sources.items():
        if "0.0.0.0/0" in content:
            violations.append(f"{filename}: forbidden public CIDR 0.0.0.0/0 found")
        if re.search(r'\bresource\s+"mongodbatlas_network_peering"', content):
            violations.append(f"{filename}: forbidden mongodbatlas_network_peering resource found")
        if re.search(r'\bresource\s+"[^"]*vpc_peering[^"]*"', content) or "vpc_peering" in content:
            violations.append(f"{filename}: forbidden vpc_peering reference found")
        if re.search(r'\bresource\s+"mongodbatlas_project_ip_access_list"', content):
            violations.append(f"{filename}: forbidden mongodbatlas_project_ip_access_list resource found")
    return violations


def _to_wsl_path(win_path: pathlib.Path) -> str:
    resolved = win_path.resolve()
    posix = resolved.as_posix()
    if os.name != "nt" or ":" not in posix:
        return posix
    drive, rest = posix.split(":", 1)
    return f"/mnt/{drive.lower()}{rest}"


class TestAtlasPscModule(unittest.TestCase):
    """DOD-04 / TEST-004 verification for MongoDB Atlas + GCP PSC module."""

    def test_required_files_exist_with_utf8_lf(self) -> None:
        self.assertTrue(ATLAS_DIR.is_dir(), f"Missing directory: {ATLAS_DIR}")
        for fname in REQUIRED_ALL_FILES:
            fpath = ATLAS_DIR / fname
            self.assertTrue(fpath.is_file(), f"Missing required file: {fpath}")
            raw = fpath.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{fname} has UTF-8 BOM")
            self.assertNotIn(b"\r\n", raw, f"{fname} must use LF line endings")
            raw.decode("utf-8")

    def test_versions_tf_pins_providers(self) -> None:
        text = (ATLAS_DIR / "versions.tf").read_text(encoding="utf-8")
        self.assertIn(">= 1.6.0", text)
        self.assertIn("mongodb/mongodbatlas", text)
        self.assertIn("~> 1.18", text)
        self.assertIn("hashicorp/google", text)
        self.assertIn("~> 6.0", text)

    def test_variables_tf_required_defaults_and_cidr_validation(self) -> None:
        text = (ATLAS_DIR / "variables.tf").read_text(encoding="utf-8")
        for req_var in (
            "atlas_org_id",
            "atlas_project_name",
            "gcp_project_id",
            "gcp_vpc_network_self_link",
            "gcp_psc_subnetwork_self_link",
        ):
            self.assertRegex(text, rf'variable\s+"{req_var}"')
        self.assertIn('default     = "us-central1"', text)
        self.assertIn('default     = "10.16.200.0/24"', text)
        self.assertIn("default     = true", text)
        self.assertIn('default     = "M30"', text)
        self.assertIn('default     = "prod"', text)
        self.assertIn("validation {", text)
        self.assertIn('var.psc_cidr == "10.16.200.0/24"', text)

    def test_atlas_cluster_and_psc_endpoint_architecture(self) -> None:
        cluster_tf = (ATLAS_DIR / "atlas_cluster.tf").read_text(encoding="utf-8")
        self.assertIn('resource "mongodbatlas_project"', cluster_tf)
        self.assertIn('resource "mongodbatlas_advanced_cluster" "desktop_workspaces"', cluster_tf)
        self.assertIn("US_CENTRAL_1", cluster_tf)
        self.assertIn('"GCP"', cluster_tf)
        self.assertIn("termination_protection_enabled = var.atlas_deletion_protection", cluster_tf)
        self.assertIn("backup_enabled                 = true", cluster_tf)
        self.assertIn("pit_enabled                    = true", cluster_tf)
        self.assertIn("hybrid-stock-omnichannel-suite", cluster_tf)
        self.assertIn("atlas-psc", cluster_tf)

        psc_tf = (ATLAS_DIR / "psc_endpoint.tf").read_text(encoding="utf-8")
        self.assertIn('resource "google_project_service" "compute_api"', psc_tf)
        self.assertIn("compute.googleapis.com", psc_tf)
        self.assertIn('resource "mongodbatlas_privatelink_endpoint" "gcp_psc"', psc_tf)
        self.assertIn('resource "google_compute_address" "atlas_psc_ip"', psc_tf)
        self.assertIn('address_type = "INTERNAL"', psc_tf)
        self.assertIn('purpose      = "GCE_ENDPOINT"', psc_tf)
        self.assertIn('resource "google_compute_forwarding_rule" "atlas_psc_rule"', psc_tf)
        self.assertIn('load_balancing_scheme = ""', psc_tf)
        self.assertIn("network               = var.gcp_vpc_network_self_link", psc_tf)
        self.assertIn("hybrid-stock-omnichannel-suite", psc_tf)
        self.assertIn('resource "mongodbatlas_privatelink_endpoint_service" "gcp_psc_service"', psc_tf)
        self.assertIn('resource "google_compute_firewall" "allow_gke_to_atlas_psc"', psc_tf)
        self.assertIn('"27017"', psc_tf)
        self.assertIn('"10.16.64.0/18"', psc_tf)
        self.assertTrue(
            '"10.16.200.0/24"' in psc_tf or "var.psc_cidr" in psc_tf,
            "Firewall destination_ranges must target 10.16.200.0/24 or var.psc_cidr",
        )

        outputs_tf = (ATLAS_DIR / "outputs.tf").read_text(encoding="utf-8")
        self.assertIn("private_endpoint", outputs_tf)
        self.assertIn("zero_public_hops", outputs_tf)
        self.assertIn("value       = true", outputs_tf)

    def test_private_egress_checker_passes_on_prod_tf(self) -> None:
        tf_sources = {
            fname: (ATLAS_DIR / fname).read_text(encoding="utf-8")
            for fname in REQUIRED_TF_FILES
        }
        violations = check_private_egress(tf_sources)
        self.assertEqual(violations, [], f"Unexpected violations: {violations}")

    def test_adversarial_negative_public_cidr_and_peering_rejected(self) -> None:
        bad_cidr = {"evil.tf": 'cidr_blocks = ["0.0.0.0/0"]\n'}
        self.assertTrue(
            any("0.0.0.0/0" in v for v in check_private_egress(bad_cidr)),
            "Checker must reject 0.0.0.0/0",
        )

        bad_peering = {
            "evil_peer.tf": 'resource "mongodbatlas_network_peering" "bad" {}\n'
        }
        self.assertTrue(
            any("mongodbatlas_network_peering" in v for v in check_private_egress(bad_peering)),
            "Checker must reject mongodbatlas_network_peering",
        )

        bad_vpc_peering = {
            "evil_vpc.tf": 'resource "google_compute_network_peering" "vpc_peering" {}\n'
        }
        self.assertTrue(
            any("vpc_peering" in v for v in check_private_egress(bad_vpc_peering)),
            "Checker must reject vpc_peering",
        )

    def test_workspace_ttl_index_json_spec(self) -> None:
        spec = json.loads((ATLAS_DIR / "workspace_ttl_index.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["collection"], "desktop_workspaces")
        self.assertEqual(spec["max_bytes"], 262144)
        self.assertIn("schema_version", spec["schema_validation"]["required"])
        self.assertIn("preset_version", spec["schema_validation"]["required"])
        self.assertEqual(spec["optimistic_concurrency"]["field"], "preset_version")
        self.assertTrue(spec["pii_and_order_fields_forbidden"])

        ttl_indexes = [idx for idx in spec["indexes"] if idx.get("name") == "ttl_deleted_at_30d"]
        self.assertEqual(len(ttl_indexes), 1)
        self.assertEqual(ttl_indexes[0]["keys"], {"deleted_at": 1})
        self.assertEqual(ttl_indexes[0]["expireAfterSeconds"], 2592000)

    def test_terraform_fmt_check_and_tflint(self) -> None:
        ran_fmt = False
        tf_bin = shutil.which("terraform")
        if tf_bin:
            fmt_proc = subprocess.run(
                [tf_bin, "fmt", "-check", "-recursive", str(ATLAS_DIR)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                fmt_proc.returncode,
                0,
                f"terraform fmt check failed:\nstdout={fmt_proc.stdout}\nstderr={fmt_proc.stderr}",
            )
            ran_fmt = True

        tofu_bin = shutil.which("tofu")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        if tofu_bin:
            tofu_proc = subprocess.run(
                [tofu_bin, "fmt", "-check", "-recursive", str(ATLAS_DIR)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                tofu_proc.returncode,
                0,
                f"tofu fmt check failed:\nstdout={tofu_proc.stdout}\nstderr={tofu_proc.stderr}",
            )
            ran_fmt = True
        elif wsl_bin:
            wsl_dir = _to_wsl_path(ATLAS_DIR)
            tofu_proc = subprocess.run(
                [wsl_bin, "tofu", "fmt", "-check", "-recursive", wsl_dir],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                tofu_proc.returncode,
                0,
                f"wsl tofu fmt check failed:\nstdout={tofu_proc.stdout}\nstderr={tofu_proc.stderr}",
            )
            ran_fmt = True

        self.assertTrue(ran_fmt, "terraform or tofu CLI must be installed natively or via WSL")

        tflint_bin = shutil.which("tflint")
        if tflint_bin:
            tflint_cmd = [tflint_bin, f"--chdir={ATLAS_DIR}"]
        elif wsl_bin:
            wsl_atlas_dir = _to_wsl_path(ATLAS_DIR)
            tflint_cmd = [wsl_bin, "tflint", f"--chdir={wsl_atlas_dir}"]
        else:
            self.fail("tflint must be installed natively or via WSL")

        tflint_proc = subprocess.run(
            tflint_cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            tflint_proc.returncode,
            0,
            f"tflint failed:\nstdout={tflint_proc.stdout}\nstderr={tflint_proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
