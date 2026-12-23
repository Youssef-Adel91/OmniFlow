/** Readiness page view-model helpers: titles in both languages, hard-missing list, progress, safe fix links, activate state. */
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const ts = require("typescript");

function load() {
  const src = readFileSync(join(__dirname, "../src/lib/api/readiness.ts"), "utf8");
  const code = ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {};
  new Function("exports", "require", code)(exports, () => ({ apiClient: {} }));
  return exports;
}
const item = (key, status, hard = true) => ({ key, status, hard, title_ar: "ع", title_en: "en", detail_ar: "تفصيل", detail_en: "detail", fix_url: "/settings#hours" });
const rep = (items, extra = {}) => ({ items, ready: items.every((i) => !i.hard || i.status === "ok"), missing_hard: [], done: items.filter((i) => i.status === "ok").length, total: items.length, activated_at: null, gate_enforced: false, legal_version: "v", ...extra });

test("titles and details follow the language", () => {
  const m = load(); const i = item("a", "ok");
  assert.equal(m.itemTitle(i, "ar"), "ع"); assert.equal(m.itemTitle(i, "en"), "en");
  assert.equal(m.itemDetail(i, "ar"), "تفصيل"); assert.equal(m.itemDetail(i, "en"), "detail");
});

test("only hard items that are not ok count as missing; the soft one never blocks", () => {
  const m = load();
  const r = rep([item("a", "ok"), item("b", "missing"), item("c", "missing", false)]);
  assert.deepEqual(m.hardMissing(r).map((i) => i.key), ["b"]);
  assert.equal(m.progressPercent(r), 33);
  assert.equal(m.progressPercent(rep([])), 0);
});

test("activate state: blocked until ready, live once activated", () => {
  const m = load();
  assert.equal(m.activateState(rep([item("b", "missing")])), "blocked");
  assert.equal(m.activateState(rep([item("a", "ok")])), "ready");
  assert.equal(m.activateState(rep([item("b", "missing")], { activated_at: "2026-01-01" })), "live");
});

test("fix links get the locale prefix and anything odd falls back to settings", () => {
  const m = load();
  assert.equal(m.fixHref("/settings#hours", "ar"), "/ar/settings#hours");
  assert.equal(m.fixHref("https://evil.example", "en"), "/en/settings");
  assert.equal(m.fixHref("//evil.example", "en"), "/en/settings");
});
