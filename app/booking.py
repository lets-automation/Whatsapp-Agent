"""Deterministic visit/appointment booking context.

The AI model never confirms or reads back a booking: these helpers understand a
customer's preferred day/time, save it on the booking and answer "is my slot booked?"
from the real status the team set in the dashboard.
"""

import json
import re
import time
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
TOMORROW = re.compile(
    r"\bt[ou]?m+[oa]?r+o?w?\b|\bkal\b|\bkale\b"
    # Whole words only: कल is also the start of कलेक्शन (collection), and ગઈકાલે is yesterday.
    r"|(?<![\u0900-\u097f])कल(?![\u0900-\u097f])|(?<![\u0a80-\u0aff])(?:આવતી\s?)?કાલે?(?![\u0a80-\u0aff])",
    re.I,
)
TODAY = re.compile(
    r"\b(today|tonight|aaj|aje)\b|(?<![\u0900-\u097f])आज(?![\u0900-\u097f])|(?<![\u0a80-\u0aff])આજે?(?![\u0a80-\u0aff])",
    re.I,
)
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
    r"\b(?:slot|booking|visit|appointment|meeting)\b|स्लॉट|बुकिंग|विज़िट|विजिट|मुलाकात|अपॉइंटमेंट|મુલાકાત|એપોઇન્ટમેન્ટ|અપોઇન્ટમેન્ટ|સ્લોટ|બુકિંગ",
    re.I,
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

CANCEL = re.compile(r"\bcancel\b|\bcall off\b|रद्द|कैंसल|कैंसिल|રદ|કેન્સલ", re.I)
_CANCEL_QUESTION = re.compile(
    r"\b(?:don't|do not|never|if|how|policy|charges?|fees?)\b|मत|नहीं|નહીં|\bcan i cancel (?:later|anytime|any time)\b",
    re.I,
)
CHANGE = re.compile(
    r"\b(?:instead|reschedul\w*|change|move|shift|postpone|prepone|can we do|could we do|make it|how about|what about|rather)\b"
    r"|बदल|બદલ",
    re.I,
)
# "I can't come tomorrow" and "don't book a visit": the day in that clause is not a wish.
NEGATED = re.compile(
    r"(?:\b(?:can't|cant|cannot|can not|won't|unable to|not able to|not coming"
    r"|(?:don't|dont|do not)\s+(?:book|schedule|fix|arrange|confirm|want|need|come))\b"
    r"|नहीं|मत|નહીં|નથી|\bnahi\b)[^,.;!?]*",
    re.I,
)
YES = re.compile(
    r"^\W*(?:yes|yeah|yep|sure|ok|okay|please|yes please|haa?n?|haan ji|ha|हाँ|हां|जी|जी हाँ|હા|હા જી)\W*$",
    re.I,
)
# Words that may surround a plain day/time answer ("yes, tomorrow at 4 pm works for me").
_FILLER = set(
    "yes ok okay sure please at on in by around about after before from to the a an is it its it's i i'm im i'd "
    "i'll am are we will would can could come visit like want free any time day anytime flexible available works "
    "work fine good great then and or me my for us there next this coming th st nd rd o'clock clock baje thanks "
    "thank you let's lets do be so ko pe par".split()
)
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


def _offered_visit(history: list[dict]) -> bool:
    """True when our last message ended by offering a visit (the catalogue caveat)."""
    last = next((m["text"] for m in reversed(history) if m["direction"] == "outgoing"), "")
    offers = [policy.copy("items_caveat", x) for x in ("en", "hi", "gu")]
    return bool(VISIT_TALK.search(last)) and any(o.endswith("?") and o in last for o in offers)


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


# ---------------------------------------------------------------- store hours
DEFAULT_HOURS = "09:00-18:00"
HOURS = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
PENDING_SECONDS = 24 * 3600  # a half-finished booking chat is forgotten after a day
LEAD_MINUTES = 15  # a visit "today" must start at least this far ahead


def _setting(store, key: str, default: str) -> str:
    row = store.one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def hours(store) -> tuple[int, int]:
    """Visiting hours as minutes after midnight, from the dashboard setting."""
    m = HOURS.match(_setting(store, "visit_hours", DEFAULT_HOURS)) or HOURS.match(DEFAULT_HOURS)
    open_m, close_m = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    return (open_m, close_m) if open_m < close_m else (540, 1080)


