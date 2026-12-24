# Lets Automation WhatsApp agent

For startup, restart, tunnel reconnection and company-number setup commands, read
**[HOW-TO-RUN.md](HOW-TO-RUN.md)**.

The owner requested automatic customer replies. `BOT_DEFAULT_ENABLED=true` is
now saved privately; restart the agent to load it. New senders can then ask a
question without DEMO. STOP and human takeover remain respected, and automatic
sessions allow 100 replies over 24 hours. This code change does not register the
company number with Meta; the current connection is still the Meta test number.
The latest live check found the saved Meta token expired. Replace it privately in
`.env` before restarting and testing the new mode.

A working Python/FastAPI application for the small live demo in the supplied build
guide. It includes a private browser console, a local chat simulator, Gemini and
Ollama adapters, official WhatsApp send/webhook adapters, SQLite memory, verified
lead capture, and human takeover.

**Current setup:** the local server uses real `gemini-2.5-flash` and the direct
Meta adapter, configured for Meta's **test number +1 555 643 8758** with a separate
test database. The owner started the approved free tunnel; public health, webhook
verification and signed-payload checks passed. A fresh Meta token was validated,
and Assistant's test-account subscription now points to the tunnel. The agent was
restarted after the token save and is healthy. The owner's WhatsApp `DEMO` arrived,
and the welcome reply was confirmed read. A subsequent question triggered Gemini;
its company-information answer was also confirmed read in WhatsApp.

The company number **+91 76002 40065 is not connected**. Its current registration
flow requires migration/disconnection, which conflicts with keeping the Business
app active. A supported direct Coexistence route remains unverified.
See [the exact next step](docs/GO-LIVE.md): test from your phone.

## Start with Docker

`deploy.bat` builds and starts everything (`Dockerfile`, `compose.yaml`). See "Docker" in
[RUN_DEMO.md](RUN_DEMO.md).

## Start on this Windows computer without Docker

The virtual environment and locked dependencies have already been installed.

```powershell
uv run python -m app.cli init
uv run python -m app.cli doctor
uv run python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Open **http://127.0.0.1:8000**. Open the private `.env` in your editor and copy its
`ADMIN_TOKEN` value into **Workspace access key**. Do not share that key. The init
command creates random local secrets only if `.env` does not already exist.

Alternatively, run `./Start-Demo.ps1` in PowerShell. If port 8000 is already serving
this application, use the existing server. Stop it with Ctrl+C before restarting.
Use `--port 8001` if another application owns 8000.

Keep `./Start-Demo.ps1` and `./Start-Tunnel.ps1` running in separate terminals.
After editing `.env`, press Ctrl+C in the agent terminal and run `./Start-Demo.ps1`
again. Leave the tunnel terminal open to retain its temporary URL. For a server
previously started in the background, `./Stop-Demo.ps1` checks that the recorded
process belongs to this project before stopping it.

On a new computer, install Python 3.12–3.14 and [uv](https://docs.astral.sh/uv/),
then run `uv sync --locked` before the commands above. The lockfile records the
versions verified here; this installation was tested with Python 3.14.3.

## Try the complete local flow

These simulator steps require `WHATSAPP_MODE=simulator` and
`DATABASE_PATH=./data/demo.sqlite3`, followed by a server restart. The current Meta
test configuration disables simulated messages to prevent accidental real sends.

1. Open **Conversations**, then click **Start demo** or send `DEMO`.
2. Send `My name is Asha. My business is Lotus Retail.`
3. Send `Problem: we manually follow up every customer enquiry.`
4. Ask about services, then pricing. No prices are configured, so the assistant
   offers to connect you with the team.
5. Try the Hindi and Gujarati buttons.
6. Send `Please schedule a discussion with your team`. Inspect the saved enquiry.
7. Send `HUMAN`. The bot pauses. Choose **Your team** to send a manual test reply.
8. Use **Resume** to enable that chat again. Send `STOP` to end automation.
9. Click **+** for a different participant and verify their information stays separate.
10. Open **Enquiries** to see the records or export a CSV.

The current local console uses your billing-enabled Gemini project, so chats make
real model requests and can incur Google charges. Use synthetic customer data in
rehearsals. To use the offline scripted assistant, set `LLM_PROVIDER=mock` and
restart the server while keeping `WHATSAPP_MODE=simulator`. That assistant only
recognises a few explicit phrases and does not measure live language understanding.

An HTTP rehearsal is also available when using the offline scripted assistant:

```powershell
uv run python -m scripts.verify_local
```

It checks the full local workflow and leaves two clearly named synthetic
conversations in the console. It refuses to run against live WhatsApp or a paid AI adapter.

## Your chosen live setup

You specified:

- Your Airtel number **+91 76002 40065** is in the **WhatsApp Business app**, which must keep working.
- You want **direct Meta API access**, without a third-party WhatsApp provider subscription.
- **Billing-enabled Gemini** is the preferred live AI.
- Company: **Lets Automation**, founded by **Vraj Bhanderi**, Surat, Gujarat, India.
- Services and company facts may be shared; unapproved pricing, guarantees,
  client claims, case studies and technical capabilities must not be invented.

The supplied description is loaded in `knowledge/`. Public email/phone details
were checked on [your website](https://letsautomation.com/). Website performance
claims and delivery promises were not imported into the approved content pack.

Follow **[docs/GO-LIVE.md](docs/GO-LIVE.md)** for the exact remaining account,
Gemini, Coexistence and HTTPS webhook steps. Airtel SIM access alone is not a
WhatsApp API connection. The selected adapter is `meta_cloud`, which sends directly
to Meta's Graph API. The optional provider adapter is unused. Direct access avoids
a provider subscription; Meta message charges, Gemini and hosting costs are
separate from free customer-service replies.

## Operations

```powershell
# Readiness without API calls or secret output
uv run python -m app.cli doctor

