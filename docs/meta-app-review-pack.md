# Meta App Review pack (draft, nothing submitted)

**Status 2026-12-18:** the Meta app is in **Development mode**. Nothing has been submitted to Meta and nothing was clicked in Meta while writing this. `https://DOMAIN` below is the production domain (not decided yet): replace it everywhere once it is known. No keys or tokens are in this file.

Open items on the app today: app icon upload failed; **App domain and Data Deletion URL still point to `facebook.com`** (must be our domain); Business Verification not done; App Review not submitted for the messaging and comment permissions; WhatsApp Business number and approved templates pending.

## 1. Permissions the code really uses
Checked by reading the code on 2026-12-18 (not copied from older docs). Facebook Login scope list: `META_OAUTH_SCOPES` default in `omniflow-backend/src/shared/core/config.py` (sent by `routers/facebook_oauth.py`); the same eight are what `shared/services/meta_diagnostics.py` expects. Graph version default `v21.0` (`META_GRAPH_API_VERSION`).

| Permission | Code that depends on it | Product feature |
|---|---|---|
| `pages_show_list` | `GET /me/accounts` in `facebook_oauth.py` (list the Pages the user administers) | Choose the Page to connect |
| `pages_messaging` | Page webhook `messages`/`messaging_postbacks`; Send API from `channel_adapters/instagram/client.py` and the outbound dispatcher | Receive and answer Messenger DMs |
| `pages_manage_metadata` | `POST /{page-id}/subscribed_apps` (`facebook_oauth.py`) | Subscribe the app to the Page's events when connecting |
| `pages_read_engagement` | reads comments delivered by the `feed` webhook field and Page/post data for comment replies | Comment automation |
| `pages_manage_engagement` | public reply to a Page comment (`send_comment_reply`), hide comment (`comment_actions.py`) | Reply to / hide comments |
| `instagram_basic` | reads the Instagram professional account linked to the Page | Show the connected @username |
| `instagram_manage_messages` | Instagram DM webhook + Send API | Receive and answer Instagram DMs |
| `instagram_manage_comments` | public reply (`/{id}/replies`), private reply (one per comment, 7 days), hide, via `comment_actions.py` / `comment_policy.py` | Instagram comment automation |
| `whatsapp_business_messaging` | send text, templates, audio, documents via Cloud API (`channel_adapters/whatsapp/client.py`) | WhatsApp replies and approved-template campaigns |
| `whatsapp_business_management` | `phone_numbers`, `message_templates`, number `register` (`whatsapp_signup.py`, `meta_whatsapp_check.py`, `meta_templates.py`) | Connect a number, list approved templates |

Notes
- The WhatsApp two are **not** requested through the Facebook Login scope: they belong to the app via WhatsApp Embedded Signup (needs Tech Provider status; still behind `FEATURE_WHATSAPP_EMBEDDED_SIGNUP=false`, never tried against Meta) or via our system-user token for numbers under our own WABA. Whether Embedded Signup also needs `business_management` for the token exchange: **unverified**, check in App Dashboard when configuring it. The code does not request `business_management`.
- Current permission names and which ones need Advanced Access can change: confirm in App Dashboard > App Review > Permissions and Features before submitting (not re-verified here).
- Page webhook fields subscribed: `messages, messaging_postbacks, message_deliveries, message_reads, message_reactions, feed, mention` (falls back to an older set if Meta refuses some). "comments" is not a Page field: comments arrive through `feed`.
- Telegram, TikTok etc. need no Meta permission.

## 2. Ready-to-paste "how we use this permission" texts (English)
Swift Home is a SaaS inbox and AI assistant for Saudi real-estate offices. An office connects its own Page / Instagram account / WhatsApp number; its customers write to the office and the office (or its assistant, supervised by the office) answers.

- **pages_show_list:** After the office admin logs in with Facebook, we list the Pages they administer so they can pick the one Page to connect to their Swift Home workspace. We do not read or store any other Page.
- **pages_messaging:** Customers of the real-estate office send messages to the office's Facebook Page. We receive them in the office's shared inbox and let the office, or the AI assistant the office configured, reply to those same customers through the Send API. We only reply inside the standard messaging window, never send unsolicited promotions.
- **pages_manage_metadata:** When the admin connects a Page we subscribe our app to that Page's webhook events (messages and comments) so new customer messages reach the inbox. We unsubscribe when the admin disconnects the Page.
- **pages_read_engagement:** We read comments left on the connected Page's posts (property listings) so the office can see them in a comment log and the assistant can answer buyers' questions, and we read the Page name shown to the admin.
- **pages_manage_engagement:** The office can enable automatic replies to comments on its listing posts (a fixed, price-free public template, optionally followed by a private reply with details) and automatic hiding of abusive or spam comments. The admin turns this on per Page and can see every action in the comment log.
- **instagram_basic:** We read the username and id of the Instagram professional account linked to the connected Page to show the admin which account is connected and to route incoming messages to the right workspace.
- **instagram_manage_messages:** Customers message the office's Instagram professional account. We receive these direct messages in the shared inbox and send replies from the office or its configured AI assistant.
- **instagram_manage_comments:** The office can enable replies to comments on its listing posts (public template reply, or one private reply per comment within 7 days) and hiding of abusive comments, with a full log visible to the admin.
- **whatsapp_business_messaging:** The office's customers message its WhatsApp Business number; we receive messages through the Cloud API webhook and reply within the 24-hour customer service window, and send only approved templates outside it (follow-ups the customer opted into, viewing reminders, campaigns to opted-in contacts with an unsubscribe keyword).
- **whatsapp_business_management:** We read the phone numbers and the approved message templates of the office's WhatsApp Business Account so the admin can connect a number and pick an approved template for campaigns and follow-ups.

