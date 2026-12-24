# Connect directly through Meta

The selected integration is **Meta's WhatsApp Cloud API**, using the existing
`meta_cloud` adapter. The owner does not want a third-party WhatsApp provider.
No provider subscription has been purchased and no WhatsApp account has been moved.

## Current status — 15 September 2026

The owner subsequently requested automatic replies to new customers. This is
implemented with `BOT_DEFAULT_ENABLED=true` and `AUTO_REPLY_LIMIT=100`, saved in
the private `.env`. Restart the agent to activate it. Read [HOW-TO-RUN.md](../HOW-TO-RUN.md)
for commands and current production-number limitations. The original DEMO-only
behavior remains available by setting `BOT_DEFAULT_ENABLED=false`.

- Confirmed number: **+91 76002 40065** (`917600240065`). The owner confirmed this
  uses the WhatsApp Business app and that the app must keep working.
- Real `gemini-2.5-flash` requests passed, including a local simulator conversation.
  Google project billing is owner-confirmed.
- The local server now runs in `meta_cloud` mode with a separate
  `data/meta-test.sqlite3` database. The simulator records remain in `demo.sqlite3`.
  The production-number invitation is hidden during this test configuration.
- The owner's Step 1 screenshot supplies Meta test number **+1 555 662 0444**,
  phone-number ID `1161808053690667`, WABA ID `1709332827010745`, and Graph
  version `v25.0`. The IDs and version are now saved in `.env`. These are test
  assets, not the production number's IDs. The owner's `DEMO` message was received
  through Meta and the agent's welcome reply was confirmed read.
- The owner is logged in to Meta and has opened the existing **Assistant** app.
  Its WhatsApp integration is set to **Integrate with API**.
- The supplied registration screenshot reports that the number is already
  registered to a WhatsApp account and requests migration or disconnection.
  This registration flow cannot proceed while preserving the existing account
  as currently configured. Do not delete or disconnect the Business app account.
- Browser automation was retried on 15 September and still fails before startup.
- The owner supplied the Meta access token and explicitly requested local storage.
  It is saved privately in `.env`. Live Graph API GET requests returned HTTP 200
  for the test phone and its WABA phone-number list, confirming token access and
  the matching test account. The subsequently saved app secret was validated with
  Meta's token-debug endpoint: it matches **Assistant**, app ID `1586882953100552`,
  with WhatsApp management and messaging permissions. The current token expires
  **15 September 2026, 15:00 UTC / 20:30 IST**; replace it when expired.
- The initial WABA subscription lookup returned only Meta's **WA DevX Webhook Events 1P
  App**. Assistant has now been subscribed to the test WABA using the tunnel
  callback override, and both entries were verified by API readback. The app-wide callback is
  `https://api.letsautomation.com/webhooks/whatsapp`; its server is online, but
  this project's local server is separate. That callback has not been changed.
- The owner confirmed they want the agent to run locally and explicitly approved
  a **free Cloudflare Tunnel**. The official Windows client, version `2026.9.1`,
  was downloaded to `data/tools/cloudflared.exe` and its SHA-256 matched the
  release asset digest. Automatic approval review blocked starting the tunnel
  in the background, stating only "blocked by policy". The owner subsequently
  started the local agent and tunnel in separate terminals.
- Local health, both GET challenge paths (`/webhook` and `/webhooks/whatsapp`),
  valid signatures and rejection of unsigned payloads passed against the running
  server. Empty signed payloads created no jobs and sent no external messages.
- The public tunnel also passed health (HTTP 200), the webhook verification
  challenge, a signed empty POST (HTTP 200, zero received events), and unsigned
  POST rejection (HTTP 401). Although one Cloudflare region failed the precheck,
  another registered an HTTP/2 connection and the public requests succeeded.
- The first token expired. The owner saved a replacement, and Meta's token-debug
  endpoint verified it is valid, belongs to Assistant, and grants WhatsApp management
  and messaging access. The test phone lookup also passed. The subscription POST
  returned HTTP 200 with `success=true`; GET confirmed the exact tunnel callback.
  A separate readback confirmed the app-wide callback and fields remain unchanged.
  Nonsecret connection evidence is stored in `data/meta-connection-status.json`.
