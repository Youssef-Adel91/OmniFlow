# Signature Ahmed consultation pack

Source of truth: the client document "Ahmed Al-Sayegh Assistant Build Spec" v1.0 (12 Dec 2026). What is not in it is not built.

## What is built

The pack is on when the office's effective persona is Ahmed's: plan `signature_ahmed` or above, and a staff-approved style source. A downgrade turns it off.

Flow for each customer case: understand -> ask only what is missing (at most 3 questions) -> summarize in the customer's words and confirm -> an approved reply, or hand over to a person. The one exception is the approved first-contact reply, which is itself the "ask" step.

The model never writes an answer. It classifies the message, proposes one question (dropped if it contains a decision word, asks for identity data, or asks for documents in the first contact) and picks the id of an approved reply. The customer receives an approved reply verbatim, a guarded question, or a fixed sentence.

A handoff puts the conversation in the inbox "needs human" queue with: an internal note and `consultation_handoff` (summary, questions and answers, reason, photos), and a pending lesson candidate. Reasons: medical, policy, new case, not settled by the approved replies.

Code: `omniflow-backend/src/shared/services/consultation/` (`flow.py` rules, `service.py` data), staff API `src/gateway/routers/consultation.py`, migration `0041_consultation_pack`.

## Waiting for the client

All are empty. Staff fill them through the staff API.

| Unknown | Where it goes | What filling it does |
|---|---|---|
| Who receives the summary, on which channel | `handoff_destination`, `handoff_channel` (`""` = inbox only, `email`), `handoff_email` | The name is told to the customer; `email` also sends that address a link to the conversation (never the case text). A WhatsApp or other channel needs code. |
| Voice sample and consent | `voice_sample_url`, `voice_consent_note` | Recorded only. No voice is built. |
| Channel clients write on | `client_channel` | Recorded only. Reply shaping per channel needs code. |
| The rest of the approved replies | `approved_replies` table | Used as soon as approved. No code change. |

The reference table (`consultation_references`) ships empty. It is a search aid for staff; the assistant never reads it.

## How staff set up an office

All under `/api/v1/admin/consultation/{tenant_id}` (OmniFlow staff e-mails only). There is no admin page yet.

1. Once per installation: `python -m src.shared.services.personas seed --update`.
2. `POST /replies/seed-example` adds the single reply of the client document, approved, dated 12 Dec 2026.
3. `POST /style-approval` with a note saying what client material the style rests on. Without it the Ahmed persona cannot be selected (`PERSONA_STYLE_UNAPPROVED`).
4. The office chooses the persona in Settings.

## How replies are added and approved

- `POST /replies` creates a draft (`stage`: `first_contact` or `answer`).
- `POST /replies/{id}/approve` makes it live and retires the previous version.
- `PUT /replies/{id}` creates a new draft version; customers keep getting the approved one until the draft is approved.
- `POST /replies/{id}/retire` removes it from use.
- Lessons: `GET /lessons`, then `POST /lessons/{id}/approve` with text written by staff (remove everything that identifies the customer) to create a draft, or `/reject`. Nothing changes by itself.

Every action is in the audit log.

## Live check (costs money)

`python scripts/eval_consultation.py --live` runs the four recurring questions with the real model. It is not part of CI.
