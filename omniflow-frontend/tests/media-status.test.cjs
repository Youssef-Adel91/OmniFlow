/** The pure helpers behind the "Voice notes & images" settings card: every reason has Arabic and English text, and the usage bar clamps. */
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const ts = require("typescript");

function load() {
  const source = readFileSync(join(__dirname, "../src/lib/mediaStatus.ts"), "utf8");
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {};
  new Function("exports", "require", code)(exports, () => ({}));
  return exports;
}

test("every reason has non-empty Arabic and English text for voice and image", () => {
  const m = load();
  for (const reason of ["ok", "flag_off", "no_key", "no_model", "office_off"]) {
    for (const kind of ["voice", "image"]) {
      for (const lang of ["ar", "en"]) assert.ok(m.mediaReasonText(reason, kind, lang).length > 10, `${reason}/${kind}/${lang}`);
    }
  }
  assert.match(m.mediaReasonText("flag_off", "voice", "ar"), /نصًا/);
  assert.match(m.mediaReasonText("no_key", "voice", "en"), /key/);
  assert.match(m.mediaReasonText("ok", "image", "en"), /never identifies people/);
});

test("an unknown reason falls back to the safest text instead of crashing", () => {
  assert.match(load().mediaReasonText("weird", "voice", "en"), /key/);
});

test("usage percent clamps to 0..100 and a zero cap reads as full", () => {
  const m = load();
  assert.equal(m.usagePercent(0, 3600), 0);
  assert.equal(m.usagePercent(1800, 3600), 50);
  assert.equal(m.usagePercent(9999, 3600), 100);
  assert.equal(m.usagePercent(5, 0), 100);
  assert.equal(m.usagePercent(-3, 10), 0);
});
