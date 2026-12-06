import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPANNER_TF = REPO_ROOT / "infra" / "gcp" / "spanner_ledger.tf"
GCP_VARS_TF = REPO_ROOT / "infra" / "gcp" / "variables.tf"
UP_SQL = REPO_ROOT / "infra" / "gcp" / "migrations" / "001_init_order_ledger.sql"
DOWN_SQL = REPO_ROOT / "infra" / "gcp" / "migrations" / "002_down_order_ledger.sql"

FORBIDDEN_UI_TOKENS = (
    "workspace",
    "layout",
    "chart",
    "preset",
    "ui_state",
    "panel",
)


def find_forbidden_ui_tokens(ddl_text: str) -> list[str]:
    """Return any forbidden UI/layout identifiers found in Spanner DDL."""
    lowered = ddl_text.lower()
    hits: list[str] = []
    for token in FORBIDDEN_UI_TOKENS:
        if re.search(rf"\b[a-z0-9_]*{re.escape(token)}[a-z0-9_]*\b", lowered):
            hits.append(token)
    return hits


def extract_table_names(ddl_text: str) -> list[str]:
    """Extract CREATE TABLE names from GoogleSQL DDL."""
    return re.findall(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)",
        ddl_text,
        flags=re.IGNORECASE,
    )


class TestSpannerSchema(unittest.TestCase):
    def test_required_files_exist(self) -> None:
        self.assertTrue(SPANNER_TF.is_file(), f"Missing {SPANNER_TF}")
        self.assertTrue(UP_SQL.is_file(), f"Missing {UP_SQL}")
        self.assertTrue(DOWN_SQL.is_file(), f"Missing {DOWN_SQL}")

    def test_terraform_fmt_and_tflint(self) -> None:
        self.assertTrue(SPANNER_TF.is_file(), f"Missing {SPANNER_TF}")
        ran_fmt = False
        tf_bin = shutil.which("terraform")
        if tf_bin:
            fmt_proc = subprocess.run(
                [tf_bin, "fmt", "-check", str(SPANNER_TF)],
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
            tofu_fmt_proc = subprocess.run(
                [tofu_bin, "fmt", "-check", str(SPANNER_TF)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                tofu_fmt_proc.returncode,
                0,
                f"tofu fmt -check failed:\n{tofu_fmt_proc.stdout}\n{tofu_fmt_proc.stderr}",
            )
            ran_fmt = True
        elif wsl_bin:
            tofu_fmt_proc = subprocess.run(
                [wsl_bin, "--cd", str(SPANNER_TF.parent), "tofu", "fmt", "-check", SPANNER_TF.name],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                tofu_fmt_proc.returncode,
                0,
                f"wsl tofu fmt -check failed:\n{tofu_fmt_proc.stdout}\n{tofu_fmt_proc.stderr}",
            )
            ran_fmt = True

        self.assertTrue(ran_fmt, "terraform or tofu CLI must be installed natively or via WSL")

        tflint_bin = shutil.which("tflint")
        if tflint_bin:
            tflint_cmd = [
                tflint_bin,
                f"--chdir={SPANNER_TF.parent}",
                f"--filter={SPANNER_TF.name}",
                "--disable-rule=terraform_required_version",
                "--disable-rule=terraform_required_providers",
            ]
        elif wsl_bin:
            tflint_cmd = [
                wsl_bin,
                "--cd",
                str(SPANNER_TF.parent),
                "tflint",
                f"--filter={SPANNER_TF.name}",
                "--disable-rule=terraform_required_version",
                "--disable-rule=terraform_required_providers",
            ]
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
            f"tflint failed:\n{tflint_proc.stdout}\n{tflint_proc.stderr}",
        )

    def test_spanner_tf_guardrails(self) -> None:
        content = SPANNER_TF.read_text(encoding="utf-8")
        gcp_vars = GCP_VARS_TF.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'variable\s+"([^"]+)"', content), [])
        self.assertIn("google_project_service", content)
        self.assertIn("spanner.googleapis.com", content)
        self.assertRegex(content, r"disable_on_destroy\s*=\s*false\b")
        self.assertRegex(content, r'config\s*=\s*"nam6"')
        self.assertRegex(content, r'app\s*=\s*"hybrid-stock-omnichannel-suite"')
        self.assertRegex(content, r"deletion_protection\s*=\s*var\.spanner_deletion_protection\b")
        self.assertRegex(content, r"enable_drop_protection\s*=\s*var\.spanner_deletion_protection\b")
        self.assertRegex(content, r'version_retention_period\s*=\s*"7d"')
        self.assertIn("force_destroy", content)
        self.assertIn("var.spanner_processing_units", content)
        self.assertRegex(
            gcp_vars,
            r'variable\s+"spanner_deletion_protection"[\s\S]*?default\s*=\s*false',
        )
        self.assertRegex(
            gcp_vars,
            r'variable\s+"spanner_processing_units"[\s\S]*?default\s*=\s*100\b',
        )
        self.assertIn("google_service_account", content)
        self.assertIn("ledger_writer", content)
        self.assertIn("roles/spanner.databaseUser", content)
        self.assertIn("roles/spanner.databaseReader", content)

    def test_up_migration_tables_and_constraints(self) -> None:
        ddl = UP_SQL.read_text(encoding="utf-8")
        tables = extract_table_names(ddl)
        for required_table in (
            "orders",
            "execution_fills",
            "idempotency_keys",
            "risk_breaker_events",
        ):
            self.assertIn(required_table, tables, f"Missing table {required_table}")

        self.assertIn("row_version", ddl)
        self.assertIn("account_seq_id", ddl)
        self.assertIn("schema_version", ddl)
        for ticker in ("ACME", "NOVA", "GLOB", "VRTX-SIM"):
            self.assertIn(f"'{ticker}'", ddl)
        self.assertIn("quantity > 0 AND limit_price_micros > 0", ddl)
        self.assertRegex(
            ddl,
            r"ROW\s+DELETION\s+POLICY\s*\(\s*OLDER_THAN\s*\(\s*expires_at\s*,\s*INTERVAL\s+0\s+DAY\s*\)\s*\)",
        )

    def test_zero_ui_layout_bloat_and_adversarial_negative_check(self) -> None:
        ddl = UP_SQL.read_text(encoding="utf-8")
        self.assertEqual(
            find_forbidden_ui_tokens(ddl),
            [],
            "UI/workspace/chart/layout identifiers found in Spanner DDL",
        )
        synthetic_bad_ddl = (
            "CREATE TABLE bad_ui_state (account_id STRING(64), workspace_layout_json STRING(MAX));"
        )
        bad_hits = find_forbidden_ui_tokens(synthetic_bad_ddl)
        self.assertTrue(
            len(bad_hits) > 0 and "workspace" in bad_hits and "layout" in bad_hits,
            "Adversarial negative check must catch workspace_layout_json",
        )

    def test_down_migration_idempotent_rollback(self) -> None:
        down_ddl = DOWN_SQL.read_text(encoding="utf-8")
        for table_name in (
            "execution_fills",
            "orders",
            "idempotency_keys",
            "risk_breaker_events",
        ):
            self.assertRegex(
                down_ddl,
                rf"DROP\s+TABLE\s+IF\s+EXISTS\s+{table_name}\b",
                f"Down migration must idempotently drop {table_name}",
            )
        # Child table execution_fills must be dropped before parent table orders
        fills_pos = down_ddl.find("execution_fills")
        orders_pos = down_ddl.find("orders")
        self.assertLess(
            fills_pos,
            orders_pos,
            "execution_fills must be dropped before parent table orders",
        )


if __name__ == "__main__":
    unittest.main()
