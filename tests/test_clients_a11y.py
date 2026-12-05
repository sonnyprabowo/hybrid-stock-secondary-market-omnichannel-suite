#!/usr/bin/env python3
"""Omnichannel client scaffolds (Web, Desktop, Android, iOS), WCAG 2.2 AA & i18n/l10n tests."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLIENTS_ROOT = REPO_ROOT / "app" / "clients"

EXPECTED_FILES = [
    "app/clients/web/package.json",
    "app/clients/web/package-lock.json",
    "app/clients/web/tsconfig.json",
    "app/clients/web/src/theme/tokens.ts",
    "app/clients/web/src/i18n/en-US.json",
    "app/clients/web/src/i18n/es-ES.json",
    "app/clients/web/src/i18n/index.ts",
    "app/clients/web/src/components/RiskHaltBanner.tsx",
    "app/clients/web/src/components/OrderTicket.tsx",
    "app/clients/web/src/components/WorkspaceBar.tsx",
    "app/clients/web/src/App.tsx",
    "app/clients/web/test/a11y_i18n.test.mjs",
    "app/clients/desktop/package.json",
    "app/clients/desktop/package-lock.json",
    "app/clients/desktop/electron/main.ts",
    "app/clients/desktop/electron/preload.ts",
    "app/clients/desktop/src/workspace_fallback.ts",
    "app/clients/desktop/src/i18n/en-US.json",
    "app/clients/desktop/src/i18n/es-ES.json",
    "app/clients/desktop/rust-core/Cargo.toml",
    "app/clients/desktop/rust-core/Cargo.lock",
    "app/clients/desktop/rust-core/src/lib.rs",
    "app/clients/mobile/android/settings.gradle.kts",
    "app/clients/mobile/android/build.gradle.kts",
    "app/clients/mobile/android/src/main/kotlin/com/example/omnichannel/TradingScreen.kt",
    "app/clients/mobile/android/src/main/res/values/strings.xml",
    "app/clients/mobile/android/src/main/res/values-es/strings.xml",
    "app/clients/mobile/ios/Package.swift",
    "app/clients/mobile/ios/Sources/OmnichannelTrading/TradingView.swift",
    "app/clients/mobile/ios/Resources/en.lproj/Localizable.strings",
    "app/clients/mobile/ios/Resources/es.lproj/Localizable.strings",
]

ALLOWED_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "127.0.0.1",
    "www.apache.org",
    "apache.org",
    "json-schema.org",
)


def _linearize_channel(c_8bit: int) -> float:
    c = c_8bit / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    r = _linearize_channel(int(h[0:2], 16))
    g = _linearize_channel(int(h[2:4], 16))
    b = _linearize_channel(int(h[4:6], 16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def parse_ios_strings(text: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("/*"):
            continue
        m = re.match(r'^"([^"]+)"\s*=\s*"([^"]*)";$', stripped)
        if m:
            entries[m.group(1)] = m.group(2)
    return entries


class TestOmnichannelClientsA11yAndI18n(unittest.TestCase):
    def test_01_all_expected_client_files_exist_and_zero_py_under_clients(self) -> None:
        missing = [p for p in EXPECTED_FILES if not (REPO_ROOT / p).is_file()]
        self.assertEqual(missing, [], f"Missing client scaffold files: {missing}")

        py_files = [p.relative_to(REPO_ROOT).as_posix() for p in CLIENTS_ROOT.rglob("*.py")]
        self.assertEqual(py_files, [], f"GR-48/CI-21 violation: .py files under app/clients: {py_files}")

    def test_02_cleanroom_offline_lockfiles_and_urls(self) -> None:
        for pkg_dir in ("app/clients/web", "app/clients/desktop"):
            pkg = json.loads((REPO_ROOT / pkg_dir / "package.json").read_text(encoding="utf-8"))
            lock = json.loads((REPO_ROOT / pkg_dir / "package-lock.json").read_text(encoding="utf-8"))
            self.assertEqual(lock.get("lockfileVersion"), 3, f"{pkg_dir} must use lockfileVersion 3")
            self.assertEqual(pkg.get("dependencies", {}), {}, f"{pkg_dir} must have zero external dependencies")
            self.assertEqual(pkg.get("devDependencies", {}), {}, f"{pkg_dir} must have zero external devDependencies")

        for rel in EXPECTED_FILES:
            content = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("TO" + "DO:", content, f"Unresolved task marker found in {rel}")
            self.assertNotIn("FIX" + "ME:", content, f"Unresolved fix marker found in {rel}")
            for match in re.finditer(r"https?://([A-Za-z0-9.-]+)", content):
                domain = match.group(1).lower()
                ok = domain in ALLOWED_DOMAINS or any(
                    domain.endswith("." + d) for d in ("example.com", "example.org", "example.net")
                )
                self.assertTrue(ok, f"Disallowed domain {domain!r} in {rel}")

    def test_03_wcag_22_aa_contrast_math_and_negative_rejection(self) -> None:
        tokens_text = (REPO_ROOT / "app/clients/web/src/theme/tokens.ts").read_text(encoding="utf-8")
        tokens = dict(re.findall(r'(\w+)\s*:\s*"(#[0-9A-Fa-f]{6})"', tokens_text))
        for required_key in (
            "bgPrimary",
            "bgSurface",
            "textPrimary",
            "textSecondary",
            "accentPrimary",
            "accentFocusRing",
            "haltBg",
            "haltText",
            "buyButtonBg",
            "buyButtonText",
            "sellButtonBg",
            "sellButtonText",
        ):
            self.assertIn(required_key, tokens, f"Missing color token {required_key}")

        normal_pairs = [
            ("textPrimary", "bgPrimary"),
            ("textPrimary", "bgSurface"),
            ("textSecondary", "bgPrimary"),
            ("textSecondary", "bgSurface"),
            ("haltText", "haltBg"),
            ("buyButtonText", "buyButtonBg"),
            ("sellButtonText", "sellButtonBg"),
        ]
        for fg, bg in normal_pairs:
            ratio = contrast_ratio(tokens[fg], tokens[bg])
            self.assertGreaterEqual(ratio, 4.5, f"{fg} on {bg} contrast {ratio:.2f} < 4.5:1")

        ui_pairs = [
            ("accentFocusRing", "bgPrimary"),
            ("accentFocusRing", "bgSurface"),
            ("accentPrimary", "bgPrimary"),
        ]
        for fg, bg in ui_pairs:
            ratio = contrast_ratio(tokens[fg], tokens[bg])
            self.assertGreaterEqual(ratio, 3.0, f"{fg} on {bg} UI/focus contrast {ratio:.2f} < 3.0:1")

        # Negative assertion: prove low-contrast pair is rejected
        bad_ratio = contrast_ratio("#777777", "#999999")
        self.assertLess(bad_ratio, 4.5, "Negative check: #777777 on #999999 must fail 4.5:1")

    def test_04_web_semantic_aria_keyboard_and_no_positive_tabindex(self) -> None:
        app_tsx = (REPO_ROOT / "app/clients/web/src/App.tsx").read_text(encoding="utf-8")
        banner_tsx = (REPO_ROOT / "app/clients/web/src/components/RiskHaltBanner.tsx").read_text(encoding="utf-8")
        ticket_tsx = (REPO_ROOT / "app/clients/web/src/components/OrderTicket.tsx").read_text(encoding="utf-8")
        bar_tsx = (REPO_ROOT / "app/clients/web/src/components/WorkspaceBar.tsx").read_text(encoding="utf-8")
        combined = "\n".join([app_tsx, banner_tsx, ticket_tsx, bar_tsx])

        for tag in ("<main", "<nav", "<button", "<label", "aria-label="):
            self.assertIn(tag, combined, f"Missing semantic/ARIA element {tag}")

        self.assertIn('aria-live="assertive"', banner_tsx, "RiskHaltBanner must use aria-live='assertive'")
        self.assertIn('role="alert"', banner_tsx, "RiskHaltBanner must expose role='alert'")
        self.assertIn("onKeyDown", combined, "Keyboard navigation handlers must be present")
        for key_name in ("Escape", "Enter", "Arrow"):
            self.assertIn(key_name, combined, f"Expected keyboard handling for {key_name}")

        # Zero positive tabindex traps
        pos_tabindex = re.findall(r"tabIndex\s*=\s*\{?\s*([1-9]\d*)", combined)
        self.assertEqual(pos_tabindex, [], f"Positive tabIndex trap found: {pos_tabindex}")

        # Domain & synthetic tickers
        self.assertIn("trade.example.com", app_tsx)
        self.assertIn("Idempotency-Key", combined)
        for ticker in ("ACME", "NOVA", "GLOB", "VRTX-SIM"):
            self.assertIn(ticker, combined)

    def test_05_i18n_key_parity_and_expansion_across_all_platforms(self) -> None:
        # Web i18n
        web_en = json.loads((REPO_ROOT / "app/clients/web/src/i18n/en-US.json").read_text(encoding="utf-8"))
        web_es = json.loads((REPO_ROOT / "app/clients/web/src/i18n/es-ES.json").read_text(encoding="utf-8"))
        self.assertEqual(set(web_en.keys()), set(web_es.keys()), "Web i18n key mismatch")
        self.assertGreaterEqual(len(web_en), 8)
        for k, v in web_es.items():
            self.assertTrue(isinstance(v, str) and len(v.strip()) > 0, f"Empty es-ES translation for {k}")

        i18n_ts = (REPO_ROOT / "app/clients/web/src/i18n/index.ts").read_text(encoding="utf-8")
        self.assertIn("Intl.NumberFormat", i18n_ts)
        self.assertIn("Intl.DateTimeFormat", i18n_ts)
        self.assertIn("1.4", i18n_ts, "Expected +40% text expansion guard in web i18n/index.ts")

        # Desktop i18n
        desk_en = json.loads((REPO_ROOT / "app/clients/desktop/src/i18n/en-US.json").read_text(encoding="utf-8"))
        desk_es = json.loads((REPO_ROOT / "app/clients/desktop/src/i18n/es-ES.json").read_text(encoding="utf-8"))
        self.assertEqual(set(desk_en.keys()), set(desk_es.keys()), "Desktop i18n key mismatch")
        self.assertGreaterEqual(len(desk_en), 6)

        # Android strings.xml
        and_en_root = ET.parse(REPO_ROOT / "app/clients/mobile/android/src/main/res/values/strings.xml").getroot()
        and_es_root = ET.parse(REPO_ROOT / "app/clients/mobile/android/src/main/res/values-es/strings.xml").getroot()
        and_en_keys = {el.attrib["name"] for el in and_en_root.findall("string")}
        and_es_keys = {el.attrib["name"] for el in and_es_root.findall("string")}
        self.assertEqual(and_en_keys, and_es_keys, "Android strings.xml key mismatch")
        self.assertGreaterEqual(len(and_en_keys), 6)

        # iOS Localizable.strings
        ios_en = parse_ios_strings(
            (REPO_ROOT / "app/clients/mobile/ios/Resources/en.lproj/Localizable.strings").read_text(encoding="utf-8")
        )
        ios_es = parse_ios_strings(
            (REPO_ROOT / "app/clients/mobile/ios/Resources/es.lproj/Localizable.strings").read_text(encoding="utf-8")
        )
        self.assertEqual(set(ios_en.keys()), set(ios_es.keys()), "iOS Localizable.strings key mismatch")
        self.assertGreaterEqual(len(ios_en), 6)

    def test_06_desktop_and_mobile_contracts(self) -> None:
        main_ts = (REPO_ROOT / "app/clients/desktop/electron/main.ts").read_text(encoding="utf-8")
        preload_ts = (REPO_ROOT / "app/clients/desktop/electron/preload.ts").read_text(encoding="utf-8")
        fallback_ts = (REPO_ROOT / "app/clients/desktop/src/workspace_fallback.ts").read_text(encoding="utf-8")
        lib_rs = (REPO_ROOT / "app/clients/desktop/rust-core/src/lib.rs").read_text(encoding="utf-8")

        self.assertIn("contextIsolation: true", main_ts)
        self.assertIn("nodeIntegration: false", main_ts)
        self.assertIn("updates.example.com", main_ts)
        self.assertIn("grpc.example.com", preload_ts)
        self.assertIn("10.16.200.0/24", fallback_ts)
        self.assertIn("readOnly", fallback_ts)
        self.assertIn("Ed25519", lib_rs)

        kt = (REPO_ROOT / "app/clients/mobile/android/src/main/kotlin/com/example/omnichannel/TradingScreen.kt").read_text(
            encoding="utf-8"
        )
        swift = (REPO_ROOT / "app/clients/mobile/ios/Sources/OmnichannelTrading/TradingView.swift").read_text(
            encoding="utf-8"
        )
        for src in (kt, swift):
            self.assertIn("ResumeFromSeq", src)
            self.assertIn("AppCheck", src)
            self.assertIn("503", src)
            self.assertIn("ACME", src)

    def test_07_live_npm_test_in_web_and_desktop(self) -> None:
        npm_bin = shutil.which("npm")
        self.assertIsNotNone(npm_bin, "npm executable must be available in PATH")
        for pkg_dir in ("app/clients/web", "app/clients/desktop"):
            proc = subprocess.run(
                [npm_bin, "--prefix", str(REPO_ROOT / pkg_dir), "test"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"npm test failed in {pkg_dir} (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}",
            )

    def test_08_mobile_build_manifests_android_gradle_and_ios_spm(self) -> None:
        settings_kts = (REPO_ROOT / "app/clients/mobile/android/settings.gradle.kts").read_text(encoding="utf-8")
        build_kts = (REPO_ROOT / "app/clients/mobile/android/build.gradle.kts").read_text(encoding="utf-8")
        pkg_swift = (REPO_ROOT / "app/clients/mobile/ios/Package.swift").read_text(encoding="utf-8")

        for label, text in (
            ("settings.gradle.kts", settings_kts),
            ("build.gradle.kts", build_kts),
            ("Package.swift", pkg_swift),
        ):
            for forbidden in ("YOUR_", "CHANGEME", "REPLACE_ME", "TO" + "DO:", "FIX" + "ME:"):
                self.assertNotIn(forbidden, text, f"Forbidden placeholder {forbidden!r} in {label}")

        # Android Gradle Kotlin DSL manifest checks
        self.assertIn('rootProject.name = "omnichannel-trading-android"', settings_kts)
        self.assertIn("RepositoriesMode.FAIL_ON_PROJECT_REPOS", settings_kts)
        self.assertIn("google()", settings_kts)
        self.assertIn("mavenCentral()", settings_kts)

        self.assertIn('namespace = "com.example.omnichannel"', build_kts)
        self.assertIn("compileSdk = 35", build_kts)
        self.assertIn("minSdk = 26", build_kts)
        self.assertIn("targetSdk = 35", build_kts)
        self.assertIn("compose = true", build_kts)
        self.assertIn('kotlin.srcDirs("src/main/kotlin")', build_kts)
        self.assertIn('res.srcDirs("src/main/res")', build_kts)
        self.assertTrue((REPO_ROOT / "app/clients/mobile/android/src/main/kotlin/com/example/omnichannel/TradingScreen.kt").is_file())
        self.assertIn("androidx.compose.material3:material3", build_kts)
        self.assertIn("androidx.compose.ui:ui-semantics", build_kts)
        self.assertIn("com.google.firebase:firebase-appcheck-playintegrity", build_kts)

        # iOS Swift Package Manager manifest checks
        self.assertTrue(pkg_swift.startswith("// swift-tools-version: 5.10"))
        self.assertIn('name: "OmnichannelTrading"', pkg_swift)
        self.assertIn(".iOS(.v17)", pkg_swift)
        self.assertIn('path: "Sources/OmnichannelTrading"', pkg_swift)
        self.assertTrue((REPO_ROOT / "app/clients/mobile/ios/Sources/OmnichannelTrading/TradingView.swift").is_file())


if __name__ == "__main__":
    unittest.main()