## 3. What each reviewer screencast must show
Record in English UI (or Arabic with English captions and a spoken or written narration). Use a test workspace, a test Page, a professional Instagram account linked to it, with at least one post and one test comment. Never show real tokens, the app secret or real customer data.
1. **Login and connect (pages_show_list, pages_manage_metadata, instagram_basic):** sign in to Swift Home, Settings > Channels > "Connect with Facebook", show Facebook's consent dialog listing the permissions, select the Page, see the card turn "Connected" with the Page and @username.
2. **Messenger (pages_messaging):** from a second Facebook account, message the Page; show the message arriving in the Inbox; reply from the Inbox; show the reply on the customer's Messenger.
3. **Instagram DM (instagram_manage_messages):** same on Instagram.
4. **Comments (pages_read_engagement, pages_manage_engagement, instagram_manage_comments):** enable comment replies in Settings; comment on a post as a test user; show it in the comment log; show the public reply under the post; show a private reply; post an abusive test comment and show it hidden; show the log entries. Needs `FEATURE_SOCIAL_COMMENT_REPLIES=true` on the review environment only.
5. **WhatsApp (both):** show the connected number card, a customer message arriving, a reply inside the window, an approved template sent from the campaigns screen, and a STOP keyword withdrawing consent.
6. **Disconnect and deletion:** disconnect the channel; then from the Facebook app settings remove the app / send a data deletion request and show the status page `https://DOMAIN/ar/data-deletion/status?code=...`.
Each video must show the full flow of a single permission end to end, with the permission name as a caption.

## 4. Exact URLs to enter once the production domain is known
| Field in the Meta App Dashboard | Value |
|---|---|
| App domains (Settings > Basic) | `DOMAIN` (replace the current facebook.com) |
| Privacy Policy URL | `https://DOMAIN/ar/privacy` |
| Terms of Service URL | `https://DOMAIN/ar/terms` |
| User Data Deletion: Data Deletion Request URL | `https://DOMAIN/api/v1/meta/data-deletion` (the handler also answers `https://DOMAIN/api/v1/webhooks/meta/data-deletion`) |
| Data deletion instructions URL (if Meta asks for instructions instead of a callback) | `https://DOMAIN/ar/data-deletion` |
| Facebook Login > Valid OAuth Redirect URIs | exactly the value of `META_OAUTH_REDIRECT_URI` on the server |
| WhatsApp webhook callback | `https://DOMAIN/api/v1/webhooks/whatsapp`, verify token = `META_WHATSAPP_WEBHOOK_VERIFY_TOKEN` |
| Messenger / Instagram webhook callback | `https://DOMAIN/api/v1/webhooks/meta`, verify token and app secret from `.env.prod` |
| App icon | 1024x1024 PNG (the upload failed earlier; use `OmniFlow app icon.png`, check size and format limits in the dashboard) |

## 5. Code checks done on 2026-12-18 (read the code, ran the tests)
- **Data deletion callback exists and verifies the signature:** `omniflow-backend/src/gateway/routers/meta_data_deletion.py`, `POST /api/v1/meta/data-deletion` (original path) and `POST /api/v1/webhooks/meta/data-deletion`. Verifies `signed_request` (HMAC-SHA256 with the app secret, constant time, rejects other algorithms), removes Page/Instagram connection tokens and ids, anonymises matching customer records, keeps only a hash of the user id, returns `{url, confirmation_code}`. Status lookup: `GET /api/v1/meta/data-deletion/status/{code}` and `GET /api/v1/webhooks/meta/data-deletion/status?code=`.
- Honest limit (also in the code): Meta sends the app-scoped user id; customers who wrote to a Page are known by their page-scoped id, so automatic matching for them only happens if the ids coincide. Their erasure goes through the in-app erase tool or a support ticket.
- **Tests:** `tests/test_meta_data_deletion.py` + `tests/test_meta_data_deletion_customers.py`: 4 passed, 10 skipped (the skipped ones need a database, not available in this run). So the signature logic ran; the end-to-end deletion against PostgreSQL was **not** re-run here.
- **Public pages exist:** `omniflow-frontend/src/app/[locale]/{privacy,terms,refund,data-deletion,data-deletion/status}/page.tsx`; they are in `PUBLIC_PATHS` (no login). Not opened in a browser against a live domain.
- **Caveat:** the legal pages carry a banner "draft awaiting lawyer review". Meta reviewers may question a draft privacy policy; the owner should have the text reviewed before submission.

## 6. What only the owner can click or provide
- [ ] Decide and buy the production domain; update every `DOMAIN` above.
- [ ] Meta App Dashboard: fix App domains, Privacy/Terms URLs, Data Deletion URL, icon upload; add test users/roles.
- [ ] **Business Verification** (legal documents of the company), then request Advanced Access for the permissions in section 1.
- [ ] Submit App Review for each permission with the screencasts and texts above; answer reviewer questions.
- [ ] Switch the app from Development to **Live** after approval.
- [ ] WhatsApp: create/verify the WhatsApp Business Account, register the business number, submit message templates and wait for approval; for self-service signup become a Tech Provider and create `META_ES_CONFIG_ID`.
- [ ] Create the test Page, test Instagram professional account, test Facebook user and give the reviewer a test login (send it only inside the Meta form).
- [ ] Have a lawyer review the privacy policy and terms.
- [ ] Record the screencasts on the production-like environment.
