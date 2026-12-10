/**
 * lib/api/personas.ts — "شخصية البوت" client (backend: routers/personas.py)
 *
 *   GET   /personas                        personas the office can see, locked/unlocked by plan, current choice
 *   PUT   /personas/current                choose (admin); refused with an Arabic message when the plan / consent does not allow it
 *   POST  /personas/preview                a short trial reply in a persona's style
 *   POST  /personas/custom · PATCH /personas/custom/{id}
 *   GET   /admin/personas · PATCH /admin/personas/{id} · POST /admin/personas/{id}/consent|revoke-consent    staff only (404 for everybody else)
 */
import { apiClient } from "@/lib/api/client";

export type PlanPersonaTier = "standard" | "signature" | "custom";
export interface PersonaCard {
  persona_id: string; key: string; kind: "signature" | "custom"; display_name: string; locked: boolean; required_plan_tier: PlanPersonaTier;
  needs_consent: boolean; consent_confirmed: boolean; selected: boolean;
}
export interface PersonaOverview {
  plan_persona_tier: PlanPersonaTier; max_personas: number; owned_personas: number; can_create: boolean; current_persona_id: string | null; personas: PersonaCard[];
}
export interface PersonaExample { customer: string; reply: string }
export interface StaffPersona {
  persona_id: string; key: string; kind: "signature" | "custom"; display_name: string; style_guide: string; few_shot_examples: PersonaExample[]; owner_tenant_id: string | null;
  owner_name?: string | null; is_active: boolean; consent_confirmed_at: string | null; consent_note: string | null; consent_confirmed_by: string | null;
}

export const TIER_LABEL: Record<PlanPersonaTier, string> = { standard: "الأسلوب القياسي", signature: "صوت أحمد الصائغ", custom: "شخصية مخصصة" };

export function personaErrorMessage(e: unknown, fallback = "تعذّر تنفيذ الطلب"): string {
  const d = (e as { response?: { data?: { detail?: { message?: string } | string } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  return d?.message ?? fallback;
}

export async function fetchPersonas(): Promise<PersonaOverview> { return (await apiClient.get<PersonaOverview>("/personas")).data; }
export async function setCurrentPersona(persona_id: string | null): Promise<PersonaOverview> { return (await apiClient.put<PersonaOverview>("/personas/current", { persona_id })).data; }
export async function previewPersona(persona_id: string | null, message: string): Promise<{ reply: string }> { return (await apiClient.post<{ reply: string }>("/personas/preview", { persona_id, message })).data; }
export async function createCustomPersona(body: { key: string; display_name: string; style_guide: string; few_shot_examples?: PersonaExample[] }) { return (await apiClient.post("/personas/custom", body)).data; }
export async function fetchStaffPersonas(): Promise<StaffPersona[]> { return (await apiClient.get<{ personas: StaffPersona[] }>("/admin/personas")).data.personas; }
export async function staffEditPersona(id: string, body: { display_name?: string; style_guide?: string; few_shot_examples?: PersonaExample[]; is_active?: boolean }): Promise<StaffPersona> { return (await apiClient.patch<StaffPersona>(`/admin/personas/${id}`, body)).data; }
export async function staffConfirmConsent(id: string, note: string): Promise<StaffPersona> { return (await apiClient.post<StaffPersona>(`/admin/personas/${id}/consent`, { note })).data; }
export async function staffRevokeConsent(id: string, note: string): Promise<StaffPersona> { return (await apiClient.post<StaffPersona>(`/admin/personas/${id}/revoke-consent`, { note })).data; }