def auto_confirm(store) -> bool:
    return _setting(store, "visit_auto_confirm", "true") == "true"


def fmt(minutes: int) -> str:
    """540 -> "9 AM", 870 -> "2:30 PM", 720 -> "12 PM"."""
    h, m = divmod(minutes, 60)
    suffix = "AM" if h < 12 else "PM"
    h = h % 12 or 12
    return f"{h}:{m:02d} {suffix}" if m else f"{h} {suffix}"


def hours_text(open_m: int, close_m: int) -> str:
    return f"{fmt(open_m)} to {fmt(close_m)}"


# ---------------------------------------------------------------- exact times
_OPEN_ENDED = {"after", "before", "from", "till", "until", "post", "by"}
BARE_TIME = re.compile(r"^\s*(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*[.!]?\s*$", re.I)


def _infer(h: int, m: int, open_m: int, close_m: int) -> int:
    """An hour said without AM/PM: pick the reading that falls inside visiting hours."""
    if h > 12:
        return h * 60 + m
    am, pm = (h % 12) * 60 + m, (h % 12 + 12) * 60 + m
    inside = [c for c in (am, pm) if open_m <= c < close_m]
    return inside[-1] if inside else pm


def _part_of_day(text: str) -> str | None:
    return next((label for pattern, label in PART_OF_DAY if pattern.search(text)), None)


def exact_time(text: str, open_m: int, close_m: int, bare_ok: bool) -> tuple[int | None, bool]:
    """(minutes after midnight, or None if no single time) and whether a time was mentioned.

    "2 pm", "at 2:30", "14:00", "5 baje shaam" are exact. "after 2 pm", "2-4 pm" and
    "evening" are mentioned but not exact, so the bot asks for a specific time.
    """
    text = GREETING.sub(" ", text)
    if TIME_RANGE.search(text):
        return None, True
    if m := TIME_AMPM.search(text):
        if (m.group(1) or "").lower() in _OPEN_ENDED:
            return None, True
        h, mi = int(m.group(2)), int(m.group(3) or 0)
        if mi > 59:
            return None, True
        if ampm := m.group(4):
            if not 1 <= h <= 12:
                return None, True
            return (h % 12 + (12 if ampm.lower().startswith("p") else 0)) * 60 + mi, True
        if h > 23:
            return None, True
        part = _part_of_day(text)
        if part == "morning" and h <= 12:
            return (h % 12) * 60 + mi, True
        if part in {"afternoon", "evening"} and h <= 12:
            return (h % 12 + 12) * 60 + mi, True
        return _infer(h, mi, open_m, close_m), True
    if m := TIME_24H.search(text):
        if (m.group(1) or "").lower() in _OPEN_ENDED:
            return None, True
        return _infer(int(m.group(2)), int(m.group(3)), open_m, close_m), True
    if m := TIME_BARE.search(text):
        if m.group(1).lower() in _OPEN_ENDED:
            return None, True
        h = int(m.group(2))
        return (_infer(h, 0, open_m, close_m), True) if 1 <= h <= 12 else (None, True)
    if bare_ok and (m := BARE_TIME.match(text)):
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if h <= 23 and mi <= 59:
            return _infer(h, mi, open_m, close_m), True
    if _part_of_day(text):
        return None, True
    return None, False


# ---------------------------------------------------------------- state
def state(store, contact_id: int, now: float | None = None, offset: int = 330) -> dict:
    """The contact's real booking state, as the team sees it in the dashboard.

    A confirmed visit whose time has gone by reads as "past". A visit asked for in another
    business domain does not count in the active one.
    """
    row = store.one(
        """SELECT l.next_step,COALESCE(k.booking_state,'') AS booking_state,s.preferred,
        s.visit_date,s.visit_time,s.pending_date,s.pending_time,s.stage,s.updated_at,l.evidence
        FROM contacts c LEFT JOIN leads l ON l.contact_id=c.id
        LEFT JOIN crm k ON k.contact_id=c.id LEFT JOIN booking_slots s ON s.contact_id=c.id
        WHERE c.id=?""",
        (contact_id,),
    )
    row = row or {}
    asked = json.loads(row.get("evidence") or "{}").get("next_step", {}).get("message_id", 0)
    since = store.domain_since()
    if since and asked <= since:
        row = {}
    current = (row.get("booking_state") or "requested") if row.get("next_step") else "none"
    if current == "confirmed" and row.get("visit_date"):
        local = datetime.fromtimestamp(
            time.time() if now is None else now, timezone(timedelta(minutes=offset))
        )
        if f"{row['visit_date']} {row.get('visit_time') or '23:59'}" < f"{local:%Y-%m-%d %H:%M}":
            current = "past"
    fresh = bool(row.get("updated_at")) and time.time() - row["updated_at"] < PENDING_SECONDS
    return {
        "state": current,
        "preferred": row.get("preferred") or None,
        "visit_date": row.get("visit_date"),
        "visit_time": row.get("visit_time"),
        "stage": (row.get("stage") or "") if fresh else "",
        "pending_date": row.get("pending_date") if fresh else None,
        "pending_time": row.get("pending_time") if fresh else None,
    }


