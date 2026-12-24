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
