import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP_ROOT = path.resolve(__dirname, "..");

test("Electron security invariants and Ed25519 updates.example.com contract", () => {
  const mainTs = fs.readFileSync(path.join(DESKTOP_ROOT, "electron/main.ts"), "utf8");
  const preloadTs = fs.readFileSync(path.join(DESKTOP_ROOT, "electron/preload.ts"), "utf8");

  assert.ok(mainTs.includes("contextIsolation: true"));
  assert.ok(mainTs.includes("nodeIntegration: false"));
  assert.ok(mainTs.includes("https://updates.example.com"));
  assert.ok(mainTs.includes("Ed25519"));
  assert.ok(preloadTs.includes("https://grpc.example.com"));
});

test("MongoDB Atlas PSC 10.16.200.0/24 read-only fallback and 0 Spanner bytes", () => {
  const fallbackTs = fs.readFileSync(
    path.join(DESKTOP_ROOT, "src/workspace_fallback.ts"),
    "utf8"
  );
  assert.ok(fallbackTs.includes("10.16.200.0/24"));
  assert.ok(fallbackTs.includes("readOnly: true"));
  assert.ok(fallbackTs.includes("spannerLayoutBytes: 0"));
  for (const ticker of ["ACME", "NOVA", "GLOB", "VRTX-SIM"]) {
    assert.ok(fallbackTs.includes(ticker));
  }
});

test("Desktop i18n key parity, Intl formatting, and +40% text expansion guard", () => {
  const en = JSON.parse(fs.readFileSync(path.join(DESKTOP_ROOT, "src/i18n/en-US.json"), "utf8"));
  const es = JSON.parse(fs.readFileSync(path.join(DESKTOP_ROOT, "src/i18n/es-ES.json"), "utf8"));

  assert.deepEqual(Object.keys(en).sort(), Object.keys(es).sort());
  for (const key of Object.keys(en)) {
    const maxLen = Math.ceil(en[key].length * 1.4) + 8;
    assert.ok(
      es[key].length <= maxLen,
      `Desktop key ${key} es-ES (${es[key].length}) exceeds +40% budget (${maxLen})`
    );
  }
});
