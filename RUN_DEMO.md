# Diamond jewellery WhatsApp demo: how to run it

## Quick start

Docker Desktop must be installed. Run one of these from the project folder. Each first stops
the previous copy.

| Command | What runs |
|---|---|
| `deploy.bat` | Live: agent, dashboard, public tunnel and the WhatsApp connection |
| `deploy.bat demo` | Real AI, with you typing as the customer in the dashboard. No WhatsApp needed |
| `deploy.bat offline` | Free rehearsal with scripted answers |
| `deploy.bat stop` | Stops everything |

`sample-data.bat` fills Reports with 14 enquiries named "Sample: ..."; `sample-data.bat remove`
deletes them again. Real chats are not touched. Run `remove` before real customer use.

Choose the business in **Active demo** at the top of the dashboard. To add another, see
"Business domains" in `docs/KNOWLEDGE.md`. The manual steps below are
only for developers working without Docker.

If `deploy.bat` says it cannot reach `graph.facebook.com`, that internet connection blocks
Meta. Use another one, such as a phone hotspot, or `deploy.bat demo`.

## Docker

`deploy.bat` runs three containers, described in `compose.yaml`:

| Container | Job |
|---|---|
| `agent` | Backend and dashboard, on http://127.0.0.1:8000 for this computer only |
| `tunnel` | Free public address for Meta's webhook |
| `connector` | Connects WhatsApp to that address, and again by itself whenever it changes |

- **Chats** are in the Docker volume `whatsapp-agent_chats`. The first run copies the chats from
  `data\`; after that the two are separate. `deploy.bat stop` keeps them.
  **`docker compose down -v` deletes them.**
- **Backup:** `backup-chats.bat` saves a copy in `backups\`. It holds customer data.
- **After changing `.env` or the code:** run `deploy.bat` again. The tunnel address stays the same.
- **After changing a catalogue or other business content:** press Reload in the dashboard. For a
  *new* business folder run `deploy.bat`, and add it under `volumes` in `compose.yaml` if you want
  later edits to work with Reload.
- **After a reboot:** the containers start again when Docker Desktop starts. Turn on "Start Docker
  Desktop when you sign in" in its settings.
- **New WhatsApp number:** change `WHATSAPP_NUMBER` in `compose.yaml` as well as the IDs in `.env`.
- **Keys** stay in `.env`, which is never copied into the image.
- **Commands** from other guides run as `docker compose exec agent python -m app.cli leads`
  instead of `uv run ...`.
- `LLM_PROVIDER=ollama` works only without Docker.

## What this is

| | |
|---|---|
| Stack | Python 3.12–3.14, FastAPI + Uvicorn, SQLite, `uv` for dependencies (`pyproject.toml`, `uv.lock`) |
| Entry point | `app.main:app` (Uvicorn, port 8000). `app/worker.py` processes messages in the same process |
| WhatsApp | Direct Meta Cloud API (`WHATSAPP_MODE=meta_cloud`). Webhook: `GET/POST /webhooks/whatsapp` |
| AI | `LLM_PROVIDER=gemini_paid` (gemini-2.5-flash, **paid Google billing**) or `mock` (offline, simulator only) |
| Admin panel | http://127.0.0.1:8000. Unlock with `ADMIN_TOKEN` from `.env`. Shows chats, takeover, manual replies and leads |
| Tunnel | Free Cloudflare quick tunnel: `data/tools/cloudflared.exe`, run by `Start-Tunnel.ps1` |
| Demo content | `knowledge-jewellery/` (sample store "NPJ Jewels", sample prices) and `prompts/assistant.txt` |

`Start-Jewellery-Demo.ps1` points the app at the jewellery content and a separate database
(`data/jewellery-demo.sqlite3`) **without editing `.env`**. The original Lets Automation
setup (`Start-Demo.ps1`) is unchanged.

### Settings in `.env` (you edit them yourself; never paste them in chat)

| Key | Where it comes from |
|---|---|
| `WHATSAPP_ACCESS_TOKEN` | Meta › WhatsApp › API Setup › *Generate access token* (temporary token, expires in about 24 h) |
| `WHATSAPP_PHONE_NUMBER_ID` | Meta › WhatsApp › API Setup › *Phone number ID* of the test number |
| `WHATSAPP_WABA_ID` | Meta › WhatsApp › API Setup › *WhatsApp Business Account ID* |
| `META_APP_SECRET` | Meta › App settings › Basic › *App secret* (used to check webhook signatures) |
| `WEBHOOK_VERIFY_TOKEN` | Already in `.env`. Copy it into Meta's *Verify token* box |
| `ADMIN_TOKEN` | Already in `.env`. Unlocks the admin panel |
| `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_BILLING_CONFIRMED` | Already set (paid Gemini) |

If you keep the same Meta app and test number as before, **only `WHATSAPP_ACCESS_TOKEN`
needs replacing**: the old one has expired. The phone-number ID, account ID and app secret
are already there.

## Start (3 PowerShell terminals in VS Code)

```powershell
# Terminal 1: the agent (live mode)
Set-Location -LiteralPath 'F:\Ashish\Whatsapp Agent'
.\Start-Jewellery-Demo.ps1
```
Wait for `Uvicorn running on http://127.0.0.1:8000`.

