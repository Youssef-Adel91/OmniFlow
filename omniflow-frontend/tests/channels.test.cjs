/** "ربط القنوات": API client contract, which buttons each card state shows, the Facebook fallback, and a guard that no technical word reaches an office. */
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

const src = (rel) => readFileSync(join(__dirname, "..", rel), "utf8");
function load(rel, apiClient = {}) {
  const code = ts.transpileModule(src(rel), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require: () => ({ apiClient }), Promise, Error, JSON, RegExp, String }); // eslint-disable-line
  return exports;
}
const copy = load("src/lib/channelsCopy.ts");

const card = (channel, state, self_service = false) => ({ channel, state, self_service });
const plain = (o) => JSON.parse(JSON.stringify(o));

test("connected card: only the test button (and 'فصل' for Instagram/Messenger in settings)", () => {
  assert.deepEqual(plain(copy.cardActions(card("whatsapp", "connected"))), { connect: null, request: null, cancel: false, test: true, disconnect: false });
  assert.equal(copy.cardActions(card("messenger", "connected"), "settings").disconnect, true);
  assert.equal(copy.cardActions(card("messenger", "connected"), "onboarding").disconnect, false);
});

test("not connected without self-service: 'اطلب الربط' is the main button", () => {
  for (const ch of ["whatsapp", "instagram", "messenger"]) {
    assert.deepEqual(plain(copy.cardActions(card(ch, "not_connected", false))), { connect: null, request: "primary", cancel: false, test: false, disconnect: false });
  }
});

test("not connected with self-service: automatic button + a small 'محتاج مساعدة' request link", () => {
  assert.deepEqual(plain(copy.cardActions(card("whatsapp", "not_connected", true))), { connect: "whatsapp", request: "link", cancel: false, test: false, disconnect: false });
  assert.equal(copy.cardActions(card("instagram", "not_connected", true)).connect, "facebook");
  assert.equal(copy.cardActions(card("messenger", "needs_renewal", true)).connect, "facebook");
});

test("pending card: cancel only, never a second request", () => {
  assert.deepEqual(plain(copy.cardActions(card("whatsapp", "pending", true))), { connect: null, request: null, cancel: true, test: false, disconnect: false });
});

test("every state has an Arabic label; the four required states exist", () => {
  assert.deepEqual(plain(Object.keys(copy.STATE_COPY).sort()), ["connected", "needs_renewal", "not_connected", "pending"]);
  assert.equal(copy.STATE_COPY.needs_renewal.label, "الربط محتاج تجديد");
  assert.equal(copy.STATE_COPY.pending.label, "طلبك قيد التنفيذ");
});

test("each channel has its own 'قبل ما تبدأ جهّز' list", () => {
  for (const ch of ["whatsapp", "instagram", "messenger"]) assert.ok(copy.PREREQS[ch].length >= 3, ch);
  assert.match(copy.PREREQS.instagram.join(" "), /احترافي/);
});

test("Facebook popup: success, page choice, cancel", () => {
  assert.match(copy.facebookOutcome({ status: "success", page_name: "مكتبي", instagram_username: "shop" }).message, /مكتبي.*@shop/);
  assert.equal(copy.facebookOutcome({ status: "needs_selection" }).kind, "pick");
  assert.equal(copy.facebookOutcome({ status: "cancelled" }).kind, "none");
});

test("Facebook permission refusal falls back to 'اطلب الربط' with the 'قريب' message instead of a dead end", () => {
  const out = copy.facebookOutcome({ status: "error", message: "(#200) Requires pages_messaging permission", reason: "permissions" });
  assert.equal(out.kind, "fallback");
  assert.match(out.message, /الربط الذاتي هيتاح قريب/);
});

test("Facebook: person pressed cancel, or an English/unknown error → plain Arabic", () => {
  assert.equal(copy.facebookOutcome({ status: "error", message: "access_denied", reason: "denied" }).message, copy.COPY.denied);
  assert.equal(copy.facebookOutcome({ status: "error", message: "Missing code/state from Meta's redirect.", reason: "other" }).message, copy.COPY.genericFail);
  assert.equal(copy.facebookOutcome({ status: "error", message: "تعذّر الاتصال بخوادم ميتا. حاول مرة أخرى.", reason: "other" }).message, "تعذّر الاتصال بخوادم ميتا. حاول مرة أخرى.");
});