# Local lead view and export (contains customer data)
uv run python -m app.cli leads
uv run python -m app.cli export ./exports/leads.csv

# Pause/resume/reset/extend by the local conversation ID
uv run python -m app.cli control 1 pause
uv run python -m app.cli control 1 resume
uv run python -m app.cli control 1 extend
uv run python -m app.cli control 1 reset

# Global off persists across restarts. On permits new demos, without resuming chats.
uv run python -m app.cli off
uv run python -m app.cli on

# SQLite online backup: safe while the application runs
uv run python -m app.cli backup ./exports/demo-backup.sqlite3

# Set COMPANY_WHATSAPP_NUMBER first; digits only, including country code
uv run python -m app.cli qr ./exports/demo-qr.png
```

Exports and backups refuse to overwrite an existing destination. Choose another
filename for the next copy. The database and exports contain customer information;
keep them on owner-controlled storage. No automated retention/deletion schedule
is installed. Before production, set your business retention policy and arrange
encrypted storage and backups appropriate to your machine.

`Reset demo` starts a fresh time/reply allowance and removes old messages from AI
context. It retains the audit trail and verified lead record. `Extend time` adds
a session period but preserves the reply count and human ownership. `Resume` does
not replay old queued messages. A fresh customer message is needed after resume.

## Message processing and limits

```mermaid
flowchart LR
    A[Authenticated WhatsApp webhook] --> B[SQLite event and job]
    B --> C[Single durable worker]
    C --> D[Approved company facts and this chat]
    D --> E[Gemini or local Ollama]
    E --> F[Validate facts and actions]
    F --> G[Recheck session and reply window]
    G --> H[Durable outbox]
    H --> I[WhatsApp API]
    I --> J[Delivery receipts]
    J --> H
