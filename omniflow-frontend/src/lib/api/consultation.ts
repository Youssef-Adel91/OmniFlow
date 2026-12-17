/**
 * lib/api/consultation.ts — Signature Ahmed consultation pack, staff only (backend: routers/consultation.py, `/admin/consultation/{tenant_id}`; 404 for everybody else)
 */
import { apiClient } from "@/lib/api/client";

export type ReplyStage = "first_contact" | "answer";
export type ReplyStatus = "draft" | "approved" | "retired";
export interface ConsultationSettings {
  handoff_destination: string; handoff_channel: "" | "email"; handoff_email: string; client_channel: string; voice_sample_url: string; voice_consent_note: string;
  style_source_note: string; style_approved_at: string | null; style_approved_by: string | null;
}
export interface ConsultationOverview {
  settings: ConsultationSettings; handoff_destination_confirmed: boolean; style_approved: boolean;
  waiting_for_client: { handoff_destination: boolean; voice_sample_and_consent: boolean; client_channel: boolean; approved_replies_bank: boolean };
}
export interface ApprovedReply {
  reply_id: string; reply_key: string; version: number; topic: string; stage: ReplyStage; title: string; text_ar: string; professional_name: string | null;
  status: ReplyStatus; approved_at: string | null; approved_by: string | null; notes: string | null;
}
export interface ReplyDraft { topic: string; stage: ReplyStage; title: string; text_ar: string; professional_name?: string | null }
export interface Reference { reference_id: string; bank_name: string; insurer_name: string; document_type: string; information_source: string; verified_at: string; added_by: string }
export type ReferenceDraft = Omit<Reference, "reference_id" | "added_by">;
export interface Lesson {
  lesson_id: string; conversation_id: string; status: "pending" | "approved" | "rejected"; human_reply: string | null; created_at: string;
  package: { summary: string; questions: { q: string; a: string }[]; reason: "medical" | "policy" | "new_case" | "unsettled"; attachments: string[] };
}

export const REASON_LABEL: Record<Lesson["package"]["reason"], string> = { medical: "طبي", policy: "وثيقة تأمين", new_case: "حالة جديدة أو معقدة", unsettled: "لا يحسمه المرجع" };
export const WAITING_LABEL: Record<keyof ConsultationOverview["waiting_for_client"], string> = {
  handoff_destination: "من يستقبل ملخص الحالة المحوّلة، وعلى أي قناة", voice_sample_and_consent: "عينة الصوت والموافقة على التسجيل",
  client_channel: "القناة التي يكتب عليها العملاء فعلًا", approved_replies_bank: "بنك الردود المعتمد الكامل (غير المثال الواحد)",
};

export function consultationErrorMessage(e: unknown, fallback = "تعذّر تنفيذ الطلب"): string {
  const d = (e as { response?: { data?: { detail?: { message?: string } | string } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  return d?.message ?? fallback;
}

const base = (tenantId: string) => `/admin/consultation/${tenantId}`;
export async function fetchOverview(t: string): Promise<ConsultationOverview> { return (await apiClient.get<ConsultationOverview>(base(t))).data; }
export async function saveSettings(t: string, body: Partial<Omit<ConsultationSettings, "style_source_note" | "style_approved_at" | "style_approved_by">>): Promise<ConsultationSettings> { return (await apiClient.patch<ConsultationSettings>(`${base(t)}/settings`, body)).data; }
export async function approveStyle(t: string, note: string): Promise<ConsultationSettings> { return (await apiClient.post<ConsultationSettings>(`${base(t)}/style-approval`, { note })).data; }
export async function fetchReplies(t: string): Promise<ApprovedReply[]> { return (await apiClient.get<{ replies: ApprovedReply[] }>(`${base(t)}/replies`)).data.replies; }
export async function addReply(t: string, body: ReplyDraft): Promise<ApprovedReply> { return (await apiClient.post<ApprovedReply>(`${base(t)}/replies`, body)).data; }
export async function seedExample(t: string): Promise<ApprovedReply> { return (await apiClient.post<ApprovedReply>(`${base(t)}/replies/seed-example`)).data; }
export async function editReply(t: string, id: string, body: ReplyDraft): Promise<ApprovedReply> { return (await apiClient.put<ApprovedReply>(`${base(t)}/replies/${id}`, body)).data; }
export async function approveReply(t: string, id: string): Promise<ApprovedReply> { return (await apiClient.post<ApprovedReply>(`${base(t)}/replies/${id}/approve`)).data; }
export async function retireReply(t: string, id: string): Promise<ApprovedReply> { return (await apiClient.post<ApprovedReply>(`${base(t)}/replies/${id}/retire`)).data; }
export async function fetchReferences(t: string, q = ""): Promise<Reference[]> { return (await apiClient.get<{ references: Reference[] }>(`${base(t)}/references`, { params: { q } })).data.references; }
export async function addReference(t: string, body: ReferenceDraft): Promise<Reference> { return (await apiClient.post<Reference>(`${base(t)}/references`, body)).data; }
export async function removeReference(t: string, id: string): Promise<void> { await apiClient.delete(`${base(t)}/references/${id}`); }
export async function fetchLessons(t: string): Promise<Lesson[]> { return (await apiClient.get<{ lessons: Lesson[] }>(`${base(t)}/lessons`)).data.lessons; }
export async function approveLesson(t: string, id: string, body: ReplyDraft): Promise<void> { await apiClient.post(`${base(t)}/lessons/${id}/approve`, body); }
export async function rejectLesson(t: string, id: string): Promise<void> { await apiClient.post(`${base(t)}/lessons/${id}/reject`); }
