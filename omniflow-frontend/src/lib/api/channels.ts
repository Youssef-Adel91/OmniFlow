/**
 * lib/api/channels.ts — "ربط القنوات" client (backend: routers/channel_connect.py)
 *
 *   GET  /channels/overview                          the three cards
 *   POST /channels/connection-requests               "اطلب الربط" (office admin)
 *   POST /channels/connection-requests/{id}/cancel
 *   GET  /admin/channel-requests?status=             staff only (404 for everybody else)
 *   POST /admin/channel-requests/{id}/connect-whatsapp
 *   POST /admin/channel-requests/{id}/connect-telegram
 *   POST /admin/channel-requests/{id}/close
 *   POST /channels/telegram/connect, DELETE /channels/telegram   (office admin, bot token from BotFather)
 *   POST /channels/youtube/start -> {authorize_url} (Google consent, full-page redirect), DELETE /channels/youtube
 *
 * Imports ONLY the shared client so the tests can load it on its own.
 */
import { apiClient } from "@/lib/api/client";

export type ChannelKey = "whatsapp" | "instagram" | "messenger" | "telegram" | "youtube";
export type CardState = "connected" | "not_connected" | "needs_renewal" | "pending";
export type RequestStatus = "pending" | "completed" | "rejected" | "cancelled";

export interface ChannelRequest {
  request_id: string; channel: ChannelKey; status: RequestStatus; contact_phone: string; display_name: string;
  preferred_time: string; notes: string | null; admin_note: string | null; created_at: string | null; completed_at: string | null;
}
export interface ChannelCard {
  channel: ChannelKey; label: string; state: CardState; name: string | null; self_service: boolean; hint: string | null; request: ChannelRequest | null;
}
/** TikTok / X / SMS cards: present only when the owner switched the channel on (or the office already has it linked). */
export interface CostCap { cap_halalas: number; spent_halalas: number; reached: boolean }
export type ExtraCard = Omit<ChannelCard, "channel"> & { channel: "tiktok" | "x" | "sms"; cost_cap?: CostCap; sender_id?: string; webhook_url?: string };
export interface ChannelsOverview { channels: (ChannelCard | ExtraCard)[]; any_connected: boolean; can_manage: boolean }

export interface NewConnectionRequest { channel: ChannelKey; contact_phone: string; display_name: string; preferred_time: string; notes?: string }

/** The first readable sentence of an API error (`detail` is a string, or {code, message}, or a list of validation items). */
export function channelErrorMessage(err: unknown, fallback = "حصلت مشكلة. حاول تاني."): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && "message" in detail) return String((detail as { message: unknown }).message);
  if (Array.isArray(detail) && detail[0]?.msg) return "راجع البيانات المكتوبة وحاول تاني.";
  return fallback;
}

export async function fetchChannelsOverview(): Promise<ChannelsOverview> {
  const { data } = await apiClient.get<ChannelsOverview>("/channels/overview");
  return data;
}
export async function createConnectionRequest(body: NewConnectionRequest): Promise<ChannelRequest> {
  const { data } = await apiClient.post<ChannelRequest>("/channels/connection-requests", body);
  return data;
}
export async function cancelConnectionRequest(requestId: string): Promise<ChannelRequest> {
  const { data } = await apiClient.post<ChannelRequest>(`/channels/connection-requests/${requestId}/cancel`);
  return data;
}

// ── Staff panel ──────────────────────────────────────────────────────────────
export interface StaffChannelRequest extends ChannelRequest {
  tenant_id: string; business_name: string | null; requested_by_email: string | null; handled_by_email: string | null;
  current: { whatsapp_phone_number_id: string | null; whatsapp_waba_id: string | null; whatsapp_display_phone_number: string | null; page_connected: boolean };
}
export interface StaffRequestList { items: StaffChannelRequest[]; pending_total: number; platform: { system_token_set: boolean; our_waba_id: string | null } }
export type StaffFilter = "pending" | "completed" | "rejected" | "cancelled" | "all";