```

- Ordinary conversations never activate AI. Their non-demo text is not kept.
- A fresh `DEMO` creates a 30-minute session with 12 reply slots by default.
  Repeating DEMO during that period does not reset the allowance. Welcome and
  fallback replies consume slots. Failed/uncertain submissions retain their reserved slot.
- `STOP`, `HUMAN` and supported natural-language equivalents apply immediately
  on receipt. There is deliberately no extra bot acknowledgement after opt-out
  or takeover; the owner sees the paused state and can respond manually.
- A person cannot restart a human-owned conversation with DEMO; owner resume is required.
- One worker serializes processing. Delayed sends cannot be overtaken by later
  replies to the same person. Events and outgoing intents survive a restart.
- Every POST webhook is authenticated. Direct Meta uses HMAC-SHA256 of the exact
  request bytes. 360dialog uses a configured strong Basic authorization header.
  WABA ID and phone-number ID must both match this installation.
- Delivery receipts and history imports do not call the model. Supported manual
  app echoes pause the bot; its own known outgoing IDs are ignored as takeover signals.
- Only exact customer excerpts can update lead fields. A model cannot supply a
  recipient, database command, arbitrary tool, calendar credential or CRM action.
- Pricing replies come from validated structured records. Unapproved/expired
  records are unavailable. Generated numerical/commercial claims and action
  confirmations are conservatively filtered; normal AI answers still require rehearsal.
- Discussion requests are stored locally, never presented as calendar bookings.
- Free-form sending stops outside the 24-hour inbound reply window. There is no
  outbound campaign or template-send feature.
- Up to 20 recent messages and 4,000 input characters are used by default. Old
  work over five minutes is cancelled. A timeout gets one bounded fallback.
- Retries are restricted to known pre-submission connection failures and explicit
  rate-limit rejection. Ambiguous timeouts, 5xx responses and interrupted sends
  become **unknown** and pause that chat. A matching authenticated receipt can
  resolve them; otherwise inspect the real chat/provider and record the outcome
  in the console. Nothing automatically resends an uncertain message.
- Pause blocks work that has not begun submission. An HTTP request already in
  flight cannot be recalled. Explicitly pause **before** handling a chat manually.
- A per-database process lock enforces one worker. Do not use `--workers 2` or
  multiple replicas. This is the guide's supervised single-machine deployment.

## Files

| Path | Purpose |
|---|---|
| `app/main.py` | FastAPI lifecycle, webhook and authenticated admin APIs |
| `app/store.py`, `app/schema.sql` | SQLite conversations, jobs, outbox, leads, usage and audit |
| `app/worker.py` | Conversation decisions, lead checks, safe sending |
| `app/llm.py` | Billing-enabled Gemini, local Ollama and offline rehearsal |
| `app/whatsapp.py`, `app/webhooks.py` | Meta/360dialog sending, authentication and event normalization |
| `app/policy.py`, `prompts/system.txt` | Control commands, languages and assistant boundaries |
| `app/knowledge.py`, `knowledge/` | Approved company facts and structured prices |
| `app/static/` | Private conversation console, enquiry book and rehearsal UI |
| `app/cli.py` | Initialization, diagnostics, controls, exports, backups and QR |
| `tests/` | Conversation, security, failure and adapter tests |
| `docs/GO-LIVE.md` | Owner account steps and real-phone acceptance checklist |

## Logs

All backend modules use one Loguru logger, [app/logs.py](app/logs.py): `from app.logs import logger`.
Lines go to the console and `data/logs/<database name>.log`; set `LOG_LEVEL` and `LOG_TO_FILE`
in `.env`. Log what happened, never what was said, and use `where(exc)` for errors.
Command-line tools (`app/cli.py`, `scripts/`) print their results instead.

## Verification

```powershell
uv run python -m pytest -q
uv run ruff check app tests scripts
uv run ruff format --check app tests scripts
node --check app/static/console.js
```

Tests use synthetic messages, temporary databases and mock HTTP transports. No
test sends a WhatsApp message, purchases a service or makes a paid model call.
See **[docs/VERIFICATION.md](docs/VERIFICATION.md)** for completed checks and the
remaining real-account/visual validation.

This application has no CRM, calendar booking, voice transcription, attachments
analysis, customer website, bulk marketing, cloud deployment, or automatic
business-number migration. These were outside the selected demo scope.
