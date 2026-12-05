import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_ROOT = path.resolve(__dirname, "..");

function linearizeChannel(c8Bit) {
  const c = c8Bit / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

function relativeLuminance(hex) {
  const clean = hex.replace("#", "");
  assert.equal(clean.length, 6, `Invalid hex color: ${hex}`);
  const r = linearizeChannel(Number.parseInt(clean.slice(0, 2), 16));
  const g = linearizeChannel(Number.parseInt(clean.slice(2, 4), 16));
  const b = linearizeChannel(Number.parseInt(clean.slice(4, 6), 16));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fgHex, bgHex) {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function parseTokens(tsSource) {
  const tokens = {};
  for (const m of tsSource.matchAll(/(\w+)\s*:\s*"(#[0-9A-Fa-f]{6})"/g)) {
    tokens[m[1]] = m[2];
  }
  return tokens;
}

function auditComponentHtmlAndAria(source) {
  const violations = [];
  if (!source.includes("<main")) violations.push("missing-main-landmark");
  if (!source.includes("<nav")) violations.push("missing-nav-landmark");
  if (!source.includes("<button")) violations.push("missing-native-button");
  if (!source.includes("<label")) violations.push("missing-form-label");
  if (!source.includes('aria-live="assertive"')) violations.push("missing-assertive-live-region");
  if (/tabIndex\s*=\s*\{?\s*[1-9]\d*/.test(source)) violations.push("positive-tabindex-trap");
  return violations;
}

test("WCAG 2.2 AA sRGB contrast ratios pass (>=4.5 normal, >=3.0 UI/focus) and reject low contrast", () => {
  const tokensSource = fs.readFileSync(path.join(WEB_ROOT, "src/theme/tokens.ts"), "utf8");
  const tokens = parseTokens(tokensSource);

  const normalPairs = [
    ["textPrimary", "bgPrimary"],
    ["textPrimary", "bgSurface"],
    ["textSecondary", "bgPrimary"],
    ["textSecondary", "bgSurface"],
    ["haltText", "haltBg"],
    ["buyButtonText", "buyButtonBg"],
    ["sellButtonText", "sellButtonBg"],
  ];
  for (const [fg, bg] of normalPairs) {
    const ratio = contrastRatio(tokens[fg], tokens[bg]);
    assert.ok(ratio >= 4.5, `${fg}/${bg} contrast ${ratio.toFixed(2)} < 4.5`);
  }

  const uiPairs = [
    ["accentFocusRing", "bgPrimary"],
    ["accentFocusRing", "bgSurface"],
    ["accentPrimary", "bgPrimary"],
  ];
  for (const [fg, bg] of uiPairs) {
    const ratio = contrastRatio(tokens[fg], tokens[bg]);
    assert.ok(ratio >= 3.0, `${fg}/${bg} UI contrast ${ratio.toFixed(2)} < 3.0`);
  }

  // Negative assertion: low-contrast pair must fail
  assert.ok(contrastRatio("#767676", "#949494") < 4.5);
});

test("Semantic landmarks, ARIA live-region, keyboard navigation, and negative violation rejection", () => {
  const files = [
    "src/App.tsx",
    "src/components/RiskHaltBanner.tsx",
    "src/components/OrderTicket.tsx",
    "src/components/WorkspaceBar.tsx",
  ];
  const combined = files
    .map((f) => fs.readFileSync(path.join(WEB_ROOT, f), "utf8"))
    .join("\n");

  assert.deepEqual(auditComponentHtmlAndAria(combined), []);
  for (const key of ["Escape", "Enter", "ArrowRight", "ArrowLeft"]) {
    assert.ok(combined.includes(key), `Missing keyboard handler for ${key}`);
  }

  // Negative assertions: prove violation detector catches traps and missing ARIA
  const badFixture = '<div tabIndex={2}><span onClick={() => {}}>Go</span></div>';
  const badFindings = auditComponentHtmlAndAria(badFixture);
  assert.ok(badFindings.includes("positive-tabindex-trap"));
  assert.ok(badFindings.includes("missing-main-landmark"));
  assert.ok(badFindings.includes("missing-assertive-live-region"));
});

test("i18n bundle parity, Intl formatting, and +40% text-expansion resilience", () => {
  const en = JSON.parse(fs.readFileSync(path.join(WEB_ROOT, "src/i18n/en-US.json"), "utf8"));
  const es = JSON.parse(fs.readFileSync(path.join(WEB_ROOT, "src/i18n/es-ES.json"), "utf8"));

  assert.deepEqual(Object.keys(en).sort(), Object.keys(es).sort());
  for (const key of Object.keys(en)) {
    const maxLen = Math.ceil(en[key].length * 1.4) + 8;
    assert.ok(
      es[key].length <= maxLen,
      `Key ${key} es-ES (${es[key].length}) exceeds +40% budget (${maxLen})`
    );
  }

  // Live Node Intl formatting check
  const priceEn = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
  }).format(142.5);
  const priceEs = new Intl.NumberFormat("es-ES", {
    style: "currency",
    currency: "USD",
  }).format(142.5);
  assert.ok(priceEn.includes("142.50"));
  assert.ok(priceEs.includes("142,50"));

  const tsEn = new Intl.DateTimeFormat("en-US", {
    dateStyle: "short",
    timeStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(1733260800000));
  assert.ok(tsEn.length > 0);
});
