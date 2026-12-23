import { apiClient } from "@/lib/api/client";

export interface ReadinessItem {
  key: string; status: "ok" | "missing"; hard: boolean;
  title_ar: string; title_en: string; detail_ar: string; detail_en: string; fix_url: string;
}
export interface ReadinessReport {
  items: ReadinessItem[]; ready: boolean; missing_hard: string[]; done: number; total: number;
  activated_at: string | null; gate_enforced: boolean; legal_version: string;
}

export const fetchReadiness = async (): Promise<ReadinessReport> => (await apiClient.get<ReadinessReport>("/readiness")).data;
export const acceptLegal = async () => (await apiClient.post("/readiness/accept-legal")).data;
export const activateBot = async () => (await apiClient.post("/readiness/activate")).data;
export const deactivateBot = async () => (await apiClient.post("/readiness/deactivate")).data;

export type Lang = "ar" | "en";

/** Pure view-model helpers (unit-tested). */
export const itemTitle = (i: ReadinessItem, lang: Lang) => (lang === "en" ? i.title_en : i.title_ar);
export const itemDetail = (i: ReadinessItem, lang: Lang) => (lang === "en" ? i.detail_en : i.detail_ar);
export const hardMissing = (r: ReadinessReport) => r.items.filter((i) => i.hard && i.status !== "ok");
export const progressPercent = (r: ReadinessReport) => (r.total ? Math.round((r.done / r.total) * 100) : 0);
/** fix links are server paths like /settings#hours: prefix the locale; anything not starting with a single slash is refused. */
export function fixHref(url: string, locale: string): string {
  return /^\/[a-z]/.test(url) ? `/${locale}${url}` : `/${locale}/settings`;
}
export function activateState(r: ReadinessReport): "live" | "ready" | "blocked" {
  if (r.activated_at) return "live";
  return r.ready ? "ready" : "blocked";
}