- The owner restarted the agent. Its process start time is after the `.env` save;
  public health and the private overview passed. Meta mode, Gemini, approved
  knowledge and enrollment are active, with no worker error and no contacts yet.

### Next action from the current screen

The agent restart is verified. Keep both terminals running. The current
temporary address is saved in `data/tunnel-url.txt`; restarting the tunnel changes it.

The **test WABA** is now subscribed to Assistant with a WABA-specific callback
override. This keeps the existing app-wide callback intact. Meta documents the
[override request](https://www.postman.com/meta/whatsapp-business-platform/request/un84tul/override-callback-url).
The subscription readback and an actual phone exchange passed. The owner's number
received Meta's test template and sent `DEMO`; contact 1 is enrolled and the agent's
welcome reply has delivery state `read`. No worker error or queued job remains.
That welcome is predefined and made no Gemini call. A subsequent **What are doing**
message triggered Gemini and produced a company-information answer with a business
qualification question. Its WhatsApp delivery state is `read`. The model call used
1,951 input tokens and 155 output tokens in 3,802 ms. The queue is empty and no
worker error is reported. The local Meta test-number conversation works end to end;
production-number onboarding and broader response-quality checks remain separate.

Keep secrets out of chat and screenshots. Replace the access token shared in
chat with a freshly generated token before ongoing use.

A test connection is a separate development step. It does **not** resolve the
production registration blocker for **+91 76002 40065**. Direct Coexistence must
be confirmed before that number can be connected while keeping its Business app.

## 1. Understand the number and cost requirements

Meta offers direct API access without an integration partner. Its
[official FAQ](https://whatsappbusiness.com/resources/faq/) describes this option
and states there is no additional direct platform access fee. The FAQ also
contains older conversation-pricing text; use the current pricing page below
for message charges.

Meta does not charge for service replies during the 24-hour customer service
window opened or refreshed by a customer's message. Other chargeable message
categories have their own rates. This agent sends text replies within that window,
without marketing campaigns or template reminders. See
[current Meta pricing](https://whatsappbusiness.com/products/platform-pricing/).

Gemini requests and any hosting costs are separate. Direct Meta access does not
make the whole agent free to operate.

The API is the WhatsApp **Business Platform**. It is not a general automation API
for the regular personal WhatsApp app. Calling your own number "personal" does not
change its registration type.

Keeping the existing WhatsApp Business app and adding API access on the same
number requires supported **Coexistence** onboarding. Normal API registration
must not be assumed to preserve the app. Direct Coexistence eligibility for this
owner and number has **not been established**. Meta's detailed documentation
returned HTTP 429. The owner's screenshots show a standard registration blocker;
live browser inspection remains unavailable. Do not
delete, unregister or migrate the app account to bypass this unresolved requirement.

The relevant Meta reference is
[onboarding Business app users](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-business-app-users/).
Check the actual supported account options before onboarding the production
number. If Meta does not offer a supported direct route that preserves the app,
the next decision is whether to use a separate API number or change the app-use
requirement; neither decision has been made for the owner.

## 2. Open the owner's Meta app dashboard

1. Open [Meta for Developers](https://developers.facebook.com/apps/) and sign in
   with your Facebook account. Complete developer registration if asked.
2. Create or open the app for Lets Automation and select the WhatsApp business
   messaging use case/product offered in that dashboard. Use the portfolio owned
   by Lets Automation and actual legal business details.
3. Open the WhatsApp API setup/getting-started area. Check which test resources
   and existing Business app onboarding options Meta offers. Dashboard labels
   may differ by account.
4. A Meta-provided test number can validate the direct integration first. Treat
   its number ID and WABA ID as test assets. A successful test does not mean
   **+91 76002 40065** has been connected.
5. Keep access tokens, app secrets and OTPs private. Copy API credentials only
   into local `.env`. Share the screen title or non-secret error for further help.

Meta's [getting-started documentation](https://developers.facebook.com/docs/whatsapp/cloud-api/get-started)
is the reference for the flow. Dashboard observations are based on the owner's
screenshots; no automated account change or successful phone registration is claimed.

## 3. Configure the direct Meta adapter

Keep the working Gemini settings and existing `ADMIN_TOKEN`. Once Meta supplies
the actual credentials and account IDs, set these fields in `.env`:

```dotenv
WHATSAPP_MODE=meta_cloud
DATABASE_PATH=./data/meta-live.sqlite3
WHATSAPP_ACCESS_TOKEN=YOUR_META_ACCESS_TOKEN
WHATSAPP_PHONE_NUMBER_ID=YOUR_META_PHONE_NUMBER_ID
WHATSAPP_WABA_ID=YOUR_META_WABA_ID
WHATSAPP_API_VERSION=YOUR_CURRENT_SUPPORTED_GRAPH_VERSION
META_APP_SECRET=YOUR_META_APP_SECRET
WEBHOOK_VERIFY_TOKEN=YOUR_EXISTING_RANDOM_VERIFY_TOKEN
COMPANY_WHATSAPP_NUMBER=917600240065
```

These are placeholders. Keep `WHATSAPP_MODE=simulator` until the required fields
are available so the current rehearsal continues working. For a Meta test number,
use a separate `./data/meta-test.sqlite3` database and leave
`COMPANY_WHATSAPP_NUMBER` blank so the console does not show a production-number
invitation during the test connection.

The phone-number ID is Meta's internal identifier, not `917600240065`. The
WhatsApp Business Account ID is a different identifier. Select a supported Graph
version from the account/API setup. A temporary dashboard token only works during
its validity period; use an appropriately managed token with the necessary
WhatsApp asset permissions for ongoing operation.

The adapter sends directly to
`https://graph.facebook.com/{version}/{phone-number-id}/messages` using Meta bearer
authentication. Incoming webhooks require valid `X-Hub-Signature-256` signatures
computed over the raw body with the app secret. `PROVIDER_WEBHOOK_AUTH` is unused.

Use a fresh database for each different transport/account setup. The application
blocks sharing the simulator database with a live WhatsApp transport.

## 4. Configure Meta's HTTPS webhook

Run one application worker behind an HTTPS endpoint you control:

```powershell
uv run python -m app.cli doctor
uv run python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Meta cannot reach `localhost` on this computer. The approved free tunnel forwards
HTTPS requests to the local server and preserves the webhook body and signature.
Run `./Start-Tunnel.ps1` in a separate terminal after starting the agent. It uses
the verified portable client, so no paid server or provider account is needed.
This is a temporary development connection: the address can change when the
tunnel restarts, and the PC must remain awake and online. See
[Cloudflare Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/).

For this test, use the public address plus `/webhooks/whatsapp` as the
WABA-specific `override_callback_uri`, with the private `WEBHOOK_VERIFY_TOKEN`.
Verify the public challenge before subscribing Assistant to the test WABA.
Do not change the existing app-wide callback merely to connect this test account.
Where supported Coexistence is later established, check app message echoes too.

Console data/control APIs require the private admin token. The server must remain
online to receive messages and reply. Restart this project's background demo
with `./Stop-Demo.ps1`, then `./Start-Demo.ps1`, after changing `.env`.

## 5. Verify before calling the number connected

- [ ] Direct Meta credentials and the app/WABA subscription are valid.
- [ ] An actual incoming message arrives at the signed webhook.
- [ ] A phone sends `DEMO` and receives an API reply.
- [ ] Meta test assets are distinguished from the actual company number.
- [ ] Production onboarding preserves the required WhatsApp Business app use.
- [ ] Ordinary non-demo customer messages receive no AI reply.
- [ ] Two phones have separate histories and leads.
- [ ] English, Hindi and Gujarati responses are reviewed for accuracy and tone.
- [ ] Pricing replies use approved information without invented amounts or guarantees.
- [ ] Discussion requests are saved without claiming a booking.
- [ ] `HUMAN`, `STOP` and pause prevent queued automated replies.
- [ ] Supported app replies trigger takeover; otherwise pause explicitly.
- [ ] Meta delivery statuses, session expiry and reply limits work.
- [ ] Model errors, restart recovery, quota and response times are checked.
- [ ] A consistent database backup has been taken.

After the production-number test, generate the invitation:

```powershell
uv run python -m app.cli qr ./exports/demo-qr.png
```

The link `https://wa.me/917600240065?text=DEMO` only opens a draft customer message.
It does not connect the account or prove that the agent is live.
