"""Deterministic visit/appointment booking context.

The AI model never confirms or reads back a booking: these helpers understand a
customer's preferred day/time, save it on the booking and answer "is my slot booked?"
from the real status the team set in the dashboard.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from app import policy

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WD = (
    r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?"
    r"|sat(?:urday)?|sun(?:day)?)"
)
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_AMPM = r"(a\.?\s?m\.?|p\.?\s?m\.?)"

DAY_AFTER = re.compile(r"\bday after (?:tomorrow|tmrw|tmr)\b|\bparso\b|परसों|પરમ\s?દિવસે?", re.I)
TOMORROW = re.compile(r"\bt[ou]?m+[oa]?r+o?w?\b|\bkal\b|\bkale\b|कल|કાલે?", re.I)
TODAY = re.compile(r"\b(today|tonight|aaj|aje)\b|आज|આજે?", re.I)
WEEKDAY = re.compile(r"\b(?:(next|this|coming)\s+)?" + _WD + r"\b", re.I)
WEEKEND = re.compile(r"\b(?:(next|this|coming)\s+)?weekends?\b", re.I)
WEEKDAYS_ANY = re.compile(r"\b(?:any\s+)?week\s?days?\b", re.I)
WEEK = re.compile(r"\b(next|this|coming)\s+week\b", re.I)
DAY_MONTH = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?" + _MONTH + r"(?![a-z])(?!\s+be\b)", re.I
)
MONTH_DAY = re.compile(r"\b" + _MONTH + r"\s*(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
NUMERIC_DATE = re.compile(
    r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b(?!\s*(?:ct|cts|carat))|\b(\d{1,2})-(\d{1,2})-(\d{2,4})\b"
)
ORDINAL = re.compile(r"\bon\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", re.I)

TIME_RANGE = re.compile(
    r"\b(?:between\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*" + _AMPM + r"?\s*(?:-|–|to|and)\s*"
    r"(\d{1,2})(?:[:.](\d{2}))?\s*" + _AMPM + r"(?![a-z])",
    re.I,
)
TIME_AMPM = re.compile(
    r"\b(?:(after|before|around|by|at|from|till|until|about|post)\s+)?"
    r"(\d{1,2})(?:[:.](\d{2}))?\s*(?:" + _AMPM + r"|o'?\s?clock|baje|बजे|વાગ્યે)(?![a-z])",
    re.I,
)
TIME_24H = re.compile(
    r"\b(?:(after|before|around|by|at|from)\s+)?([01]?\d|2[0-3]):([0-5]\d)\b", re.I
)
# A bare hour needs a qualifier, and must not be a carat weight, a price or a quantity.
TIME_BARE = re.compile(
    r"\b(after|before|around|by|at|post)\s+(\d{1,2})(?!\s*(?:ct|carat|k\b|kt|g\b|gm|grams?|lakh|lac|%|/|\d))\b",
    re.I,
)
PART_OF_DAY = [
    (re.compile(r"\b(?:late\s+)?morning\b|\bsubah\b|सुबह|સવારે?", re.I), "morning"),
    (re.compile(r"\bafter\s?noon\b|\bdopahar\b|दोपहर|બપોરે?", re.I), "afternoon"),
    (re.compile(r"\b(?:lunch\s?time|noon|midday)\b", re.I), "around noon"),
    (re.compile(r"\bevening\b|\bshaam\b|\bsham\b|शाम|સાંજે?", re.I), "evening"),
    (re.compile(r"\bnight\b|\braat\b|रात|રાત્રે?", re.I), "evening"),
]
GREETING = re.compile(r"\bgood\s+(?:morning|afternoon|evening|night)\b", re.I)
BOOKING_NOUN = re.compile(
    r"\b(?:slot|booking|visit|appointment|meeting)\b|स्लॉट|बुकिंग|અપોઇન્ટમેન્ટ|સ્લોટ|બુકિંગ", re.I
)
FLEXIBLE = re.compile(
    r"\b(?:i\s*a?m|i'm|im|we\s+are|we're)\s+(?:totally\s+|fully\s+|quite\s+)?(?:free|available|flexible|open)\b"
    r"|\bany\s?(?:time|day|slot)\b|\bwhenever\b|\bflexible\b|\banything works\b|\bany of (?:these|those)\b"
    r"|\bkoi\s+bhi\b|\bkabhi\s+bhi\b|कभी भी|कोई भी|ક્યારેય પણ|કોઈ પણ",
    re.I,
)

STATUS_QUESTION = re.compile(
    r"\b(?:is|was|has|have|did|does)\b.{0,30}\b(?:slot|booking|visit|appointment|meeting)\b.{0,25}"
    r"\b(?:booked|confirmed|fixed|done|scheduled|accepted|approved|final(?:ised|ized)?)\b"
    r"|\bis\s+it\s+(?:booked|confirmed|fixed)\b"
    r"|\b(?:booked|confirmed|fixed|done|scheduled)\s+or\s+not\b"
    r"|\b(?:book|confirm|fix)\b.{0,25}\bor\s+not\b"
    r"|\b(?:did|have|has)\s+(?:you|u|your team|the team|they)\s+(?:booked|confirmed|fixed|scheduled|book|confirm)\b"
    r"|\b(?:status|update|news)\b.{0,20}\b(?:slot|booking|visit|appointment|meeting|request)\b"
    r"|\b(?:slot|booking|visit|appointment|meeting)\b.{0,15}\b(?:status|confirmed\s*\?|booked\s*\?)"
    r"|^\s*(?:is\s+it\s+|it'?s\s+)?(?:booked|confirmed)\s*\??\s*$"
    r"|बुक\s*(?:हुआ|हो गया|हुई)|कन्फर्म\s*(?:हुआ|हो गया|हुई)|book\s+(?:hua|ho\s?gaya|hui)|confirm\s+(?:hua|ho\s?gaya|hui)"
    r"|બુક\s*(?:થયું|થઈ|થયો)|કન્ફર્મ\s*(?:થયું|થઈ|થયો)",
    re.I,
)
# Asks that are about something else even though they mention a slot.
_NOT_STATUS = re.compile(r"\b(?:cancel|reschedule|change|move|shift)\b", re.I)

ACTIVE = {"requested", "confirmed"}
FLEXIBLE_ONLY = "Flexible / any time"
ASK_TIME_KEYS = (
    "meeting_saved",
    "booking_status_needs_time",
    "booking_status_none",
    "booking_status_completed",
    "booking_status_cancelled",
)


def asks_status(text: str) -> bool:
    return bool(STATUS_QUESTION.search(text)) and not _NOT_STATUS.search(text)


def mentions_booking(text: str) -> bool:
    return bool(BOOKING_NOUN.search(text))


def is_flexible(text: str) -> bool:
    return bool(FLEXIBLE.search(text))


@dataclass
class When:
    said: str  # what we read back to the customer, e.g. "tomorrow after 2 PM"
    stored: str  # what the team sees, e.g. "tomorrow after 2 PM (Tue 15 Dec)"
    flexible: bool = False


def _ampm(value: str | None) -> str:
    return "" if not value else ("AM" if value.strip().lower().startswith("a") else "PM")


def _clock(hour: str, minute: str | None, ampm: str | None) -> str:
    text = str(int(hour)) + (f":{minute}" if minute and minute != "00" else "")
    suffix = _ampm(ampm)
    return f"{text} {suffix}".strip()


def _time(text: str) -> str | None:
    if m := TIME_RANGE.search(text):
        start_suffix = _ampm(m.group(3))
        end_suffix = _ampm(m.group(6))
        start = _clock(m.group(1), m.group(2), m.group(3))
        end = _clock(m.group(4), m.group(5), m.group(6))
        if not start_suffix or start_suffix == end_suffix:
            start = start.removesuffix(" " + end_suffix) if start_suffix else start
            return f"between {start} and {end}"
        return f"between {start} and {end}"
    if m := TIME_AMPM.search(text):
        qualifier = (m.group(1) or "").lower().replace("post", "after")
        ampm = m.group(4)
        if not ampm:
            # "5 baje shaam" / "5 o'clock in the evening": the part of day settles AM/PM.
            part = next((label for pattern, label in PART_OF_DAY if pattern.search(text)), None)
            ampm = {"morning": "am", "afternoon": "pm", "evening": "pm"}.get(part or "")
        clock = _clock(m.group(2), m.group(3), ampm)
        if not ampm:
            clock += " o'clock"
        return f"{qualifier} {clock}".strip()
    if m := TIME_24H.search(text):
        qualifier = (m.group(1) or "").lower()
        return f"{qualifier} {int(m.group(2))}:{m.group(3)}".strip()
    if m := TIME_BARE.search(text):
        hour = int(m.group(2))
        if 1 <= hour <= 12:
            qualifier = m.group(1).lower().replace("post", "after")
            return f"{qualifier} {hour}"
    for pattern, label in PART_OF_DAY:
        if pattern.search(text):
            return label
    return None


def _year_for(day: int, month: int, today: date) -> date | None:
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate >= today:
            return candidate
    return None


def _day(text: str, today: date) -> tuple[str | None, date | None]:
    if DAY_AFTER.search(text):
        return "day after tomorrow", today + timedelta(days=2)
    if m := TODAY.search(text):
        return ("tonight" if (m.group(1) or "").lower() == "tonight" else "today"), today
    if TOMORROW.search(text):
        return "tomorrow", today + timedelta(days=1)
    for pattern, order in ((DAY_MONTH, (1, 2)), (MONTH_DAY, (2, 1))):
        if m := pattern.search(text):
            day, month = int(m.group(order[0])), MONTHS.index(m.group(order[1])[:3].lower()) + 1
            when = _year_for(day, month, today)
            if when:
                return f"{when.day} {when:%b}", when
    if m := NUMERIC_DATE.search(text):
        day, month = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(5))
        if 1 <= int(month) <= 12:
            when = _year_for(int(day), int(month), today)
            if when:
                return f"{when.day} {when:%b}", when
    if m := WEEKDAY.search(text):
        prefix, name = (m.group(1) or "").lower(), m.group(2).lower()
        index = next(i for i, d in enumerate(WEEKDAYS) if d.startswith(name[:3]))
        ahead = (index - today.weekday()) % 7 or 7
        when = today + timedelta(days=ahead)
        label = WEEKDAYS[index].capitalize()
        return (f"next {label}" if prefix == "next" else label), when
    if m := WEEKEND.search(text):
        prefix = (m.group(1) or "this").lower()
        return f"{'next' if prefix == 'next' else 'this'} weekend", None
    if WEEKDAYS_ANY.search(text):
        return "a weekday", None
    if m := WEEK.search(text):
        return f"{'next' if m.group(1).lower() == 'next' else 'this'} week", None
    if m := ORDINAL.search(text):
        day = int(m.group(1))
        for offset in range(0, 62):
            candidate = today + timedelta(days=offset)
            if candidate.day == day:
                return f"{candidate.day} {candidate:%b}", candidate
    return None, None


def parse_when(text: str, now: float, utc_offset_minutes: int = 330) -> When | None:
    """Read a preferred day and/or time from a customer's message, or None."""
    local = datetime.fromtimestamp(now, timezone(timedelta(minutes=utc_offset_minutes)))
    today = local.date()
    text = GREETING.sub(" ", text)
    day, resolved = _day(text, today)
    clock = _time(text)
    flexible = is_flexible(text)
    if not day and not clock:
        if not flexible:
            return None
        return When("any time that suits the team", FLEXIBLE_ONLY, True)
    # The team reads this later, so relative days also carry the actual date.
    if resolved and day and day[0].isdigit():
        day_stored = f"{resolved:%a} {day}"  # Tue 15 Dec
    elif resolved and any(day.lower().endswith(name) for name in WEEKDAYS):
        day_stored = f"{day} ({resolved.day} {resolved:%b})"  # Saturday (19 Dec)
    elif resolved:
        day_stored = f"{day} ({resolved:%a} {resolved.day} {resolved:%b})"  # tomorrow (Tue 15 Dec)
    else:
        day_stored = day
    any_time = flexible and not clock
    said = " ".join(part for part in (day, clock) if part) + (", any time" if any_time else "")
    stored = " ".join(part for part in (day_stored, clock) if part) + (
        ", any time" if any_time else ""
    )
    return When(said, stored, any_time)


