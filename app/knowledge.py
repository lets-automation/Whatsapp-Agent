import json
import re
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

from app import policy
from app.domain import MAX_MODEL_ITEMS, Item, closest, load_domain, load_items, words
from app.policy import copy

LIST_ITEMS = 5


def carats(text: str) -> float:
    found = re.search(r"\d+(?:\.\d+)?", text)
    return float(found[0]) if found else -1


def carat_range(key: str, value: str) -> tuple[float, float] | None:
    """ "1 ct" -> about 1; "1 to 1.5 carat", "above 2 ct" and "up to 1 ct" -> their limits."""
    if key != "carat":
        return None
    sizes = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", value)]
    if not sizes:
        return None
    if len(sizes) > 1:
        return min(sizes), max(sizes)
    if re.search(r"\b(?:above|over|more than|at least|minimum|from)\b|\+", value, re.I):
        return sizes[0], float("inf")
    if re.search(r"\b(?:under|below|up ?to|less than|max(?:imum)?)\b", value, re.I):
        return 0, sizes[0]
    return sizes[0] * 0.88, sizes[0] * 1.12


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
        self.domain = load_domain(directory)
        self.items = load_items(directory)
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

    def find_items(self, ids: list[str], limit: int = 3) -> list[Item]:
        """Real, available items for ids the model chose; unknown ids are ignored."""
        known = {i.id.casefold(): i for i in self.items if i.available}
        picked = dict.fromkeys(i.strip().casefold() for i in ids)
        return [known[i] for i in picked if i in known][:limit]

    def is_preference(self, key: str, value: str) -> bool:
        """False for values that choose nothing: "natural / lab-grown" or just "diamond"."""
        if key in {"piece", "category", "budget"} or re.search(r"\d", value):
            return True
        said = words(value)
        if said and said <= set().union(*(words(i.category) for i in self.items)):
            return False
        column = [words(i.attributes[key]) for i in self.items if key in i.attributes]
        kinds = {frozenset(c) for c in column}
        return len(kinds) < 2 or not all(c & said for c in column)

    def settle(self, saved: dict[str, dict], needs: list) -> tuple[list, set[str]]:
        """Drop the old item's details when the customer moves to another kind of item.

        "Oval ring" then "necklaces under 1 lakh" must not keep looking for oval.
        Returns the needs to use and the saved keys to forget.
        """
        details = {key for item in self.items for key in item.attributes}
        kinds = set().union(*(words(i.category) for i in self.items))
        old = next((saved[k] for k in ("piece", "category") if k in saved), None)
        if not old:
            return needs, set()
        since = old["message_id"]
        needs = [
            n
            for n in needs
            if n.message_id >= since or n.key not in details | {"piece", "category"}
        ]
        new = next((n for n in needs if n.key in {"piece", "category"}), None)
        before, after = words(old["value"]) & kinds, words(new.value) & kinds if new else set()
        if not before or not after or before & after:
            return needs, set()
        needs = [n for n in needs if n.message_id >= new.message_id or n.key not in details]
        return needs, details & set(saved)

    def fit(self, items: list[Item], needs: dict[str, str]) -> tuple[list[Item], bool]:
        """Hold the model's picks to what the customer stated: (items to show, exact match?).

        Over-budget items are dropped. For each stated need, items that match it push out
        those that don't; a need nothing matches makes the selection "closest", not exact.
        """
        budget = policy.amount_in(needs.get("budget", ""))
        if budget and self.domain.price_rule != "hidden":
            items = [i for i in items if i.price is None or i.price <= budget]
        exact = True
        for key, value in needs.items():
            if key != "budget" and (limits := carat_range(key, value)):
                low, high = limits
                near = [i for i in items if low <= carats(i.attributes.get(key, "")) <= high]
                items, exact = near or items, exact and bool(near or not items)
                continue
            if re.search(r"\bor (?:better|above|higher|more)\b|\+|\bminimum\b", value, re.I):
                continue  # "VS1 or better" is an order, not a word to look for
            # Single letters matter only for colour grades (D, E, F...).
            wanted = {w for w in words(value) if len(w) != 2 and not w.isdigit()}

            def said(item, key=key):
                return words(
                    item.category if key in {"piece", "category"} else item.attributes.get(key, "")
                )

            wanted &= set().union(*(said(i) for i in self.items))
            if not wanted or key == "budget" or not items:
                continue
            best = max(len(wanted & said(i)) for i in items)
            items = [i for i in items if len(wanted & said(i)) == best]
            either = re.search(r"\b(?:or|to)\b|[/-]", value) and key != "diamond_type"
            exact = exact and (best > 0 if either else best == len(wanted))
        return items, exact

    def sells(self, needs: dict[str, str]) -> bool:
        """False when the customer named a kind of item this business does not have."""
        kind = next((needs[k] for k in ("piece", "category") if k in needs), "")
        return not kind or any(words(kind) & words(i.category) for i in self.items)

    def choices(
        self, needs: dict[str, str], limit: int = LIST_ITEMS, seen=()
    ) -> tuple[list[Item], bool]:
        """A spread from lowest to highest price, new items first, for "show me the list"."""
        if not self.sells(needs):
            return [], True
        items, exact = self.fit([i for i in self.items if i.available], needs)
        items = [i for i in items if i.id not in seen] or items
        items = sorted(items, key=lambda i: i.price or 0)
        if len(items) > limit:
            step = (len(items) - 1) / (limit - 1)
            items = [items[round(n * step)] for n in range(limit)]
        return items, exact

    def photos(self, items: list[Item], limit: int = 3) -> list[tuple[str, str]]:
        """(photo, caption) for the first items that have one."""
        return [(i.photo, f"{i.name} ({i.id})") for i in items if i.photo][:limit]

    def price_for(self, price_id: str | None, text: str) -> str | None:
        """Keep a chosen price record only if the customer actually named that item."""
        record = next((p for p in self.prices if p.id == price_id), None)
        return price_id if record and words(record.service) & words(text) else None

    def model_items(self, text: str) -> list[dict]:
        """Catalogue rows for the model: all of a small catalogue, else the closest matches."""
        hidden = self.domain.price_rule == "hidden"
        return [
            {
                "id": i.id,
                "name": i.name,
                "category": i.category,
                "availability": i.availability,
                **i.attributes,
                **({} if hidden or i.price is None else {"price_inr": i.price}),
            }
            for i in closest(self.items, text, MAX_MODEL_ITEMS)
        ]

    def item_price(self, item: Item, language: str = "en") -> str:
        """What the pack's price rule allows the assistant to quote."""
        rule = self.domain.price_rule
        if item.price is None or rule == "hidden":
            return copy("item_price_on_request", language)
        if rule == "range":
            spread = item.price * self.domain.range_percent / 100
            low, high = (round(v, -2) for v in (item.price - spread, item.price + spread))
            return f"₹{indian(low)} – ₹{indian(high)}"
        return f"₹{indian(item.price)}"

    def items_reply(self, items: list[Item], intro: str | None, language: str) -> str:
        """Trusted item cards; the model only supplies the optional opening sentence."""
        blocks = [intro or copy("items_intro", language)]
        for i in items:
            details = [i.attributes[k] for k in self.domain.card_fields if i.attributes.get(k)]
            lines = [f"*{i.name}* ({i.id})", " · ".join(details)]
            lines.append(" · ".join(p for p in (self.item_price(i, language), i.availability) if p))
            blocks.append("\n".join(line for line in lines if line))
        return "\n\n".join([*blocks, copy("items_caveat", language)])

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
