# Run the Lets Automation WhatsApp agent

> Easiest way: run `deploy.bat`, which uses Docker. See "Docker" in `RUN_DEMO.md`. The steps
> below start each part by hand, without Docker.

## What is connected now

- Meta test sending number: **+1 555 643 8758**. Only Meta-approved test recipients can use this test setup.
- Your business number **+91 76002 40065 is not connected as the API sending number**.
- A real WhatsApp message, Gemini answer, and delivery/read confirmation passed with the test number.
- Automatic replies are now configured. Restart the agent to load this change.
- The last live check found the saved Meta token expired (error 190/463). Generate
  a fresh token in Meta and save it as `WHATSAPP_ACCESS_TOKEN` in `.env` before
  restarting and reconnecting. Do not paste the token into chat.

The desired company-number behavior is prepared in the code: a new customer sends
"Hi" or a services question, and the assistant answers with approved company
information without requiring DEMO. This starts working on the company number only
after Meta connects that number and supplies its actual API IDs.

## Start the project

Open VS Code's **Terminal → New Terminal**. Use PowerShell.

### Terminal 1 — agent

```powershell
Set-Location -LiteralPath 'F:\Ashish\Whatsapp Agent'
.\Start-Demo.ps1
```

Wait for `Uvicorn running on http://127.0.0.1:8000`. Keep this terminal open.
Open http://127.0.0.1:8000 to view chats. Unlock it with `ADMIN_TOKEN` from your
private `.env` file. Do not send this token to customers or paste it into chat.

If PowerShell blocks scripts, first run this in that terminal:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
```

### Terminal 2 — free public tunnel

```powershell
Set-Location -LiteralPath 'F:\Ashish\Whatsapp Agent'
.\Start-Tunnel.ps1
```

Keep this terminal open too. The script saves its temporary public address in
`data/tunnel-url.txt`. A URL alone does not prove the tunnel is reachable; the
connection command below checks the webhook.

### Terminal 3 — connect Meta to the current tunnel

For the current **Meta test number**, run:

```powershell
Set-Location -LiteralPath 'F:\Ashish\Whatsapp Agent'
uv run python -m scripts.connect_meta --expected-number 15556438758
```

If verification passes, connect the callback:

```powershell
uv run python -m scripts.connect_meta --expected-number 15556438758 --apply
```

The command uses secrets privately from `.env`. It changes only the configured
WhatsApp account's callback override, preserving the app-wide callback. It sends
no WhatsApp message. It checks the API sending number against the number supplied
on the command line so a mistaken account configuration fails before changing it.
This uses Meta's [documented callback override](https://www.postman.com/meta/whatsapp-business-platform/request/un84tul/override-callback-url).

Repeat this connection step whenever you restart the tunnel and get a new URL.
Do not start a second agent or second tunnel when the existing terminals are running.

## Test automatic replies

In Meta → Assistant → WhatsApp → Step 1: Try it out, select/add and verify your
phone as a test recipient. Generate a token on that page if its Send message
button requests one. Send the test message, then reply from your phone with:

```text
Hi, what services do you offer?
```

With `BOT_DEFAULT_ENABLED=true`, DEMO is no longer required. The first answer
identifies the AI assistant and explains HUMAN/STOP. The assistant uses approved
knowledge; it does not invent prices or promise that a meeting is booked.

## Automatic-reply settings

These values are already saved in your private `.env`:

```dotenv
BOT_DEFAULT_ENABLED=true
AUTO_REPLY_LIMIT=100
```

Automatic sessions last 24 hours and allow at most 100 replies per customer in
that session. A fresh message after expiry starts a new session unless the chat
is stopped or assigned to a human. The backend also checks the 24-hour inbound
reply window before sending. This is a bounded assistant, not unlimited replies.

- `STOP`: pauses replies; later ordinary messages do not restart the bot.
- `HUMAN`: pauses automation for your team. Human takeover stays paused.
- Resume/reset a selected conversation using the private console when appropriate.
- `BOT_DEFAULT_ENABLED=false`: restores the original DEMO-only behavior.
- Media receives a text-only support response; this agent does not understand voice notes or images.

After changing `.env`, press Ctrl+C **in Terminal 1 only**, then run
`.\Start-Demo.ps1` again. Leave Terminal 2 running so its URL stays the same.

## Useful commands

Run these in a third terminal from the project directory:

```powershell
# Check configuration without printing credentials or making paid API calls
uv run python -m app.cli doctor

