"""Misspelt messages are understood; ordinary words, names and numbers are left alone."""

import re

import pytest

from app.config import ROOT
from app.models import Decision, Requirement
from app.typos import heard, tidy
from tests.test_domains import Scripted, last_all, say
from tests.test_jewellery_pack import restore_default_pack, shop  # noqa: F401


@pytest.mark.parametrize(
    "typed,read",
    [
        ("Suunday 5 pm", "sunday 5 pm"),
        ("sundey 5 pmm", "sunday 5 pm"),
        ("Tommorow 4:30 om", "tomorrow 4:30 pm"),
        ("wensday or thrusday", "wednesday or thursday"),
        ("saterday mrng", "saturday morning"),
        ("can i vist the showrom", "can i visit the showroom"),
        ("book an apointment", "book an appointment"),
        ("cancle my bookng", "cancel my booking"),
        ("any discout on the prcie", "any discount on the price"),
        ("shanivar 4 baje", "saturday 4 baje"),
        ("રવિવારે 5 વાગ્યે", " sunday  5 વાગ્યે"),
    ],
)
def test_slips_are_read_correctly(typed, read):
    assert tidy(typed) == read


@pytest.mark.parametrize(
    "text",
    [
        "Princess cut, prince cut or a piece like the print",
        "My name is Sunny Shah, sundey@gmail.com",
        "I cancelled it. The candle light changes, 1.5 ct, R102, 10 am",
        "18K gold band for my friend's wedding this month",
        "",
    ],
)
def test_ordinary_words_are_left_alone(text):
    assert tidy(text) == text


def test_the_projects_own_words_are_left_alone():
    words = set()
    for file in [*ROOT.glob("knowledge*/*.md"), *ROOT.glob("knowledge*/catalogue.csv")]:
        words |= set(re.findall(r"[a-z]{4,}", file.read_text(encoding="utf-8").lower()))
    assert len(words) > 300 and {w for w in words if tidy(w) != w} <= {"catalog", "quotations"}


def test_evidence_may_correct_spelling_but_not_numbers():
    assert heard("oval ring", "show me ovel rimg") and heard("ring", "RING pls".lower())
    assert not heard("under 20000", "under 10000") and not heard("necklace", "show me a ring")
    assert not heard("", "anything")


@pytest.mark.parametrize(
    "typed", ["Suunday 5 pm", "sundey 5 pmm", "ravivar 5 baje", "રવિવારે 5 વાગ્યે"]
)
async def test_misspelt_day_books_the_visit_at_once(shop, typed):  # noqa: F811
    shop.worker.model = Scripted()
    await say(shop, "Okay book an apointment", "sim-t")
    assert "Which day" in last_all(shop)
    await say(shop, typed, "sim-t")
    slot = shop.store.one("SELECT * FROM booking_slots")
    assert slot["visit_time"] == "17:00" and slot["preferred"].startswith("Sun ")
    assert shop.store.one("SELECT booking_state FROM crm")["booking_state"] == "confirmed"


async def test_misspelt_need_is_kept_and_the_message_is_not_changed(shop):  # noqa: F811
    shop.incoming("show me ovel rings", "sim-t")
    mid = shop.store.one("SELECT id FROM messages")["id"]
    need = Requirement(key="shape", value="oval", evidence="oval", message_id=mid)
    shop.worker.model = Scripted(
        Decision(action="show_items", item_ids=["R102"], requirements=[need])
    )
    await shop.drain()
    assert "oval" in shop.store.one("SELECT requirement FROM enquiries")["requirement"]
    assert shop.store.one("SELECT text FROM messages")["text"] == "show me ovel rings"


async def test_misspelt_price_talk_goes_to_the_team(shop):  # noqa: F811
    shop.worker.model = Scripted()
    await say(shop, "is the prcie negotiabel", "sim-t")
    assert shop.store.one("SELECT state FROM sessions")["state"] == "human"
