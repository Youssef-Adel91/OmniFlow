const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const ts = require("typescript");

function load() {
  const src = readFileSync(join(__dirname, "../src/lib/api/billing.ts"), "utf8");
  const code = ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {};
  new Function("exports", "require", code)(exports, () => ({ apiClient: {} }));
  return exports;
}

test("voice allowance and spend ceiling are formatted in both languages", () => {
  const m = load();
  assert.equal(m.formatQuotaValue(1800, "seconds", "en"), "30 min");
  assert.equal(m.formatQuotaValue(1800, "seconds", "ar"), "30 دقيقة");
  assert.equal(m.formatQuotaValue(2000, "halalas", "en"), "SAR 20.00");
  assert.equal(m.formatQuotaValue(2000, "halalas", "ar"), "20.00 ر.س");
  assert.equal(m.formatQuotaValue(1500, undefined, "en"), "1,500");
});

test("quotaLine shows what is left, never negative", () => {
  const m = load();
  const r = { used: 600, limit: 1800, unit: "seconds", label_ar: "x", over: false };
  assert.equal(m.quotaLine(r, "en"), "Remaining: 20 min of 30 min");
  assert.match(m.quotaLine({ ...r, used: 5000 }, "ar"), /المتبقي: 0 دقيقة/);
});