# Pause all automatic conversations
uv run python -m app.cli off

# Allow new conversations again (paused chats stay paused)
uv run python -m app.cli on

# Show saved enquiries locally
uv run python -m app.cli leads

# Export saved enquiries
uv run python -m app.cli export .\data\leads.csv

# Back up the current conversation database
uv run python -m app.cli backup .\data\conversation-backup.sqlite3

# Run offline automated tests
uv run python -m pytest -q
```

## Make it answer on +91 76002 40065

This is the remaining account-setup step. Setting a phone number in `.env` cannot
register it with Meta. Your earlier registration screen reported that the number
already belongs to a WhatsApp account and asked for migration/disconnection.

On 30 November 2026, you selected **direct Meta, API-only** for
+91 76002 40065. This supersedes the earlier requirement to keep that number
working in the WhatsApp Business phone app. The migration has not been performed.

Migration sequence:

1. Check whether the previous Kapso Coexistence connection still exists, and
   identify the WhatsApp account that currently owns the number in Meta Business
   Settings. Resolve any existing provider connection before attempting a fresh
   registration; do not delete a WABA or remove assets blindly.
2. Export important chats and save needed media before phone-app account deletion.
   Exports are reference copies, not a backup that can be imported into this agent.
3. Prepare the destination Meta app, its account access and credentials. The saved
   configuration still points to the old test number. Do not replace its IDs with
   unverified IDs from old screenshots.
4. When the destination setup and provider status are confirmed, delete the phone-app
   account from the primary phone only if you accept the irreversible loss described
   by WhatsApp. Deletion removes history, group membership and the Google backup;
   uninstalling the app does not release its registration.
5. Add the number to the destination WhatsApp account and verify ownership through
   Meta. Complete Cloud API registration using POST /PHONE_NUMBER_ID/register with
   the correct access token and a private six-digit two-step verification PIN.
   This PIN is different from the SMS ownership-verification code.
6. Configure the project with the verified company phone ID, WABA, matching app
   secret and valid access token; subscribe the webhook and meet the app's live
   messaging requirements. Test receipt, reply and delivery from another number.

Official references:
- https://faq.whatsapp.com/2138577903196467/?cms_platform=android
- https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/registration/

There may be a service interruption between deletion and API activation. No
registration completion time or approval is guaranteed. Old phone-app chats do
not automatically appear in the project's inbox.

Before this number can answer arbitrary new customers, Meta must complete its
production onboarding. Then configure the **real** phone-number ID, WABA ID and
appropriate access token. Use a separate `data/company.sqlite3` database and set
`COMPANY_WHATSAPP_NUMBER=917600240065`. That last setting controls the invitation
link; the sending identity comes from Meta's phone-number ID and token.

Restart the agent and verify the production sending number before connecting:

```powershell
# Only AFTER Meta has connected the actual company number and .env has its real IDs
uv run python -m scripts.connect_meta --expected-number 917600240065
uv run python -m scripts.connect_meta --expected-number 917600240065 --apply
```

Complete the production requirements Meta shows for your account. Verify from a
different customer's number before announcing the company bot as live. The current
test-number success does not prove production-number activation.

## If it stops replying

1. Keep the computer awake, online, and both terminals running.
2. Check the agent at http://127.0.0.1:8000/healthz.
3. Check the console for STOP, human takeover, reply caps or worker errors.
4. If Meta rejects the token, generate a fresh one and replace only
   `WHATSAPP_ACCESS_TOKEN` privately in `.env`; restart Terminal 1. Meta's token
   field on its website is separate from this file.
5. After a tunnel restart, run the connection commands again using its new URL.

The free tunnel is suitable for testing. Availability depends on this computer
and connection. Gemini billing and any applicable Meta messaging charges are
separate; the free tunnel does not make those services free.