export async function fetchStaffChannelRequests(status: StaffFilter = "pending"): Promise<StaffRequestList> {
  const { data } = await apiClient.get<StaffRequestList>("/admin/channel-requests", { params: { status } });
  return data;
}
export async function staffConnectWhatsapp(requestId: string, body: { phone_number_id: string; waba_id: string; access_token?: string; note?: string }) {
  const payload = { ...body, access_token: body.access_token?.trim() || undefined };
  const { data } = await apiClient.post<{ connected: boolean; token_source: "tenant" | "platform"; display_phone_number: string | null; verified_name: string | null; quality_rating: string | null; request: ChannelRequest }>(
    `/admin/channel-requests/${requestId}/connect-whatsapp`, payload);
  return data;
}
export async function staffConnectTelegram(requestId: string, botToken: string) {
  const { data } = await apiClient.post<{ connected: boolean; bot_username: string | null; request: ChannelRequest }>(
    `/admin/channel-requests/${requestId}/connect-telegram`, { bot_token: botToken.trim() });
  return data;
}
export async function connectTelegram(botToken: string): Promise<{ connected: boolean; bot_username: string | null }> {
  const { data } = await apiClient.post<{ connected: boolean; bot_username: string | null }>("/channels/telegram/connect", { bot_token: botToken.trim() });
  return data;
}
export async function checkTelegram(): Promise<{ ok: boolean }> {
  const { data } = await apiClient.post<{ ok: boolean }>("/channels/telegram/check", undefined, { timeout: 20_000 });
  return data;
}
export async function disconnectTelegram(): Promise<{ disconnected: boolean }> {
  const { data } = await apiClient.delete<{ disconnected: boolean }>("/channels/telegram");
  return data;
}
export async function startYoutubeConnect(next?: string): Promise<{ authorize_url: string }> {
  // `next` = the page the admin is on (e.g. /en/settings); the server accepts only a plain relative path and sends the browser back there after Google.
  const { data } = await apiClient.post<{ authorize_url: string }>("/channels/youtube/start", null, next ? { params: { next } } : undefined);
  return data;
}
/** TikTok / X: same consent-page trip as YouTube; `next` = the page the admin is on (the server accepts only a plain relative path). */
export async function startExtraConnect(kind: "tiktok" | "x", next?: string): Promise<{ authorize_url: string }> {
  const { data } = await apiClient.post<{ authorize_url: string }>(`/channels/${kind}/start`, null, next ? { params: { next } } : undefined);
  return data;
}
export async function disconnectExtra(kind: "tiktok" | "x" | "sms"): Promise<{ disconnected: boolean }> {
  const { data } = await apiClient.delete<{ disconnected: boolean }>(`/channels/${kind}`);
  return data;
}
export async function connectSms(body: { account_sid: string; auth_token: string; sender_id?: string }): Promise<{ connected: boolean; webhook_url: string; sender_id: string }> {
  const { data } = await apiClient.post<{ connected: boolean; webhook_url: string; sender_id: string }>("/channels/sms/connect", body);
  return data;
}
export async function setSmsSender(sender_id: string): Promise<{ sender_id: string }> {
  const { data } = await apiClient.put<{ sender_id: string }>("/channels/sms/sender", { sender_id });
  return data;
}
export async function setCostCap(kind: "x" | "sms", capHalalas: number): Promise<CostCap> {
  const { data } = await apiClient.put<CostCap>(`/channels/${kind}/cap`, { cap_halalas: capHalalas });
  return data;
}
export async function disconnectYoutube(): Promise<{ disconnected: boolean }> {
  const { data } = await apiClient.delete<{ disconnected: boolean }>("/channels/youtube");
  return data;
}
export async function staffCloseRequest(requestId: string, body: { status: "completed" | "rejected"; note?: string }): Promise<ChannelRequest> {
  const { data } = await apiClient.post<ChannelRequest>(`/admin/channel-requests/${requestId}/close`, body);
  return data;
}
