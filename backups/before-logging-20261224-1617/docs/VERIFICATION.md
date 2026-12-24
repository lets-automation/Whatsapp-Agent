# Verification record

## Automatic customer replies — 15 September 2026

The owner's requested automatic mode is implemented and saved in `.env`, pending
agent restart. New ordinary inbound questions can enroll without DEMO; replies
include an AI introduction on first response. STOP, human takeover, global pause,
stale-event filtering, deduplication, sender isolation and reply caps remain in force.
Automatic sessions run for 24 hours with a separately configurable 100-reply limit.
Tests cover first-question processing, duplicate delivery, two distinct senders,
STOP/HUMAN cancellation, stale/global-off retention and renewal after expiry.

The new command guide is `HOW-TO-RUN.md`. The `scripts.connect_meta` helper verifies
the expected sending number, WABA membership and public challenge before applying
the documented callback override. Mock HTTP checks cover dry runs, application,
credential separation and rejection of a mismatched sending number.

**92 tests passed** after these changes. Ruff checks and console JavaScript syntax
checks passed. The three existing dependency deprecations remain. No production
phone registration, migration or disconnection was performed; the business number
is still not connected. Automatic mode has not yet been tested on the real phone.

The local configuration doctor passed. The new helper's live dry run returned
HTTP 401 from Meta. A separate token-debug check at 16:52 UTC confirmed the saved
token is invalid; the phone endpoint returned code 190/subcode 463 and its token
expiry was 15:00 UTC. The token needs replacement before live testing can resume.
No callback mutation was made by that failed dry run.

## Earlier live test verification

Verified in this workspace on 14 September 2026.

Updated on 15 September 2026: Meta validated the saved app secret and access
token for Assistant (`1586882953100552`). The replacement token expires at 15:00 UTC / 20:30 IST
on that date. The local server runs with the Meta test account and a separate
`meta-test.sqlite3` database. The owner's live `DEMO` message and the agent's
welcome reply were verified; Meta reported the reply as read.

Both `/webhook` and `/webhooks/whatsapp` accept valid verification challenges and
signed empty payloads, and reject unsigned payloads. **36 adapter/API tests passed**
after adding the path alias; Ruff lint and formatting passed for changed Python.
The new `Start-Tunnel.ps1` passed a PowerShell syntax check.

The owner approved a free local Cloudflare Tunnel. Its official 2026.9.1 Windows
binary matched the release SHA-256 digest, but automatic approval review blocked
launching it in the background with the reason "blocked by policy". The owner then
ran the script in their terminal. Public health, challenge, signed empty POST and
unsigned rejection checks passed. After replacing an expired token, Meta accepted
the test-WABA subscription override (HTTP 200, success true), and GET confirmed
Assistant points to the exact tunnel callback alongside the existing Meta test app.
Meta's existing app-wide callback and subscribed fields were verified unchanged.
The owner restarted the agent; its process start time is after the token save.
Public health and the private overview passed with Meta mode, Gemini, approved
knowledge and enrollment enabled. The subsequent phone test created one active
contact, one incoming `Demo`, and one outgoing welcome with delivery state `read`.
The next inbound question triggered one Gemini call (1,951 input tokens,
155 output tokens, 3,802 ms). Its company-information reply was confirmed read
in WhatsApp. There is no worker error or queued job. This verifies the live test
number's inbound webhook, Gemini generation, outbound send and delivery callback.

## Completed

- **83 automated tests passed** on Windows / Python 3.14.3 using the checked-in
  `uv.lock`. Tests use temporary databases and synthetic data.
- Ruff lint and Python formatting checks passed. JavaScript syntax checked with
  `node --check app/static/console.js`.
- FastAPI health, console assets, authentication, bounded request bodies, signed
  webhook challenge/POST handling, account/number routing and simulator isolation
  were exercised through HTTP test clients.
