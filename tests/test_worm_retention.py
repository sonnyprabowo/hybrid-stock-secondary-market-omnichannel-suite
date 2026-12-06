"""Verification tests for 7-year WORM vault, 30-day session TTL, and 90-day BigQuery replay."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unittest
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORM_TF = REPO_ROOT / "infra" / "aws" / "worm_vault.tf"
BQ_TF = REPO_ROOT / "infra" / "gcp" / "bigquery_replay.tf"
AWS_VARS_TF = REPO_ROOT / "infra" / "aws" / "variables.tf"
GCP_VARS_TF = REPO_ROOT / "infra" / "gcp" / "variables.tf"

SECONDS_30_DAYS = 30 * 24 * 60 * 60  # 2592000
MS_90_DAYS = 90 * 24 * 60 * 60 * 1000  # 7776000000
MIN_WORM_YEARS = 7
MIN_WORM_MONTHS = 84

REQUIRED_DENY_ACTIONS = (
    "s3:DeleteObject",
    "s3:DeleteObjectVersion",
    "s3:PutObjectRetention",
    "s3:BypassGovernanceRetention",
)

FORBIDDEN_UI_TOKENS = (
    "workspace",
    "layout",
    "chart",
    "preset",
    "ui_state",
    "panel",
)


def find_forbidden_ui_tokens(text: str) -> list[str]:
    """Return any forbidden UI/layout identifiers found in analytical schemas."""
    lowered = text.lower()
    hits: list[str] = []
    for token in FORBIDDEN_UI_TOKENS:
        if re.search(rf"\b[a-z0-9_]*{re.escape(token)}[a-z0-9_]*\b", lowered):
            hits.append(token)
    return hits


@dataclass(frozen=True)
class WormPolicyDecision:
    allowed: bool
    status_code: int
    error_code: str
    message: str


def validate_worm_config(mode: str, retention_years: int, deny_actions: tuple[str, ...]) -> None:
    """Validate WORM compliance posture (COMPLIANCE >= 7y / 84m and explicit delete-deny)."""
    if mode != "COMPLIANCE":
        raise ValueError(f"ERR_WORM_POLICY_INVALID: mode must be COMPLIANCE, got {mode!r}")
    if retention_years < MIN_WORM_YEARS or (retention_years * 12) < MIN_WORM_MONTHS:
        raise ValueError(
            f"ERR_WORM_POLICY_INVALID: retention must be >= 7 years (84 months), got {retention_years}"
        )
    missing_denies = [act for act in REQUIRED_DENY_ACTIONS if act not in deny_actions]
    if missing_denies:
        raise ValueError(f"ERR_WORM_POLICY_INVALID: missing explicit Deny actions {missing_denies}")


def simulate_worm_api_call(
    action: str,
    elapsed_months: int,
    mode: str,
    retention_years: int,
    deny_actions: tuple[str, ...],
) -> WormPolicyDecision:
    """Simulate S3 Object Lock COMPLIANCE API enforcement against delete/bypass before 84 months."""
    validate_worm_config(mode=mode, retention_years=retention_years, deny_actions=deny_actions)
    retention_months = retention_years * 12
    if action in deny_actions or (
        action in REQUIRED_DENY_ACTIONS and elapsed_months < retention_months
    ):
        return WormPolicyDecision(
            allowed=False,
            status_code=403,
            error_code="AccessDenied / ERR_WORM_IMMUTABLE",
            message=(
                f"{action} denied under {mode} Object Lock before {retention_months} months "
                f"(elapsed={elapsed_months}m)"
            ),
        )
    if action in ("s3:PutObject", "s3:GetObject"):
        return WormPolicyDecision(
            allowed=True,
            status_code=200,
            error_code="OK",
            message=f"{action} permitted",
        )
    return WormPolicyDecision(
        allowed=False,
        status_code=403,
        error_code="AccessDenied",
        message=f"Default-deny for unapproved action {action}",
    )


def simulate_ephemeral_session_ttl(created_at_s: int, now_s: int, ttl_seconds: int) -> bool:
    """Return True if ephemeral session entry is expired/purged at now_s."""
    if ttl_seconds <= 0 or ttl_seconds > SECONDS_30_DAYS:
        raise ValueError(f"Invalid ephemeral session TTL: {ttl_seconds}")
    return (now_s - created_at_s) >= ttl_seconds


def simulate_bq_hot_window_expired(ingested_at_ms: int, now_ms: int, expiration_ms: int) -> bool:
    """Return True if BigQuery 90-day hot analytical partition is expired at now_ms."""
    if expiration_ms != MS_90_DAYS:
        raise ValueError(f"Invalid BigQuery hot retention ms: {expiration_ms}")
    return (now_ms - ingested_at_ms) >= expiration_ms


class TestWormRetention(unittest.TestCase):
    """Verification suite for 7-year WORM vault and BigQuery hot replay."""

    def test_required_files_exist_utf8_lf(self) -> None:
        for path in (WORM_TF, BQ_TF, AWS_VARS_TF, GCP_VARS_TF):
            self.assertTrue(path.is_file(), f"Missing required IaC file: {path}")
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{path.name} must not have UTF-8 BOM")
            self.assertNotIn(b"\r\n", raw, f"{path.name} must use LF line endings")
            raw.decode("utf-8")

    def test_terraform_fmt_tofu_fmt_and_tflint(self) -> None:
        tf_bin = shutil.which("terraform")
        tofu_bin = shutil.which("tofu")
        wsl_bin = shutil.which("wsl") if os.name == "nt" else None
        tflint_bin = shutil.which("tflint")

        for tf_file in (WORM_TF, BQ_TF):
            self.assertTrue(tf_file.is_file(), f"Missing {tf_file}")
            ran_fmt = False

            if tf_bin:
                fmt_proc = subprocess.run(
                    [tf_bin, "fmt", "-check", str(tf_file)],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    fmt_proc.returncode,
                    0,
                    f"terraform fmt -check failed on {tf_file.name}:\n{fmt_proc.stdout}\n{fmt_proc.stderr}",
                )
                ran_fmt = True

            if tofu_bin:
                tofu_proc = subprocess.run(
                    [tofu_bin, "fmt", "-check", str(tf_file)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tofu_proc.returncode,
                    0,
                    f"tofu fmt -check failed on {tf_file.name}:\n{tofu_proc.stdout}\n{tofu_proc.stderr}",
                )
                ran_fmt = True
            elif wsl_bin:
                tofu_proc = subprocess.run(
                    [wsl_bin, "--cd", str(tf_file.parent), "tofu", "fmt", "-check", tf_file.name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    tofu_proc.returncode,
                    0,
                    f"wsl tofu fmt -check failed on {tf_file.name}:\n{tofu_proc.stdout}\n{tofu_proc.stderr}",
                )
                ran_fmt = True

            self.assertTrue(ran_fmt, "terraform or tofu CLI must be installed natively or via WSL")

            if tflint_bin:
                tflint_proc = subprocess.run(
                    [
                        tflint_bin,
                        f"--chdir={tf_file.parent}",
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
                    f"tflint failed on {tf_file.name}:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
                )
            elif wsl_bin:
                tflint_proc = subprocess.run(
                    [
                        wsl_bin,
                        "--cd",
                        str(tf_file.parent),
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
                    f"wsl tflint failed on {tf_file.name}:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
                )
            else:
                self.fail("tflint must be installed natively or via WSL")

    def test_aws_worm_vault_and_root_coexistence(self) -> None:
        text = WORM_TF.read_text(encoding="utf-8")
        aws_vars_text = AWS_VARS_TF.read_text(encoding="utf-8")

        # Root coexistence: must NOT collide with global_accelerator.tf / versions.tf
        self.assertNotRegex(text, r"(?m)^\s*terraform\s*\{")
        self.assertNotRegex(text, r'(?m)^\s*provider\s+"aws"\s*\{')
        self.assertEqual(re.findall(r'variable\s+"([^"]+)"', text), [])
        self.assertNotIn("aws_iam_access_key", text)

        # S3 Object Lock COMPLIANCE 7-year (84-month) + CRR + KMS + public access block
        self.assertRegex(text, r"object_lock_enabled\s*=\s*true")
        self.assertRegex(text, r"force_destroy\s*=\s*false")
        self.assertRegex(text, r'mode\s*=\s*"COMPLIANCE"')
        self.assertIn("var.worm_retention_years >= 7", aws_vars_text)
        self.assertIn("84", text)
        self.assertRegex(text, r"enable_key_rotation\s*=\s*true")
        self.assertIn("aws_s3_bucket_object_lock_configuration", text)
        self.assertIn("aws_s3_bucket_replication_configuration", text)
        self.assertIn("provider = aws.failover", text)
        for block_attr in (
            "block_public_acls",
            "block_public_policy",
            "ignore_public_acls",
            "restrict_public_buckets",
        ):
            self.assertRegex(text, rf"{block_attr}\s*=\s*true")

        # Explicit delete-deny bucket policy for Principal "*"
        self.assertIn("aws_s3_bucket_policy", text)
        self.assertRegex(text, r'effect\s*=\s*"Deny"')
        for act in REQUIRED_DENY_ACTIONS:
            self.assertIn(f'"{act}"', text)

        # Keyless GKE Workload Identity -> AWS STS OIDC role (write-only, zero delete)
        self.assertIn('resource "aws_iam_role" "worm_shipper_wif"', text)
        self.assertIn("sts:AssumeRoleWithWebIdentity", text)
        self.assertIn("var.worm_oidc_issuer_url", text)
        self.assertIn('"s3:PutObject"', text)
        self.assertIn('"kms:GenerateDataKey"', text)

        # DynamoDB Global 30-day TTL + PITR + SSE + replica
        self.assertIn('resource "aws_dynamodb_table" "ephemeral_sessions"', text)
        self.assertIn('attribute_name = "expires_at_epoch"', text)
        self.assertRegex(text, r"stream_enabled\s*=\s*true")
        self.assertIn("point_in_time_recovery", text)
        self.assertIn("server_side_encryption", text)
        self.assertRegex(text, r"region_name\s*=\s*var\.worm_failover_region")
        self.assertRegex(
            text, r"deletion_protection_enabled\s*=\s*var\.worm_deletion_protection"
        )

        # ElastiCache Valkey/Redis 30-day (2592000s) TTL + encryption at-rest/in-transit + Multi-AZ
        self.assertIn('resource "aws_elasticache_replication_group" "ephemeral_sessions"', text)
        self.assertRegex(text, r"at_rest_encryption_enabled\s*=\s*true")
        self.assertRegex(text, r"transit_encryption_enabled\s*=\s*true")
        self.assertRegex(text, r"multi_az_enabled\s*=\s*true")
        self.assertIn("volatile-ttl", text)
        self.assertIn("2592000", text)

        # Mandatory resource tags
        self.assertIn('app       = "hybrid-stock-omnichannel-suite"', text)
        self.assertIn('component = "worm-audit"', text)

    def test_gcp_bigquery_replay_and_root_coexistence(self) -> None:
        text = BQ_TF.read_text(encoding="utf-8")

        # Root coexistence: must NOT declare terraform {} or provider "google"
        self.assertNotRegex(text, r"(?m)^\s*terraform\s*\{")
        self.assertNotRegex(text, r'(?m)^\s*provider\s+"google"\s*\{')

        # Unique API enablement & dataset US 90-day (7776000000 ms)
        self.assertIn('resource "google_project_service" "bigquery_api"', text)
        self.assertIn('"bigquery.googleapis.com"', text)
        self.assertRegex(text, r"disable_on_destroy\s*=\s*false")
        self.assertIn('resource "google_bigquery_dataset" "hot_replay"', text)
        self.assertRegex(text, r'location\s*=\s*"US"')
        self.assertIn("var.bq_hot_retention_days * 86400000", text)
        self.assertIn("delete_contents_on_destroy      = !var.bq_deletion_protection", text)

        # 3 partitioned hot replay tables with schema_version & account_seq_id & 0 UI columns
        for table_name in (
            "order_events_hot",
            "execution_fills_hot",
            "risk_breaker_audit_hot",
        ):
            self.assertIn(f'table_id            = "{table_name}"', text)
        self.assertRegex(text, r'type\s*=\s*"DAY"')
        self.assertIn("deletion_protection = var.bq_deletion_protection", text)
        self.assertIn("schema_version", text)
        self.assertIn("account_seq_id", text)
        self.assertEqual(
            find_forbidden_ui_tokens(text),
            [],
            "UI/workspace/layout tokens found in BigQuery replay IaC",
        )

        # Dedicated service accounts & least-privilege dataset IAM bindings
        self.assertIn('"bq-replay-writer"', text)
        self.assertIn('"bq-replay-auditor"', text)
        self.assertIn('"roles/bigquery.dataEditor"', text)
        self.assertIn('"roles/bigquery.dataViewer"', text)

    def test_worm_delete_deny_and_ttl_policy_simulations(self) -> None:
        # Ensure real TF configs exist and bind expected values before simulating
        aws_vars_text = AWS_VARS_TF.read_text(encoding="utf-8")
        gcp_vars_text = GCP_VARS_TF.read_text(encoding="utf-8")

        ret_match = re.search(
            r'variable\s+"worm_retention_years"[\s\S]*?default\s*=\s*(\d+)', aws_vars_text
        )
        self.assertIsNotNone(ret_match)
        retention_years = int(ret_match.group(1))
        self.assertEqual(retention_years, 7)

        ttl_match = re.search(
            r'variable\s+"cache_session_ttl_seconds"[\s\S]*?default\s*=\s*(\d+)', aws_vars_text
        )
        self.assertIsNotNone(ttl_match)
        session_ttl_s = int(ttl_match.group(1))
        self.assertEqual(session_ttl_s, SECONDS_30_DAYS)

        bq_days_match = re.search(
            r'variable\s+"bq_hot_retention_days"[\s\S]*?default\s*=\s*(\d+)', gcp_vars_text
        )
        self.assertIsNotNone(bq_days_match)
        bq_expiration_ms = int(bq_days_match.group(1)) * 86400000
        self.assertEqual(bq_expiration_ms, MS_90_DAYS)

        # (a) DeleteObject and BypassGovernanceRetention before 84 months return AccessDenied / ERR_WORM_IMMUTABLE
        for forbidden_action in REQUIRED_DENY_ACTIONS:
            decision = simulate_worm_api_call(
                action=forbidden_action,
                elapsed_months=83,
                mode="COMPLIANCE",
                retention_years=retention_years,
                deny_actions=REQUIRED_DENY_ACTIONS,
            )
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.status_code, 403)
            self.assertEqual(decision.error_code, "AccessDenied / ERR_WORM_IMMUTABLE")

        # Normal PutObject succeeds
        put_decision = simulate_worm_api_call(
            action="s3:PutObject",
            elapsed_months=0,
            mode="COMPLIANCE",
            retention_years=retention_years,
            deny_actions=REQUIRED_DENY_ACTIONS,
        )
        self.assertTrue(put_decision.allowed)
        self.assertEqual(put_decision.status_code, 200)

        # (b) Adversarial: GOVERNANCE mode or < 7 year retention fails policy validation
        with self.assertRaises(ValueError):
            validate_worm_config("GOVERNANCE", 7, REQUIRED_DENY_ACTIONS)
        with self.assertRaises(ValueError):
            validate_worm_config("COMPLIANCE", 6, REQUIRED_DENY_ACTIONS)

        # (c) Ephemeral session entries expire at 30 days (2592000s)
        self.assertFalse(simulate_ephemeral_session_ttl(1000, 1000 + SECONDS_30_DAYS - 1, session_ttl_s))
        self.assertTrue(simulate_ephemeral_session_ttl(1000, 1000 + SECONDS_30_DAYS, session_ttl_s))

        # (d) BigQuery hot window expires at 90 days (7776000000 ms)
        self.assertFalse(simulate_bq_hot_window_expired(0, MS_90_DAYS - 1, bq_expiration_ms))
        self.assertTrue(simulate_bq_hot_window_expired(0, MS_90_DAYS, bq_expiration_ms))

        # (e) Adversarial: UI layout column injection caught
        self.assertIn("workspace", find_forbidden_ui_tokens("workspace_layout_json"))


if __name__ == "__main__":
    unittest.main()
