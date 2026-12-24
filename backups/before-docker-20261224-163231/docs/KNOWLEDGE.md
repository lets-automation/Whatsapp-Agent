# Maintain company information

The initial content pack uses the owner's explicit description from this project
and the public contact details at https://letsautomation.com/. It contains no
prices, website performance figures or inferred project promises.

Edit `knowledge/company.md`, `services.md`, `faqs.md` and `case-studies.md` as the
owner approves new information. Each file records an owner, date and version.
Update the approval date, version and source notes in `manifest.json` too. Public
contact fields in that manifest are used for exact email/phone replies. Restart
the server to load changes, then run `uv run python -m app.cli doctor`.

The total Markdown content is capped at 40,000 characters. There is no automatic
website scraping at runtime and no private client-document ingestion. Keep the
catalogue concise; add a retrieval layer only when a larger corpus requires it.

## Prices

Keep `knowledge/pricing.json` as `[]` while no pricing is approved. If you want to
prepare a record for later approval, use this structure without guessing amounts:

```json
[
  {
    "id": "whatsapp-assistant",
    "service": "WhatsApp assistant",
    "currency": "INR",
    "minimum": null,
    "maximum": null,
    "approved_for_sharing": false,
    "approved_by": null,
    "approved_at": null,
    "valid_until": null,
    "version": "draft-1",
    "inclusions": [],
    "recurring_costs": []
  }
]
```

For publication, the owner supplies actual finite nonnegative amounts, accurate
scope and recurring costs, an approver, approval date, validity end date and
version, and sets `approved_for_sharing` to true. Dates use `YYYY-MM-DD`. IDs must
be unique. Missing fields/amounts, inverted ranges, expired dates, future approval
dates or false approval keep the price unavailable. Structurally invalid JSON
or invalid field types fail startup rather than allowing a partial quotation.

The model can select an eligible record ID but cannot set an amount or negotiate.
The backend renders the service name, amount range, inclusions, recurring costs,
validity and scope caveat. An overlong quotation is withheld rather than truncated.
Owner-written service/scope strings retain their wording across languages;
prepare approved localized records if translated commercial terms are needed.

## Business domains (jewellery, hospital, sales...)

Each demo is one `knowledge*` folder. The dashboard's **Active demo** selector switches
between them without a restart, and the choice is remembered. AI chats start afresh, and
one domain's enquiries never show in another.

Ready now: `knowledge` (Lets Automation), `knowledge-jewellery` (rings and necklaces) and
`knowledge-diamonds` (loose certified diamonds). The last two are sample data with sample pictures.

To add one, for example a hospital:

1. Copy `knowledge-jewellery` to `knowledge-hospital`.
2. In `manifest.json`, set `company_name`, `pack_label` (the name in the selector),
   `public_contact`, and the approval fields. Keep `"system_prompt": "prompts/assistant.txt"`,
   which works for any business.
3. Rewrite `company.md`, `services.md`, `faqs.md`, `case-studies.md`, `pricing.json` and
   `copy.json` (welcome, visit and handover wording). No jewellery text may remain.
4. Edit `domain.json`:

| Setting | Meaning |
|---|---|
| `role` | One or two sentences on what the business is and who writes to it |
| `fields` | What to learn from each customer (`key`, `label`); `"report": true` adds a "Most asked" card. A hospital might use department, doctor and preferred date |
| `card_fields` | Catalogue columns shown on an item card, in order |
| `price_rule` | `list` (exact price), `range` (plus or minus `range_percent`) or `hidden` (the team quotes) |
| `negotiation_handoff` | `true` hands discount and final-price requests to the team |
| `sample_prompts` | "Try as customer" buttons, as `[label, message]` |

5. Fill in `catalogue.csv`, or delete it if there is nothing to list. Excel and Google Sheets
   can export it (CSV UTF-8). `id` and `name` are required; `category`, `price`,
   `availability` and `photo` are optional. `photo` is a file name from the domain's
   `photos` folder (such as `R101.jpg`; .jpg or .png, under 5 MB) or an https link. Up to
   three pictures are sent after each reply that shows items. Any other column becomes a
   detail the assistant can match. Items marked Sold, Out of stock, Unavailable or Inactive
   are not offered. Give a column the same name as its `fields` key so stated needs are enforced.
6. Refresh the dashboard and choose the domain. After later edits, press **Reload** in Settings.

For a hospital, `faqs.md` must say clearly what goes to staff (symptoms, emergencies, medicine
questions), and the hospital should approve it. Nothing in the code blocks medical advice.