```powershell
# Terminal 2: the public tunnel. Keep it open; its URL changes every time it restarts.
Set-Location -LiteralPath 'F:\Ashish\Whatsapp Agent'
.\Start-Tunnel.ps1
```
Copy the `https://….trycloudflare.com` URL it prints (it is also saved in `data\tunnel-url.txt`).
Your webhook URL is that address followed by **`/webhooks/whatsapp`**.

Terminal 3: point Meta at the tunnel (see the Meta section below), then send "Hi" from your
tester phone to the test number.

If PowerShell blocks scripts: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`.
After changing `.env`, restart **Terminal 1 only** (Ctrl+C, run it again). Leave the tunnel
running so the URL stays the same.

### Offline rehearsal (free, no WhatsApp, no AI calls)

```powershell
.\Start-Jewellery-Demo.ps1 -Offline -Port 8001
# second terminal:
uv run python -m scripts.verify_jewellery --url http://127.0.0.1:8001
```
Or open http://127.0.0.1:8001 › Conversations and type as a customer. The offline assistant is
scripted. Prices, visit requests, HUMAN and the welcome work exactly as in live mode, but browsing
answers are canned. Live mode uses Gemini for those answers.

## What you do in Meta's developer dashboard (developers.facebook.com › your app › WhatsApp)

1. **API Setup**: note the test number's **Phone number ID** and the **WhatsApp Business
   Account ID**. If they differ from `.env`, update `WHATSAPP_PHONE_NUMBER_ID` and `WHATSAPP_WABA_ID`.
2. **API Setup › Generate access token**: paste it into `.env` as `WHATSAPP_ACCESS_TOKEN`.
   It expires in about 24 h, so generate it on demo day.
3. **API Setup › "To" › Manage phone number list**: add your phone (and the client's phone,
   if they will try it) as a tester and enter the verification code sent to it. Up to 5 testers.
4. **App settings › Basic › App secret**: make sure `.env`'s `META_APP_SECRET` matches
   (needed only if you switched to a different app).
5. **Configuration › Webhook › Edit**: Callback URL = `<tunnel URL>/webhooks/whatsapp`,
   Verify token = `WEBHOOK_VERIFY_TOKEN` from `.env`. Click *Verify and save*. Then under
   *Webhook fields* subscribe to **messages**.
6. **Important: old override.** In September this WhatsApp account was given an
   account-level callback override pointing at an old tunnel. That override takes priority over
   step 5. To move it to the new tunnel, run this yourself after the new token is in `.env` and
   Terminal 1 has been restarted:
   ```powershell
   uv run python -m scripts.connect_meta --expected-number 15556438758          # read-only check
   uv run python -m scripts.connect_meta --expected-number 15556438758 --apply  # updates the override
   ```
   `--apply` changes your Meta configuration (the callback for this account only). It sends no
   messages. Repeat it whenever the tunnel URL changes.
7. From the tester phone, send **Hi** to the test number (+1 555 643 8758). The tester must
   message first: the bot only replies inside the 24-hour window the customer opens.

## Demo script (type these from the tester phone)

| Flow | Customer sends | What happens |
|---|---|---|
| Greeting | `Hi` | Store welcome + AI disclosure + HUMAN/STOP hint, then a question about what they're shopping for |
| Browse designs | `I'm looking for an engagement ring, something elegant` then `What's the difference between oval and round?` or `Do you have lab-grown diamonds?` | Gemini answers from the catalogue (shapes, settings, 18K/platinum, certification) and asks one follow-up |
| Diamond stock (choose *Diamond trading*) | `1 carat round, E or F colour, VS1, GIA` | The matching stone with certificate, list price and a sample picture |
| List and photos | `Can you send me your stock list?` then `photo bhejo` | Five items from low to high price, with pictures |
| Match stock | `Oval engagement ring under 2 lakh` | Up to three pieces from `catalogue.csv` with their list prices; never over the budget |
| Discount | `Can you do 10% less?` or `Is the price flexible?` | The team takes over, with a summary of what the customer wants and was shown |
| Prices | `What do solitaire rings cost?` or `price list please` | Trusted price card from `knowledge-jewellery/pricing.json` (e.g. ₹65,000 – ₹4,50,000) + gold-rate caveat. The AI can never invent a number |
| Book a visit | `Can I visit tomorrow at 3 pm?` | Confirmed if it is inside the visiting hours and free; otherwise it offers other times. Shown in Bookings |
| Hand over | `HUMAN` (or "talk to a person") | Bot goes silent. In the admin panel, open the chat and reply as *Your team*; the customer receives it on WhatsApp. Click **Resume** to hand back to the bot |
| Other | Send a photo; write in Hindi or Gujarati; `STOP` | Photo: polite "please describe it / send HUMAN". Languages are matched automatically. STOP pauses replies |

Tip for the presentation: keep the admin panel open on screen next to the phone, so the client
sees chats, saved leads and the takeover live.

## The dashboard (Lets Automation WhatsApp AI Agent)

Open http://127.0.0.1:8000 and unlock with `ADMIN_TOKEN` from `.env`. Pages:

- **Overview**: messages per day, reply time, leads by stage, bookings, takeovers, top questions.
- **Inbox**: live chats, *Take over* / *Hand back to AI*, quick replies, and a profile panel
  (stage, tags, booking, notes). Sending as team pauses the AI for that chat.
- **Contacts**, **Leads** (board: new → contacted → booked → won/lost), **Bookings**
  (requested → confirmed → completed/cancelled; changes your records only).
- **Reports**: enquiries, most asked, reply time, and missed sales with a reason, follow-up date
  and suggested message. *Copy summary* gives text to paste; nothing is sent automatically.
- **Catalogue**: the active knowledge pack's items and approved prices.
- **Broadcasts** and **Templates**: preview only; sending is disabled.
- **Quick replies** and **Settings**: switch knowledge packs, hide business names in transcripts,
  Agent API.

Business names from knowledge packs are hidden in chat transcripts by default (Settings toggle).
The plan and competitor notes are in `docs/DASHBOARD_PLAN.md`.

**Agent API** (read-only, for other agents): `GET /api/v1/leads`, `/api/v1/conversations`,
`/api/v1/conversations/{id}`, `/api/v1/bookings`, with `Authorization: Bearer <token>`. Add
`AGENT_API_TOKEN=<random, 32+ characters>` to `.env` yourself and restart; until then only
`ADMIN_TOKEN` works. These endpoints return unmasked data.

## Make it the client's store

Edit `knowledge-jewellery/manifest.json` (`company_name`, `public_contact`), the `.md` files and
`pricing.json` and `catalogue.csv`; everything there is **sample data**. Wording for the welcome, visit and price
messages is in `knowledge-jewellery/copy.json`. Press **Reload** in Settings after editing.

## Costs

- Meta test number, the Cloud API and the cloudflared quick tunnel: free.
- **Gemini (`LLM_PROVIDER=gemini_paid`) is billed to your Google project**: one small
  gemini-2.5-flash call per customer text message (HUMAN, STOP and contact-detail questions
  make no call). A demo of a few dozen messages costs very little, but it is not free.

## Stop

`deploy.bat stop` stops everything. For copies started by hand: Ctrl+C in each terminal. For copies started in the background:
```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess }
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process
```

## Logs

`deploy.bat` shows the log live. It is also saved in `data\logs\jewellery-demo.log`
(a new file every 10 MB, the last 10 are kept). A normal reply looks like this:

```text
INFO | chat 1 | Message received: text, 47 characters, language en. Reply queued
INFO | chat 1 | AI answered in 3.3s: action show_items, language en, 3 item(s), ...
INFO | chat 1 | Reply sent in 0.4s
```

Search for `WARNING` or `ERROR` to find a problem; common WhatsApp errors say what to do.
`chat 1` is the number of the conversation. For more detail set `LOG_LEVEL=DEBUG` in `.env`
and restart. Logs never contain message text, names, phone numbers, tokens or keys.

## If it doesn't reply

- http://127.0.0.1:8000/healthz should show `ok`. The admin panel shows STOP/human-paused chats and errors.
- Token error (`provider_http_401` in the panel): generate a new token, replace it in `.env`, restart Terminal 1.
- Nothing arrives at all: the webhook or the override (step 6) still points at an old tunnel URL.
- Run checks: `uv run python -m app.cli doctor` and `uv run python -m pytest -q`.