VISIT_TALK = re.compile(
    r"\b(?:visit|appointment|slot|showroom|booking|which day|what time|when would)\b"
    r"|विज़िट|अपॉइंटमेंट|शोरूम|મુલાકાત|એપોઇન્ટમેન્ટ|શોરૂમ",
    re.I,
)


def talking_about_visit(history: list[dict]) -> bool:
    """True when the bot's latest message (from any source, AI included) was about a visit."""
    last = next(
        (m for m in reversed(history) if m["direction"] == "outgoing" and m.get("text")), None
    )
    return bool(last and VISIT_TALK.search(last["text"]))


def asked_for_time(history: list[dict]) -> bool:
    """True when the bot's latest message to this customer asked for a day/time."""
    last = next(
        (m for m in reversed(history) if m["direction"] == "outgoing" and m.get("text")), None
    )
    if not last:
        return False
    for key in ASK_TIME_KEYS:
        for language in ("en", "hi", "gu"):
            asked = policy.copy(key, language)
            if asked and asked in last["text"]:
                return True
    return False


def state(store, contact_id: int) -> dict:
    """The contact's real booking state, as the team sees it in the dashboard."""
    row = store.one(
        """SELECT l.next_step,COALESCE(k.booking_state,'') AS booking_state,s.preferred
        FROM contacts c LEFT JOIN leads l ON l.contact_id=c.id
        LEFT JOIN crm k ON k.contact_id=c.id LEFT JOIN booking_slots s ON s.contact_id=c.id
        WHERE c.id=?""",
        (contact_id,),
    )
    if not row or not row["next_step"]:
        return {"state": "none", "preferred": None}
    return {"state": row["booking_state"] or "requested", "preferred": row["preferred"]}


def status_reply(booking: dict, language: str) -> str:
    current, preferred = booking["state"], booking.get("preferred")
    if current == "requested":
        if preferred:
            return policy.copy("booking_status_requested", language).replace("{when}", preferred)
        return policy.copy("booking_status_needs_time", language)
    if current == "confirmed":
        key = "booking_status_confirmed" if preferred else "booking_status_confirmed_no_time"
        return policy.copy(key, language).replace("{when}", preferred or "")
    if current in {"completed", "cancelled"}:
        return policy.copy(f"booking_status_{current}", language)
    return policy.copy("booking_status_none", language)
