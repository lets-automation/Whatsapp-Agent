import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

from app import policy
from app.policy import copy


class Price(BaseModel):
    id: str
    service: str
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    minimum: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    maximum: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    approved_for_sharing: bool = False
    approved_by: str | None = None
    approved_at: date | None = None
    valid_until: date | None = None
    version: str
    inclusions: list[str]
    recurring_costs: list[str]

    def approved(self, today: date) -> bool:
        return bool(
            self.approved_for_sharing
            and self.approved_by
            and self.version
            and self.approved_at
            and self.valid_until
            and self.minimum is not None
            and self.maximum is not None
            and self.approved_at <= today <= self.valid_until
            and self.maximum >= self.minimum
        )


class Knowledge:
    def __init__(self, directory: Path, apply_copy: bool = True):
        self.directory = directory
        self.manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.text = "\n\n".join(
            (directory / name).read_text(encoding="utf-8")
            for name in ("company.md", "services.md", "faqs.md", "case-studies.md")
        )
        if len(self.text) > 40000:
            raise ValueError("Company knowledge must stay under 40,000 characters for this demo.")
        self.prices = [
            Price.model_validate(x)
            for x in json.loads((directory / "pricing.json").read_text(encoding="utf-8"))
        ]
        if len({p.id for p in self.prices}) != len(self.prices):
            raise ValueError("Price record IDs must be unique.")
        # Optional per-pack wording (welcome, visit confirmation, price caveat...).
        copy_file = directory / "copy.json"
        pack = json.loads(copy_file.read_text(encoding="utf-8")) if copy_file.exists() else {}
        if not apply_copy:  # inspect a pack without changing the bot's active wording
            return
        policy.configure(
            self.manifest.get("company_name"),
            pack.get("copy"),
            pack.get("allow_plain_numbers", False),
        )

    @property
    def approved(self) -> bool:
        try:
            return bool(
                self.manifest.get("approved") is True
                and self.manifest.get("approved_by")
                and self.manifest.get("version")
                and date.fromisoformat(self.manifest["approved_at"]) <= date.today()
            )
        except (KeyError, TypeError, ValueError):
            return False

    def available_prices(self) -> list[dict]:
        return [p.model_dump(mode="json") for p in self.prices if p.approved(date.today())]

    def contact_reply(self, language: str) -> str:
        if not self.approved or not isinstance(self.manifest.get("public_contact"), dict):
            return copy("unknown", language)
        contact = self.manifest["public_contact"]
        headings = {
            "en": "You can reach {brand} here:",
            "hi": "आप {brand} से यहाँ संपर्क कर सकते हैं:",
            "gu": "તમે {brand} નો અહીં સંપર્ક કરી શકો છો:",
        }
        return (
            headings.get(language, headings["en"]).replace("{brand}", policy.BRAND)
            + "\n"
            + "\n".join(
                str(contact[k]) for k in ("website", "email", "phone", "location") if contact.get(k)
            )
        )

    def price_reply(self, price_id: str | None, language: str) -> str:
        today = date.today()
        approved = [p for p in self.prices if p.approved(today)]
        p = next((p for p in approved if p.id == price_id), None)
        if not approved:
            return copy("price", language)
        # Owner-approved strings are trusted; the model cannot write or change a price record.
        headings = {
            "en": (
                "Approved range",
                "Includes",
                "Recurring costs",
                "Valid until",
                "Approved price ranges",
            ),
            "hi": ("स्वीकृत सीमा", "शामिल", "आवर्ती शुल्क", "मान्य तिथि", "स्वीकृत मूल्य सीमा"),
            "gu": ("મંજૂર કિંમતની મર્યાદા", "સમાવેશ", "આવર્તક ખર્ચ", "માન્ય તારીખ", "મંજૂર કિંમત મર્યાદા"),
        }
        h = headings.get(language, headings["en"])
        caveat = copy("price_caveat", language)
        if not p:
            # No specific item chosen: list every approved range rather than refusing.
            lines = [f"• {x.service}: {self._range(x)}" for x in approved]
            until = min(x.valid_until for x in approved).isoformat()
            return f"{h[4]}:\n" + "\n".join(lines) + f"\n{h[3]}: {until}\n{caveat}"
        parts = [p.service, f"{h[0]}: {self._range(p)}"]
        if p.inclusions:
            parts.append(f"{h[1]}: {'; '.join(p.inclusions)}")
        if p.recurring_costs:
            parts.append(f"{h[2]}: {'; '.join(p.recurring_costs)}")
        parts += [f"{h[3]}: {p.valid_until.isoformat()}", caveat]
        return "\n".join(parts)

    @staticmethod
    def _range(p: Price) -> str:
        def amount(value: float) -> str:
            return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"

        if p.currency == "INR" and float(p.minimum).is_integer() and float(p.maximum).is_integer():
            return f"₹{indian(p.minimum)} – ₹{indian(p.maximum)}"
        return f"{p.currency} {amount(p.minimum)}–{amount(p.maximum)}"


def indian(value: float) -> str:
    """Indian digit grouping: 450000 -> 4,50,000."""
    digits = str(int(value))
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])
