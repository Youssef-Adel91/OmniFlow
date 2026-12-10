/** "شخصية البوت": API client contract and the error-message helper (the Arabic refusal from the plan gate must reach the screen). */
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function load(rel, apiClient) {
  const code = ts.transpileModule(readFileSync(join(__dirname, "..", rel), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require: () => ({ apiClient }), Promise, Error, JSON, RegExp, String }); // eslint-disable-line
  return exports;
}
const calls = [];
const rec = (method) => async (url, body) => { calls.push([method, url, body]); return { data: { personas: [] } }; };
const api = load("src/lib/api/personas.ts", { get: rec("get"), put: rec("put"), post: rec("post"), patch: rec("patch") });

test("the persona endpoints are the documented ones", async () => {
  await api.fetchPersonas();
  await api.setCurrentPersona("abc");
  await api.setCurrentPersona(null);
  await api.previewPersona(null, "مرحبا");
  await api.staffConfirmConsent("p1", "موافقة موثقة");
  assert.deepEqual(calls.map((c) => [c[0], c[1]]), [["get", "/personas"], ["put", "/personas/current"], ["put", "/personas/current"], ["post", "/personas/preview"], ["post", "/admin/personas/p1/consent"]]);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[2][2])), { persona_id: null });          // null = back to the standard style
});

test("the plan-gate refusal text from the server is what the office sees", () => {
  const err = { response: { data: { detail: { code: "PERSONA_NOT_IN_PLAN", message: "هذه الشخصية غير متاحة في باقتك الحالية." } } } };
  assert.equal(api.personaErrorMessage(err), "هذه الشخصية غير متاحة في باقتك الحالية.");
  assert.equal(api.personaErrorMessage({}, "تعذّر"), "تعذّر");
});

test("tier labels cover the three plan tiers", () => {
  assert.deepEqual(Object.keys(JSON.parse(JSON.stringify(api.TIER_LABEL))).sort(), ["custom", "signature", "standard"]);
});
