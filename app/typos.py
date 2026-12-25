"""Read misspelt messages: "Suunday 5 pmm" is understood as "Sunday 5 pm".

Only a copy used by the fixed rules (days, times, bookings, prices, lists) is corrected.
The saved message, names and what the AI reads stay exactly as the customer typed them.
"""

import re

# Words the rules look for. Each is long enough that one slip still points to it alone.
WORDS = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday today tomorrow tonight weekend "
    "january february august september october november december "
    "morning afternoon evening "
    "appointment booking visit meeting showroom schedule reschedule cancel confirmed available "
    "anytime flexible change postpone status "
    "price prices pricing discount negotiable quotation budget under within "
    "photo photos picture pictures image images "
    "catalogue collection collections options design designs inventory "
    "address number website contact details namaste hello person manager".split()
)
# Real words one slip away from a rule word: leave them alone.
REAL = frozenset(
    "prince prized prize prizes pride prime pricey priced princess piece pieces print prints "
    "visits visited visitor vista cancer cancels canceled cancelled candle chance changes changed "
    "charge charges hanger ranges designer designed resign option meetings greeting "
    "bookings booked appointments discounts budgets addresses pictured imaged imagine manage "
    "managed managing managers persons personal contacts contract content detail numbers under hinder wonder "
    "undies mourning evenings mornings afternoons weekends weekday weekdays confirm confirms "
    "conformed statue states station collect collector correction connection schedules scheduled "
    "rescheduled negotiate without with width sundry sunny sundays mondays fridays money monkey "
    "month months fried friend friends holiday together hallo halo hell help".split()
)
# Short forms, and slips too far or too short to work out from the spelling.
ALIASES = {
    "tmrw": "tomorrow", "tmr": "tomorrow", "tmrrw": "tomorrow", "tmmrw": "tomorrow",
    "tomo": "tomorrow", "2moro": "tomorrow", "2morrow": "tomorrow", "2day": "today",
    "tody": "today", "tdy": "today", "sndy": "sunday", "sudy": "sunday", "mndy": "monday",
    "satrday": "saturday", "strday": "saturday", "wensday": "wednesday",
    "mrng": "morning", "mrning": "morning", "evng": "evening", "eve": "evening",
    "vist": "visit", "vsit": "visit", "viist": "visit", "appt": "appointment",
    "apmt": "appointment", "apointmnt": "appointment", "appoitment": "appointment",
    "pric": "price", "prce": "price", "prise": "price", "rs.": "rs", "cancle": "cancel",
    "catlog": "catalogue", "foto": "photo", "fotos": "photos", "phto": "photo", "lsit": "list", "lisst": "list",
    "lakhh": "lakh", "lkah": "lakh", "laakh": "lakh", "lak": "lakh", "undr": "under",
    "adress": "address", "addres": "address",
    # Hindi and Gujarati day names typed in English letters
    "somvar": "monday", "somwar": "monday", "mangalvar": "tuesday", "mangalwar": "tuesday",
    "budhvar": "wednesday", "budhwar": "wednesday", "guruvar": "thursday", "guruwar": "thursday",
    "shukravar": "friday", "shukrawar": "friday", "shukrvar": "friday", "shanivar": "saturday",
    "shaniwar": "saturday", "ravivar": "sunday", "raviwar": "sunday", "itwar": "sunday",
    "itvaar": "sunday", "itwaar": "sunday",
}  # fmt: skip
NATIVE_DAYS = [
    (re.compile(p), f" {day} ")
    for p, day in (
        ("सोमवार|સોમવારે?", "monday"),
        ("मंगलवार|મંગળવારે?", "tuesday"),
        ("बुधवार|બુધવારે?", "wednesday"),
        ("गुरुवार|गुरूवार|ગુરુવારે?|ગુરૂવારે?", "thursday"),
        ("शुक्रवार|શુક્રવારે?", "friday"),
        ("शनिवार|શનિવારે?", "saturday"),
        ("रविवार|इतवार|રવિવારે?", "sunday"),
    )
]
# "5 pmm", "5 om", "5 pn": the hour in front makes the meaning clear.
_PM = re.compile(r"\b(\d{1,2}(?:[:.]\d{2})?)\s*(?:pm{2,}|p{2,}m|pn|om)\b", re.I)
_AM = re.compile(r"\b(\d{1,2}(?:[:.]\d{2})?)\s*(?:am{2,}|a{2,}m)\b", re.I)


def distance(a: str, b: str, limit: int) -> int:
    """Slips between two words: a letter added, missing, wrong, or two swapped."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, last = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            cost = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            row.append(cost)
        before, last = last, row
    return last[-1]


def _word(match: re.Match) -> str:
    typed = match.group(0)
    word = typed.casefold()
    if word in ALIASES:
        return ALIASES[word]
    if len(word) < 5 or word in WORDS or word in REAL:
        return typed
    best, found = 3, []
    for target in WORDS:
        allowed = 2 if len(target) >= 8 and len(word) >= 7 else 1
        if target[0] == word[0] and (gap := distance(word, target, allowed)) <= min(allowed, best):
            found = [target] if gap < best else [*found, target]
            best = gap
    return found[0] if len(found) == 1 else typed  # unsure: leave it as typed


def tidy(text: str) -> str:
    """The message with likely slips corrected, for the fixed rules only."""
    text = _AM.sub(r"\1 am", _PM.sub(r"\1 pm", text or ""))
    for pattern, day in NATIVE_DAYS:
        text = pattern.sub(day, text)
    return re.sub(r"(?<![\w@./])[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*(?![\w@/])", _word, text)


def heard(evidence: str, source: str) -> bool:
    """Did the customer say this? The AI may quote "oval ring" for a typed "ovel rng"."""
    if evidence in source:
        return bool(evidence)
    typed = re.findall(r"\w+", source.casefold())

    def close(word):
        if word in typed:
            return True
        if len(word) < 4 or any(c.isdigit() for c in word):
            return False  # amounts and sizes must be exactly what was typed
        slips = 1 if len(word) < 8 else 2
        return any(t[:1] == word[0] and distance(t, word, slips) <= slips for t in typed)

    words = re.findall(r"\w+", evidence.casefold())
    return bool(words) and all(close(w) for w in words)
