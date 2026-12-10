/**
 * lib/public/legal.ts — the facts the legal pages need that only the owner knows (contact e-mail, legal entity, address, retention period).
 * They come from the environment at request time and are NEVER invented: an unset value shows a visible "not configured" marker on the page,
 * so a half-filled legal page cannot be mistaken for a finished one. No imports on purpose (unit-tested by transpiling this file alone).
 */

export type LegalLocale = "ar" | "en";

export interface LegalFacts { email: string; entity: string; address: string; retention: string }

const VARS = { email: "PUBLIC_CONTACT_EMAIL", entity: "PUBLIC_LEGAL_ENTITY_NAME", address: "PUBLIC_LEGAL_ADDRESS", retention: "PUBLIC_RETENTION_PERIOD" } as const;
export const LEGAL_ENV_VARS: string[] = Object.values(VARS);

export function legalFacts(env: Record<string, string | undefined> = process.env): LegalFacts {
  const get = (k: string) => (env[k] ?? "").trim();
  // A mailbox is accepted only in a plain, safe shape (it is rendered on a public page and as a mailto: link).
  const email = /^[^\s@<>"']+@[^\s@<>"']+\.[^\s@<>"']+$/.test(get(VARS.email)) ? get(VARS.email) : "";
  return { email, entity: get(VARS.entity), address: get(VARS.address), retention: get(VARS.retention) };
}

const TOKENS: Record<string, keyof LegalFacts> = { "{{EMAIL}}": "email", "{{ENTITY}}": "entity", "{{ADDRESS}}": "address", "{{RETENTION}}": "retention" };
const NAMES: Record<keyof LegalFacts, string> = { email: VARS.email, entity: VARS.entity, address: VARS.address, retention: VARS.retention };

/** The marker shown instead of a missing value. */
export function missingMarker(field: keyof LegalFacts, locale: LegalLocale): string {
  return locale === "ar" ? `[غير مضبوط بعد: ${NAMES[field]}]` : `[not configured yet: ${NAMES[field]}]`;
}

export function fillTokens(text: string, facts: LegalFacts, locale: LegalLocale): string {
  let out = text;
  for (const [token, field] of Object.entries(TOKENS)) out = out.split(token).join(facts[field] || missingMarker(field, locale));
  return out;
}

export function resolveSections<T extends { h: string; p: string[] }>(sections: T[], facts: LegalFacts, locale: LegalLocale): T[] {
  return sections.map((s) => ({ ...s, h: fillTokens(s.h, facts, locale), p: s.p.map((t) => fillTokens(t, facts, locale)) }));
}

/** Names of the variables that are still empty (for a startup/CI warning or a checklist). */
export function missingLegalVars(facts: LegalFacts): string[] {
  return (Object.keys(NAMES) as (keyof LegalFacts)[]).filter((k) => !facts[k]).map((k) => NAMES[k]);
}