test("help page content: three guides with steps, a FAQ, and the 'اطلب الربط' escape hatch", () => {
  assert.deepEqual(plain(copy.HELP_GUIDES.map((g) => g.id)), ["whatsapp", "instagram", "messenger"]);
  for (const g of copy.HELP_GUIDES) assert.ok(g.steps.length >= 4, g.id);
  assert.ok(copy.HELP_FAQ.length >= 5);
  assert.match(copy.HELP_GUIDES[0].steps.join(" "), /اطلب الربط/);
});

// ── API client ───────────────────────────────────────────────────────────────
test("client calls the documented endpoints", async () => {
  const calls = [];
  const api = { get: async (u, o) => { calls.push(["get", u, o]); return { data: { ok: 1 } }; }, post: async (u, b) => { calls.push(["post", u, b]); return { data: { ok: 2 } }; } };
  const ch = load("src/lib/api/channels.ts", api);
  await ch.fetchChannelsOverview();
  await ch.createConnectionRequest({ channel: "whatsapp", contact_phone: "+966500000000", display_name: "x", preferred_time: "y" });
  await ch.cancelConnectionRequest("abc");
  await ch.fetchStaffChannelRequests("all");
  await ch.staffConnectWhatsapp("r1", { phone_number_id: "1", waba_id: "2", access_token: "  " });
  await ch.staffCloseRequest("r1", { status: "rejected" });
  assert.deepEqual(plain(calls.map((c) => [c[0], c[1]])), [
    ["get", "/channels/overview"], ["post", "/channels/connection-requests"], ["post", "/channels/connection-requests/abc/cancel"],
    ["get", "/admin/channel-requests"], ["post", "/admin/channel-requests/r1/connect-whatsapp"], ["post", "/admin/channel-requests/r1/close"],
  ]);
  assert.deepEqual(plain(calls[3][2]), { params: { status: "all" } });
  assert.equal(calls[4][2].access_token, undefined, "blank token is not sent (the server then uses our own token for our numbers)");
});

test("channelErrorMessage reads {code,message}, strings and validation lists", () => {
  const { channelErrorMessage } = load("src/lib/api/channels.ts");
  const mk = (detail) => ({ response: { data: { detail } } });
  assert.equal(channelErrorMessage(mk({ code: "X", message: "رمز الربط منتهي" })), "رمز الربط منتهي");
  assert.equal(channelErrorMessage(mk("نص")), "نص");
  assert.match(channelErrorMessage(mk([{ msg: "field required" }])), /راجع البيانات/);
  assert.equal(channelErrorMessage({}, "fallback"), "fallback");
});

// ── No technical words in what an office sees ────────────────────────────────
const BANNED = /Phone Number ID|Phone ID|WABA|Access Token|\bToken\b|\btoken\b|OAuth|توكن|رمز الوصول|Developer Mode|API Setup|Embedded Signup|Business Manager|System User/;
const stripComments = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:])\/\/.*$/gm, "$1");

test("office-facing files contain none of the banned technical terms", () => {
  const files = [
    "src/lib/channelsCopy.ts", "src/components/channels/ConnectChannels.tsx", "src/components/settings/ChannelsSection.tsx",
    "src/components/settings/WhatsappEmbeddedSignup.tsx", "src/components/settings/WhatsappTestMessage.tsx",
    "src/app/[locale]/onboarding/page.tsx", "src/app/[locale]/help/connect/page.tsx",
  ];
  for (const f of files) {
    const hit = stripComments(src(f)).match(BANNED);
    assert.equal(hit, null, `${f} shows "${hit && hit[0]}" to an office`);
  }
});

test("manual credential entry is gone from onboarding and settings", () => {
  for (const f of ["src/app/[locale]/onboarding/page.tsx", "src/components/settings/ChannelsSection.tsx"]) {
    const code = stripComments(src(f));
    assert.doesNotMatch(code, /meta_access_token|whatsapp_phone_number_id|whatsapp_waba_id|metaAccessToken|wabaId|phoneId/, f);
  }
});

test("onboarding channels step is skippable and uses the shared component", () => {
  const code = src("src/app/[locale]/onboarding/page.tsx");
  assert.match(code, /<ConnectChannels[^>]*variant="onboarding"/);
  assert.match(code, /تخطّي دلوقتي وكمّل/);
  assert.match(src("src/components/settings/ChannelsSection.tsx"), /<ConnectChannels[^>]*variant="settings"/);
});

