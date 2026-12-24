# Diamond jewellery WhatsApp demo: how to run it

## What this is

| | |
|---|---|
| Stack | Python 3.12–3.14, FastAPI + Uvicorn, SQLite, `uv` for dependencies (`pyproject.toml`, `uv.lock`) |
| Entry point | `app.main:app` (Uvicorn, port 8000). `app/worker.py` processes messages in the same process |
| WhatsApp | Direct Meta Cloud API (`WHATSAPP_MODE=meta_cloud`). Webhook: `GET/POST /webhooks/whatsapp` |
| AI | `LLM_PROVIDER=gemini_paid` (gemini-2.5-flash, **paid Google billing**) or `mock` (offline, simulator only) |
| Admin panel | http://127.0.0.1:8000. Unlock with `ADMIN_TOKEN` from `.env`. Shows chats, takeover, manual replies and leads |
| Tunnel | Free Cloudflare quick tunnel: `data/tools/cloudflared.exe`, run by `Start-Tunnel.ps1` |
| Demo content | `knowledge-jewellery/` (sample store "NPJ Jewels", sample prices) and `prompts/jewellery-system.txt` |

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
Set-Location -LiteralPath 'D:\vs code\p work\whatsapp  agent'
.\Start-Jewellery-Demo.ps1
```
Wait for `Uvicorn running on http://127.0.0.1:8000`.

```powershell
# Terminal 2: the public tunnel. Keep it open; its URL changes every time it restarts.
Set-Location -LiteralPath 'D:\vs code\p work\whatsapp  agent'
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
   uv run python -m scripts.connect_meta --expected-number 15556620444          # read-only check
   uv run python -m scripts.connect_meta --expected-number 15556620444 --apply  # updates the override
   ```
   `--apply` changes your Meta configuration (the callback for this account only). It sends no
   messages. Repeat it whenever the tunnel URL changes.
7. From the tester phone, send **Hi** to the test number (+1 555 662 0444). The tester must
   message first: the bot only replies inside the 24-hour window the customer opens.

## Demo script (type these from the tester phone)

| Flow | Customer sends | What happens |
|---|---|---|
| Greeting | `Hi` | Store welcome + AI disclosure + HUMAN/STOP hint, then a question about what they're shopping for |
| Browse designs | `I'm looking for an engagement ring, something elegant` then `What's the difference between oval and round?` or `Do you have lab-grown diamonds?` | Gemini answers from the catalogue (shapes, settings, 18K/platinum, certification) and asks one follow-up |
| Prices | `What do solitaire rings cost?` or `price list please` | Trusted price card from `knowledge-jewellery/pricing.json` (e.g. ₹65,000 – ₹4,50,000) + gold-rate caveat. The AI can never invent a number |
| Book a visit | `I'd like to visit your showroom on Saturday evening` | "Visit request noted, not confirmed yet; a consultant will confirm." Saved in the admin panel › Enquiries as *Showroom visit requested* |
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
`pricing.json`; everything there is **sample data**. Wording for the welcome, visit and price
messages is in `knowledge-jewellery/copy.json`. Restart Terminal 1 after editing.

## Costs

- Meta test number, the Cloud API and the cloudflared quick tunnel: free.
- **Gemini (`LLM_PROVIDER=gemini_paid`) is billed to your Google project**: one small
  gemini-2.5-flash call per customer text message (HUMAN, STOP and contact-detail questions
  make no call). A demo of a few dozen messages costs very little, but it is not free.

## Stop

Ctrl+C in each terminal. For copies started in the background:
```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess }
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process
```

## If it doesn't reply

- http://127.0.0.1:8000/healthz should show `ok`. The admin panel shows STOP/human-paused chats and errors.
- Token error (`provider_http_401` in the panel): generate a new token, replace it in `.env`, restart Terminal 1.
- Nothing arrives at all: the webhook or the override (step 6) still points at an old tunnel URL.
- Run checks: `uv run python -m app.cli doctor` and `uv run python -m pytest -q`.
