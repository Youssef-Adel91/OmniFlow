/** Public-site helpers: origin comes from env, sitemap/robots, catalog maths, and a guard that the landing copy has no invented claims. */
const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function load(rel, deps = {}) {
  const source = readFileSync(join(__dirname, "../src", rel), "utf8");
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require: (m) => deps[m] ?? {}, process: { env: {} }, URL, Math, Number, Array, Object, String, JSON, Intl }); // eslint-disable-line
  return exports;
}

test("siteOrigin uses PUBLIC_BASE_URL, falls back to NEXT_PUBLIC_BASE_URL, never invents a domain", () => {
  const s = load("lib/public/site.ts");
  assert.equal(s.siteOrigin({ PUBLIC_BASE_URL: "https://app.example.com/some/path/" }), "https://app.example.com");
  assert.equal(s.siteOrigin({ NEXT_PUBLIC_BASE_URL: "https://x.test" }), "https://x.test");
  assert.equal(s.siteOrigin({}), "");
  assert.equal(s.siteOrigin({ PUBLIC_BASE_URL: "not a url" }), "");
  assert.equal(s.absoluteUrl("/ar/pricing", {}), "/ar/pricing");
  assert.equal(s.absoluteUrl("ar", { PUBLIC_BASE_URL: "https://x.test" }), "https://x.test/ar");
  assert.equal(s.asLocale("en"), "en");
  assert.equal(s.asLocale("fr"), "ar");
});

test("catalog maths: VAT on top, yearly saving", () => {
  const c = load("lib/public/catalog.ts", { "@/lib/api/client": { API_BASE_URL: "http://x" } });
  assert.equal(c.withVat(79900, 1500), 91885);
  assert.equal(c.sarWhole(79900), "799");
  assert.equal(c.sar(91885), "918.85");
  assert.equal(c.yearlySaving(100, 1000), 17);
  assert.equal(c.yearlySaving(0, 0), 0);
});

test("fallback catalog prices stay VAT-exclusive and yearly = 10x monthly", () => {
  const c = load("lib/public/catalog.ts", { "@/lib/api/client": { API_BASE_URL: "http://x" } });
  for (const p of c.FALLBACK_CATALOG.plans.filter((p) => !p.contact_sales)) assert.equal(p.yearly_halalas, p.monthly_halalas * 10, p.code);
});

test("public copy: no invented statistics or superlatives, mentions VAT and Meta fees, draft banner for legal pages", () => {
  const src = readFileSync(join(__dirname, "../src/lib/public/copy.ts"), "utf8");
  assert.doesNotMatch(src, /98٪|\+40|أول مساعد|الأفضل|#1|number one/i);
  assert.match(src, /ضريبة/);
  assert.match(src, /Meta/);
  assert.match(src, /مراجعة محامٍ/);
});

test("legal facts come from the environment, an unset value is a visible marker (never an invented name), a bad e-mail is refused", () => {
  const l = load("lib/public/legal.ts");
  const none = l.legalFacts({});
  assert.deepEqual(JSON.parse(JSON.stringify(none)), { email: "", entity: "", address: "", retention: "" });
  assert.equal(l.fillTokens("البريد: {{EMAIL}}", none, "ar"), "البريد: [غير مضبوط بعد: PUBLIC_CONTACT_EMAIL]");
  assert.equal(l.fillTokens("Mail: {{EMAIL}} / {{ENTITY}}", none, "en"), "Mail: [not configured yet: PUBLIC_CONTACT_EMAIL] / [not configured yet: PUBLIC_LEGAL_ENTITY_NAME]");
  const set = l.legalFacts({ PUBLIC_CONTACT_EMAIL: " privacy@example.test ", PUBLIC_LEGAL_ENTITY_NAME: "Example Co", PUBLIC_LEGAL_ADDRESS: "Somewhere", PUBLIC_RETENTION_PERIOD: "90 days" });
  assert.equal(l.fillTokens("{{EMAIL}}|{{ENTITY}}|{{ADDRESS}}|{{RETENTION}}", set, "en"), "privacy@example.test|Example Co|Somewhere|90 days");
  assert.equal(l.legalFacts({ PUBLIC_CONTACT_EMAIL: "not an email" }).email, "");
  assert.equal(l.legalFacts({ PUBLIC_CONTACT_EMAIL: "<script>@x.y" }).email, "");
  assert.deepEqual(JSON.parse(JSON.stringify(l.missingLegalVars(none))), ["PUBLIC_CONTACT_EMAIL", "PUBLIC_LEGAL_ENTITY_NAME", "PUBLIC_LEGAL_ADDRESS", "PUBLIC_RETENTION_PERIOD"]);
  const secs = l.resolveSections([{ h: "{{ENTITY}}", p: ["a {{EMAIL}}", "b"] }], set, "ar");
  assert.equal(secs[0].h, "Example Co");
  assert.equal(secs[0].p[0], "a privacy@example.test");
});

test("the legal pages cover what the platform collects, AI use, roles, retention, how to ask for deletion and the contact, in both languages, with no invented company data", () => {
  const src = readFileSync(join(__dirname, "../src/lib/public/copy.ts"), "utf8");
  const starts = (name) => [...src.matchAll(new RegExp("\n  " + name + ": \{\r?\n", "g"))].map((m) => m.index);      // object blocks only, not the type declaration
  const [p0, p1] = starts("privacy");
  const [t0, t1] = starts("terms");
  const ar = src.slice(p0, t0);
  const en = src.slice(p1, t1);
  for (const t of [/واتساب/, /فيسبوك/, /إنستجرام/, /التعليقات/, /الذكاء الاصطناعي/, /المتحكم/, /معالِج/, /مدة الاحتفاظ/, /\{\{EMAIL\}\}/, /\{\{RETENTION\}\}/]) assert.match(ar, t, String(t));
  for (const t of [/WhatsApp/, /Facebook/, /Instagram/, /[Cc]omments/, /[Aa]rtificial intelligence/, /controller/, /processor/, /Retention/, /\{\{EMAIL\}\}/, /\{\{RETENTION\}\}/]) assert.match(en, t, String(t));
  // contact details are placeholders only: no literal e-mail address, phone number or company name anywhere in the copy
  assert.doesNotMatch(src, /[\w.+-]+@[\w-]+\.[a-z]{2,}/i);
  assert.match(src, /partial:/);
});

test("the public legal pages exist, are not behind login and read their facts at request time", () => {
  for (const page of ["privacy", "terms", "data-deletion"]) {
    const src = readFileSync(join(__dirname, "../src/app/[locale]", page, "page.tsx"), "utf8");
    assert.match(src, /force-dynamic/, page);
    assert.match(src, /resolveSections\(c\.sections, legalFacts\(\), locale\)/, page);
  }
  const proxy = readFileSync(join(__dirname, "../src/proxy.ts"), "utf8");
  const matchers = [...proxy.matchAll(/createRouteMatcher\(\[([\s\S]*?)\]\)/g)].map((m) => m[1]).join(" ");     // only the route lists, not the comments
  assert.match(matchers, /dashboard/);
  assert.doesNotMatch(matchers, /privacy|terms|data-deletion/);
});
