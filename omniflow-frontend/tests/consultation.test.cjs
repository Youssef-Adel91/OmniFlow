/** Consultation pack staff client: the endpoints are the documented ones and the server's Arabic refusal reaches the screen. */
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
const rec = (method) => async (url, a, b) => { calls.push([method, url]); return { data: { replies: [], references: [], lessons: [] } }; };
const api = load("src/lib/api/consultation.ts", { get: rec("get"), put: rec("put"), post: rec("post"), patch: rec("patch"), delete: rec("delete") });

test("the staff endpoints are the documented ones", async () => {
  const t = "t1";
  await api.fetchOverview(t); await api.saveSettings(t, {}); await api.approveStyle(t, "ملاحظة"); await api.fetchReplies(t); await api.addReply(t, {});
  await api.seedExample(t); await api.editReply(t, "r", {}); await api.approveReply(t, "r"); await api.retireReply(t, "r");
  await api.fetchReferences(t); await api.addReference(t, {}); await api.removeReference(t, "x"); await api.fetchLessons(t); await api.approveLesson(t, "l", {}); await api.rejectLesson(t, "l");
  const b = "/admin/consultation/t1";
  assert.deepEqual(calls, [["get", b], ["patch", `${b}/settings`], ["post", `${b}/style-approval`], ["get", `${b}/replies`], ["post", `${b}/replies`], ["post", `${b}/replies/seed-example`],
    ["put", `${b}/replies/r`], ["post", `${b}/replies/r/approve`], ["post", `${b}/replies/r/retire`], ["get", `${b}/references`], ["post", `${b}/references`], ["delete", `${b}/references/x`],
    ["get", `${b}/lessons`], ["post", `${b}/lessons/l/approve`], ["post", `${b}/lessons/l/reject`]]);
});

test("every unknown of the client document has a label, and errors show the server message", () => {
  assert.deepEqual(Object.keys(api.WAITING_LABEL).sort(), ["approved_replies_bank", "client_channel", "handoff_destination", "voice_sample_and_consent"]);
  assert.equal(api.consultationErrorMessage({ response: { data: { detail: { message: "لا يوجد رد معتمد." } } } }), "لا يوجد رد معتمد.");
  assert.equal(api.consultationErrorMessage({}), "تعذّر تنفيذ الطلب");
});