# ---------------------------------------------------------------- wording
_DAY_WORDS = {
    "en": ("today", "tomorrow"),
    "hi": ("आज", "कल"),
    "gu": ("આજે", "આવતીકાલે"),
}


def day_text(day: date, today: date, language: str, start: bool = False) -> str:
    """tomorrow / Tomorrow / Saturday, 19 Dec / On Saturday, 19 Dec."""
    words = _DAY_WORDS.get(language, _DAY_WORDS["en"])
    if day == today:
        text = words[0]
    elif day == today + timedelta(days=1):
        text = words[1]
    else:
        text = f"{day:%A}, {day.day} {day:%b}"
        return f"On {text}" if start and language == "en" else text
    return text[:1].upper() + text[1:] if start else text


def slot_label(day: date, minutes: int) -> str:
    """What the team sees: "Tue 15 Dec at 2 PM"."""
    return f"{day:%a} {day.day} {day:%b} at {fmt(minutes)}"


def visit_when(day: date, minutes: int, today: date, language: str) -> str:
    joiner = " at " if language == "en" else " "
    return day_text(day, today, language) + joiner + fmt(minutes)


def _copy(key: str, language: str, **values) -> str:
    text = policy.copy(key, language)
    for name, value in values.items():
        text = text.replace("{" + name + "}", value)
    return text


def status_reply(booking: dict, language: str, today: date | None = None) -> str:
    current, preferred = booking["state"], booking.get("preferred")
    if current == "requested":
        if preferred:
            return _copy("booking_status_requested", language, when=preferred)
        return policy.copy("booking_status_needs_time", language)
    if current in {"confirmed", "past"}:
        when = preferred
        if booking.get("visit_date") and booking.get("visit_time") and today:
            h, m = map(int, booking["visit_time"].split(":"))
            when = visit_when(
                date.fromisoformat(booking["visit_date"]), h * 60 + m, today, language
            )
        if current == "past":
            return _copy("booking_status_past", language, when=when or "")
        key = "booking_status_confirmed" if when else "booking_status_confirmed_no_time"
        return _copy(key, language, when=when or "")
    if current in {"completed", "cancelled"}:
        return policy.copy(f"booking_status_{current}", language)
    return policy.copy("booking_status_none", language)


# ---------------------------------------------------------------- planning
@dataclass
class Plan:
    """What the worker records for one customer message in a booking conversation."""

    reply: str
    meeting: bool = False  # record/refresh the visit request on the lead
    slot: dict | None = None  # booking_slots columns to save
    booking_state: str | None = None  # crm.booking_state to set ("" = requested)
    audit: str | None = None


def _hm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _minutes(value: str) -> int:
    h, m = map(int, value.split(":"))
    return h * 60 + m


def _only_day_and_time(text: str) -> bool:
    """True for "tomorrow 4 pm works for me", False for "my flight lands tomorrow at 5 pm"."""
    for pattern in (
        DAY_AFTER, TODAY, TOMORROW, DAY_MONTH, MONTH_DAY, NUMERIC_DATE, WEEKDAY, WEEKEND, WEEKDAYS_ANY,
        WEEK, ORDINAL, TIME_RANGE, TIME_AMPM, TIME_24H, TIME_BARE, *(p for p, _ in PART_OF_DAY),
    ):  # fmt: skip
        text = pattern.sub(" ", text)
    left = [w for w in re.split(r"[\s,.!?;:]+", text.casefold()) if w and not w.isdigit()]
    return sum(w not in _FILLER for w in left) <= 1


def capacity(store) -> int:
    """Visits allowed per half hour (0 = no limit), from the dashboard setting."""
    value = _setting(store, "visit_capacity", "1")
    return int(value) if value.isdigit() else 1