- A real local server was started on `http://127.0.0.1:8000`. The
  `scripts.verify_local` rehearsal exercised enrollment, replies, lead capture,
  unapproved-price handling, Gujarati routing, discussion requests, immediate human
  takeover, a manual reply, CSV export and two separate conversation records.
- SQLite restart recovery, consistent backup, a single-worker lock, message-order
  handling and failed/unknown delivery reconciliation are covered by tests.
- The installed Google GenAI SDK was exercised with a mock HTTP transport,
  verifying structured outputs and token accounting without contacting Google.
- After the owner supplied a key and confirmed billing, the actual Google API
  accepted a structured `gemini-2.5-flash` request and returned approved service
  information. A second real generation passed through the running local HTTP
  simulator, including enrollment, worker processing and a displayed reply
  (synthetic conversation 6). No WhatsApp message was sent.
- Live validation exposed an HTTP 400 caused by `additionalProperties` in the
  older `responseSchema` format. The adapter now uses `responseJsonSchema` and
  retains strict Pydantic validation. All **35 adapter/API tests passed again**,
  including a regression assertion for the nested schema; changed Python files
  also passed Ruff lint and format checks.
- Meta, 360dialog and Ollama HTTP formats/authentication were tested with mock
  transports. The automated test suite uses no customer numbers or paid model
  calls; the separate Gemini checks above used synthetic data with the real API.
- Company facts use the owner's supplied description and approved public contact
  information. Pricing is empty. No client records or case-study metrics were imported.
- A private local `.env` was generated with random admin/webhook verification
  tokens. Secret values were not printed. The original build-guide Markdown was
  left unchanged.

Three warnings originate in installed dependencies: Starlette's HTTPX test-client
deprecation, AnyIO's BlockingPortal alias, and a Google SDK Python typing alias.
They did not cause test failures. They remain visible in the test output.

## Not yet verified

- **Browser visual and click-through checks:** the browser tool failed twice before
  initialization with an environment error (`sandboxPolicy` missing). No screenshot
  or successful browser interaction is claimed. HTTP and JavaScript syntax checks
  do not replace a visual review. Open the console and check desktop/mobile layout,
  keyboard interaction, participant selection, controls, export and setup screens.
- **Broader Gemini response quality and quota:** the two successful English
  requests establish connectivity, not full acceptance. Review 15–20 conversations,
  including English, Hindi and Gujarati, with fluent reviewers and assess quota
  and latency under the expected demo traffic. Billing status is owner-confirmed;
  the billing console was not independently inspected.
- **Real WhatsApp/Coexistence:** Meta test-number IDs and an access token were
  supplied. Live Graph API GETs returned HTTP 200 for the phone and WABA list,
  verifying test-account access. The subscription lookup showed only Meta's
  test-event app, so the owner's app subscription remains to be configured.
  The app secret has now been verified. The owner started the local tunnel and
  public health, verification challenge, signed empty POST and unsigned rejection
  checks passed. The expired access token was replaced and validated. The
  test-WABA callback override was configured and verified by API readback.
  Agent restart with the new token and a real enrollment/welcome exchange were
  verified. A Gemini answer over WhatsApp was also confirmed read. Production
  onboarding remains pending.
  The owner confirmed **+91 76002 40065** and
  selected direct Meta access without a third-party provider. The owner's supplied
  screenshot shows registration rejected because the number already belongs to a
  WhatsApp account. On 15 September, two browser retries failed before startup.
  Direct Coexistence eligibility, account rates, webhook
  manual app echoes and production-number replies remain account-level checks.
- **Public hosting:** the owner started a temporary Cloudflare Tunnel to the local
  loopback server. Reachability and webhook authentication passed through its public
  URL. No paid host or domain/DNS change was made; continuous availability is unverified.
- **Production operations:** no long-term retention policy, encrypted offsite
  backup service, monitoring/alerting service or multi-server deployment is installed.

The implementation is ready for local rehearsal and account configuration. This
record does not certify the company number as live.
