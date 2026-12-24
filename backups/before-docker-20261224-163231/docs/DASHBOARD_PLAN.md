# Lets Automation WhatsApp Agent: dashboard plan

Goal: turn the private demo console into a general **Lets Automation** WhatsApp agent
workspace that any business can use by switching its knowledge pack. The dashboard carries
only the Lets Automation brand; client and business names never appear in its chrome.

## What the leading platforms offer (December 2026, vendor sites and app listings)

| Capability | WATI | Interakt | AiSensy | Gallabox | Respond.io | Zoko |
|---|---|---|---|---|---|---|
| Shared team inbox, live chat, bot→human handover | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Quick replies / canned responses | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Contacts with tags/labels, notes, chat history | ✓ | ✓ (labels) | ✓ (tags) | ✓ (360° view) | ✓ | ✓ (notes) |
| Lead pipeline / lifecycle stages | – | – | – | – | ✓ (stages + funnel) | – |
| Broadcast campaigns + approved templates | ✓ | ✓ | ✓ (retargeting) | ✓ | ✓ | ✓ |
| Analytics (campaigns, inbox, response time) | ✓ | ✓ (CTR) | ✓ | ✓ | ✓ (first response, lifecycle) | ✓ |
| Product catalogue in chat | – | ✓ | ✓ | ✓ | – | ✓ (Shopify) |
| Appointment booking flows | – | – | – | ✓ (confirm, remind) | – | – |
| No-code bot / flow builder | ✓ | ✓ | ✓ | ✓ | ✓ (workflows) | ✓ |
| Integrations / API | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

Sources: wati.io (team inbox, help centre), interakt.shop and its Shopify listing,
aisensy.com/features and G2, gallabox.com (shared inbox, appointment booking),
respond.io help centre (lifecycle, reports), zoko.io and its Shopify listing.

## What we build (in order of impact)

1. **Shared inbox**: three panes (conversation list with search and filters, live chat,
   contact profile). Human takeover (pause/resume), team replies, **quick replies** inserted
   into the composer, and a status/tag/notes editor beside the chat. Rehearsal simulator kept.
2. **Leads pipeline**: every contact gets a lifecycle status (**new → contacted → booked →
   won / lost**) and free tags. Status filter chips with counts, search, CSV export.
3. **Bookings**: visit/appointment requests captured by the bot, with the customer's words,
   preferred time and a booking state (requested → confirmed → completed / cancelled).
   Confirming a booking moves the lead to *booked*. Nothing is sent to the customer automatically.
4. **Analytics overview**: messages in/out per day, conversations, leads by stage, bookings,
   human takeovers, average and median reply time, top question topics, AI usage.
5. **Contacts**: directory with profile drawer (fields, status, tags, notes, full chat history).
6. **Catalogue**: products/services and approved price ranges of the active knowledge pack.
7. **Settings**: switch **knowledge packs** (any business: drop a `knowledge-<name>/` folder
   with a manifest), automation on/off, masking of business names in transcripts, Agent API docs.
8. **Agent API** (read-only): `GET /api/v1/leads`, `/conversations`, `/conversations/{id}`,
   `/bookings` with a bearer token, so other agents can read leads and chats.
9. **Templates and broadcasts (UI only)**: template library and broadcast composer with
   audience by status/tag and preview. Sending is deliberately disabled: no bulk messages leave
   this build, and real templates need Meta approval first.

Out of scope for now: drag-and-drop flow builder, multi-agent assignment/round robin,
Shopify/CRM integrations, payments, outbound webhooks, real broadcast sending.

## Ground rules kept

- Single-process FastAPI + SQLite, strict CSP (no inline scripts/styles), admin-token access.
- New tables are additive (`crm`, `quick_replies`); existing data and APIs stay compatible.
- The dashboard never sends anything except the existing team reply in a paused chat.
