"""What makes one business demo different from another: its domain.json and catalogue.csv.

Everything here is data-driven, so a hospital, a jeweller or a sales team needs a new
knowledge folder and no new code.
"""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_MODEL_ITEMS = 60  # larger catalogues are narrowed to the closest items per message
UNAVAILABLE = {"sold", "out of stock", "unavailable", "inactive"}
PHOTO_NAME = re.compile(r"[\w-]{1,80}\.(?:jpe?g|png)", re.I)
CORE = {"id", "name", "category", "price", "availability", "photo"}


class DomainField(BaseModel):
    """One thing the assistant should learn about an enquiry (shape, budget, department...)."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")
    label: str = Field(min_length=1, max_length=40)
    report: bool = False  # show "most asked" for this field in Reports


class Domain(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(default="", max_length=400)
    fields: list[DomainField] = Field(default_factory=list, max_length=20)
    card_fields: list[str] = Field(default_factory=list, max_length=10)
    # list: exact catalogue price. range: +/- range_percent. hidden: the team quotes.
    price_rule: Literal["list", "range", "hidden"] = "list"
    range_percent: int = Field(default=10, ge=1, le=50)
    negotiation_handoff: bool = False
    sample_prompts: list[tuple[str, str]] = Field(default_factory=list, max_length=8)


@dataclass
class Item:
    id: str
    name: str
    category: str = ""
    price: float | None = None
    availability: str = ""
    photo: str = ""
    attributes: dict[str, str] = field(default_factory=dict)

    @property
    def available(self) -> bool:
        return self.availability.casefold() not in UNAVAILABLE

    def words(self) -> set[str]:
        parts = [self.id, self.name, self.category, *self.attributes.values()]
        return words(" ".join(parts))


def words(text: str) -> set[str]:
    found = set(re.findall(r"[^\W_]+", text.casefold()))
    return found | {w[:-1] for w in found if len(w) > 3 and w.endswith("s")}


def load_domain(directory: Path) -> Domain:
    path = directory / "domain.json"
    return (
        Domain.model_validate(json.loads(path.read_text(encoding="utf-8")))
        if path.exists()
        else Domain()
    )


def load_items(directory: Path) -> list[Item]:
    """Read catalogue.csv (an Excel or Google Sheets export). Extra columns become attributes."""
    path = directory / "catalogue.csv"
    if not path.exists():
        return []
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    columns = [(c or "").strip() for c in rows.fieldnames or []]
    if not {"id", "name"} <= set(columns):
        raise ValueError("catalogue.csv needs at least the columns id and name.")
    items, seen = [], set()
    for number, raw in enumerate(rows, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if isinstance(v, str)}
        if not any(row.values()):
            continue
        if not row.get("id") or not row.get("name") or row["id"].casefold() in seen:
            raise ValueError(f"catalogue.csv line {number}: a unique id and a name are required.")
        seen.add(row["id"].casefold())
        price = re.sub(r"[₹,\s]", "", row.get("price", ""))
        if price and not re.fullmatch(r"\d+(?:\.\d+)?", price):
            raise ValueError(f"catalogue.csv line {number}: price must be a number.")
        photo = row.get("photo", "")
        if photo and not photo.startswith("https://"):
            if not PHOTO_NAME.fullmatch(photo) or not (directory / "photos" / photo).is_file():
                raise ValueError(
                    f"catalogue.csv line {number}: photo must be an https:// link or the name "
                    "of a .jpg or .png file in this pack's photos folder."
                )
            photo = f"{directory.name}/photos/{photo}"
        items.append(
            Item(
                id=row["id"],
                name=row["name"],
                category=row.get("category", ""),
                price=float(price) if price else None,
                availability=row.get("availability", ""),
                photo=photo,
                attributes={k: v for k, v in row.items() if k and k not in CORE and v},
            )
        )
    return items


def closest(items: list[Item], text: str, limit: int) -> list[Item]:
    """Available items ranked by shared words with the text (stable catalogue order)."""
    wanted = words(text)
    pool = [i for i in items if i.available]
    return sorted(pool, key=lambda i: -len(wanted & i.words()))[:limit]