def free_times(
    store, cid: int, day: date, earliest: int, close_m: int, wanted: int
) -> list[int] | None:
    """None if the wanted time is free, else up to three free times that day, nearest first."""
    limit = capacity(store)
    if not limit:
        return None
    taken: dict[int, int] = {}
    for row in store.rows(
        """SELECT s.visit_time FROM booking_slots s JOIN crm k ON k.contact_id=s.contact_id
        WHERE s.visit_date=? AND k.booking_state='confirmed' AND s.contact_id!=? AND s.visit_time IS NOT NULL""",
        (day.isoformat(), cid),
    ):
        block = _minutes(row["visit_time"]) // 30
        taken[block] = taken.get(block, 0) + 1
    if taken.get(wanted // 30, 0) < limit:
        return None
    first = -(-earliest // 30) * 30
    free = [m for m in range(first, close_m, 30) if taken.get(m // 30, 0) < limit]
    return sorted(sorted(free, key=lambda m: abs(m - wanted))[:3])


def plan_for(store, cid, text, history, language, now, offset, meeting) -> Plan | None:
    """Decide the trusted booking reply for this message, or None to let the model answer."""
    current = state(store, cid, now, offset)
    plan = _plan(store, cid, text, history, language, now, offset, meeting, current)
    if plan and plan.meeting and plan.booking_state is None and current["state"] not in ACTIVE:
        # A new request replaces an earlier cancelled, completed or past visit.
        plan.booking_state, plan.audit = "", "booking_requested"
        blank = {"preferred": "", "visit_date": None, "visit_time": None}
        plan.slot = blank | (plan.slot or {})
    return plan


def _plan(
    store,
    cid: int,
    text: str,
    history: list[dict],
    language: str,
    now: float,
    offset: int,
    meeting: bool,
    current: dict,
) -> Plan | None:
    active = current["state"] in ACTIVE
    local = datetime.fromtimestamp(now, timezone(timedelta(minutes=offset)))
    today, now_m = local.date(), local.hour * 60 + local.minute
    open_m, close_m = hours(store)
    all_hours = hours_text(open_m, close_m)

    if asks_status(text) and (active or mentions_booking(text)):
        return Plan(status_reply(current, language, today))

    text = text.replace("’", "'")
    if CANCEL.search(text) and not _CANCEL_QUESTION.search(text) and not CHANGE.search(text):
        if active and (mentions_booking(text) or len(text.split()) <= 3):
            return Plan(
                policy.copy("visit_cancelled", language),
                slot={"stage": "", "pending_date": None, "pending_time": None},
                booking_state="cancelled",
                audit="booking_cancelled_by_customer",
            )
        return Plan(status_reply(current, language, today)) if mentions_booking(text) else None
    if NEGATED.search(text):
        wish = NEGATED.sub(" ", text)
        if not _day(wish, today)[0] and not exact_time(wish, open_m, close_m, False)[1]:
            if active and (
                _day(text, today)[0] or mentions_booking(text) or "come" in text.casefold()
            ):
                return Plan(policy.copy("visit_change_ask", language))
            return None
        text = wish
    if YES.match(text) and not active and _offered_visit(history):
        meeting = True

    stage = current["stage"]
    awaiting = bool(stage) or asked_for_time(history)
    words = len(text.split())
    # Strong signals: a visit request, booking words ("my appointment ... 2 pm") or our own
    # day/time question. Weaker: an open booking, or the bot just talked about a visit.
    strong = meeting or awaiting or (mentions_booking(text) and words <= 20)
    nearby = active or talking_about_visit(history)
    earlier = current["state"] != "none"  # even a completed/cancelled visit
    if not (strong or nearby or earlier):
        return None

    clean = GREETING.sub(" ", text)
    day_label, day = _day(clean, today)
    minutes, time_said = exact_time(text, open_m, close_m, bare_ok=stage == "ask_time")
    flexible = is_flexible(text)
    new_request = meeting or not active
    if not (day_label or time_said or flexible):
        if meeting:  # "I want to visit the store": offer the hours and ask for a day
            return Plan(
                _copy("visit_ask_day", language, hours=all_hours),
                meeting=True,
                slot={"stage": "ask_day", "pending_date": None, "pending_time": None},
            )
        return None
    # A long message that merely mentions "tomorrow" is not an answer about a visit.
    if not strong and not (_only_day_and_time(text) or (active and CHANGE.search(text))):
        return None
    if not auto_confirm(store):
        return _plan_request_only(current, text, language, now, offset, meeting, active)

    # Combine with what the customer already told us in this booking chat.
    if not day_label and current["pending_date"]:
        day = date.fromisoformat(current["pending_date"])
    if minutes is None and not time_said and current["pending_time"] and day:
        minutes = _minutes(current["pending_time"])

    if day is None or day < today:
        # No usable date yet ("this weekend", "2 pm", "I am free"): ask which day.
        if minutes is not None and open_m <= minutes < close_m:
            return Plan(
                _copy("visit_ask_day_for_time", language, time=fmt(minutes), hours=all_hours),
                meeting=new_request,
                slot={"stage": "ask_day", "pending_date": None, "pending_time": _hm(minutes)},
            )
        return Plan(
            _copy("visit_ask_day", language, hours=all_hours),
            meeting=new_request,
            slot={"stage": "ask_day", "pending_date": None, "pending_time": None},
        )

    earliest = open_m
    if day == today:
        earliest = max(open_m, -(-(now_m + LEAD_MINUTES) // 30) * 30)  # next half hour
        if earliest >= close_m:
            return Plan(
                _copy("visit_today_closed", language, hours=all_hours),
                meeting=new_request,
                slot={"stage": "ask_day", "pending_date": None, "pending_time": None},
            )
    window = hours_text(earliest, close_m)
    day_start = day_text(day, today, language, start=True)
    asking = {"stage": "ask_time", "pending_date": day.isoformat(), "pending_time": None}
    if minutes is None:
        key = "visit_time_unclear" if time_said else "visit_offer_hours"
        return Plan(
            _copy(key, language, day=day_start, hours=window), meeting=new_request, slot=asking
        )
    if not earliest <= minutes < close_m:
        return Plan(
            _copy("visit_time_outside", language, time=fmt(minutes), day=day_start, hours=window),
            meeting=new_request,
            slot=asking,
        )
    if (
        current["state"] == "confirmed"
        and current["visit_date"] == day.isoformat()
        and current["visit_time"] == _hm(minutes)
    ):
        return Plan(status_reply(current, language, today), slot={"stage": ""})
    free = free_times(store, cid, day, earliest, close_m, minutes)
    if free is not None:
        times = ", ".join(fmt(m) for m in free)
        key = "visit_slot_full" if free else "visit_day_full"
        if not free:
            day_start = day_text(day, today, language)
            asking = {"stage": "ask_day", "pending_date": None, "pending_time": None}
        return Plan(
            _copy(key, language, time=fmt(minutes), day=day_start, times=times),
            meeting=new_request,
            slot=asking,
        )
    return Plan(
        _copy("visit_confirmed", language, when=visit_when(day, minutes, today, language)),
        meeting=new_request,
        slot={
            "preferred": slot_label(day, minutes),
            "visit_date": day.isoformat(),
            "visit_time": _hm(minutes),
            "stage": "",
            "pending_date": None,
            "pending_time": None,
        },
        booking_state="confirmed",
        audit=(
            "booking_rescheduled_by_customer"
            if current["state"] == "confirmed"
            else "booking_auto_confirmed"
        ),
    )


def _plan_request_only(current, text, language, now, offset, meeting, active) -> Plan | None:
    """Auto-confirm switched off: note the preferred time; the team confirms it."""
    when = parse_when(text, now, offset)
    if not when:
        return None
    new_request = meeting or not active
    vague = when.flexible and when.stored == FLEXIBLE_ONLY
    if vague and current["preferred"] and not new_request:
        return Plan(_copy("visit_time_noted", language, when=current["preferred"]))
    reopen = current["state"] in {"completed", "cancelled", "past"} or (
        current["state"] == "confirmed" and not vague and when.stored != current["preferred"]
    )
    if current["state"] == "confirmed" and not reopen and not meeting:
        return Plan(status_reply(current, language))
    if vague:
        reply = policy.copy("visit_time_flexible", language)
    elif new_request:
        reply = _copy("meeting_saved_with_time", language, when=when.said)
    else:
        reply = _copy("visit_time_noted", language, when=when.said)
    return Plan(
        reply,
        meeting=new_request,
        slot={"preferred": when.stored, "visit_date": None, "visit_time": None, "stage": ""},
        booking_state="" if reopen else None,
        audit="booking_requested_new_time" if reopen else None,
    )