test("the staff panel is the only place that takes the technical identifiers, and /admin is login-protected", () => {
  const admin = src("src/app/[locale]/(dashboard)/admin/channel-requests/page.tsx");
  assert.match(admin, /Phone Number ID/);
  assert.match(admin, /اختبار وربط/);
  assert.match(src("src/proxy.ts"), /\/admin\(\.\*\)/);
  assert.match(src("src/lib/public/site.ts"), /"admin"/);
});

// ── Telegram ─────────────────────────────────────────────────────────────────
test("Telegram card: bot-token form when not connected / needs renewal, 'فصل' in settings when connected", () => {
  assert.equal(copy.cardActions(card("telegram", "not_connected")).connect, "telegram");
  assert.equal(copy.cardActions(card("telegram", "needs_renewal")).connect, "telegram");
  assert.equal(copy.cardActions(card("telegram", "connected"), "settings").disconnect, true);
  assert.equal(copy.cardActions(card("telegram", "pending")).cancel, true);
  assert.ok(copy.CHANNEL_ORDER.includes("telegram") && copy.PREREQS.telegram.length >= 3);
});

test("Telegram client calls the documented endpoints", async () => {
  const calls = [];
  const api = { get: async () => ({ data: {} }), post: async (u, b) => { calls.push(["post", u, b]); return { data: {} }; }, delete: async (u) => { calls.push(["delete", u]); return { data: {} }; } };
  const ch = load("src/lib/api/channels.ts", api);
  await ch.connectTelegram("  abc  ");
  await ch.checkTelegram();
  await ch.disconnectTelegram();
  await ch.staffConnectTelegram("r1", " xyz ");
  assert.deepEqual(plain(calls.map((c) => [c[0], c[1]])), [
    ["post", "/channels/telegram/connect"], ["post", "/channels/telegram/check"], ["delete", "/channels/telegram"], ["post", "/admin/channel-requests/r1/connect-telegram"],
  ]);
  assert.equal(calls[0][2].bot_token, "abc");
  assert.equal(calls[3][2].bot_token, "xyz");
});

// ── YouTube ──────────────────────────────────────────────────────────────────
test("YouTube card: Google sign-in when available, nothing to press when not configured, disconnect also when renewal is needed", () => {
  assert.equal(copy.cardActions(card("youtube", "not_connected", true)).connect, "youtube");
  assert.equal(copy.cardActions(card("youtube", "needs_renewal", true)).connect, "youtube");
  assert.deepEqual(plain(copy.cardActions(card("youtube", "not_connected", false))), { connect: null, request: null, cancel: false, test: false, disconnect: false });
  assert.equal(copy.cardActions(card("youtube", "connected", true), "settings").disconnect, true);
  assert.equal(copy.cardActions(card("youtube", "needs_renewal", true), "settings").disconnect, true);
  assert.equal(copy.cardActions(card("youtube", "connected", true), "onboarding").disconnect, false);
  assert.ok(copy.CHANNEL_ORDER.includes("youtube"));
});

test("YouTube copy exists for all four states in Arabic and English, and has no technical word", () => {
  for (const lang of ["ar", "en"]) {
    const t = copy.YOUTUBE_COPY[lang];
    for (const s of ["connected", "not_connected", "needs_renewal", "pending"]) assert.ok(t.states[s].length > 5, `${lang}/${s}`);
    assert.ok(t.prereqs.length >= 3);
    const all = JSON.stringify(t);
    assert.doesNotMatch(all, /\b(API|OAuth|token|refresh|quota|scope|client id)\b/i, lang);
    assert.doesNotMatch(all, /توكن|كوتا/, lang);
  }
  assert.equal(copy.youtubeOutcome(null, "ar"), null);
  assert.equal(copy.youtubeOutcome("connected", "en").ok, true);
  assert.equal(copy.youtubeOutcome("error_whatever", "ar").ok, false);
});

test("YouTube client calls the documented endpoints", async () => {
  const calls = [];
  const ch = load("src/lib/api/channels.ts", {
    post: async (u) => { calls.push(["post", u]); return { data: { authorize_url: "https://accounts.google.com/x" } }; },
    delete: async (u) => { calls.push(["delete", u]); return { data: { disconnected: true } }; },
  });
  assert.equal((await ch.startYoutubeConnect()).authorize_url, "https://accounts.google.com/x");
  await ch.disconnectYoutube();
  assert.deepEqual(plain(calls), [["post", "/channels/youtube/start"], ["delete", "/channels/youtube"]]);
});
