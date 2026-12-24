"""Visit booking follow-ups: day/time replies, status questions and AI error recovery."""

import datetime as dt

import pytest

from app import booking, workspace
from app.config import ROOT, Settings
from app.knowledge import Knowledge
from app.models import Decision, ModelResult
from app.worker import transient
from tests.conftest import Harness

PACK = ROOT / "knowledge-jewellery"
IST = dt.timezone(dt.timedelta(minutes=330))
MONDAY_4PM = dt.datetime(2026, 12, 14, 16, 0, tzinfo=IST).timestamp()  # Mon 14 Dec 2026


@pytest.fixture(autouse=True)
def restore_default_pack():
    yield
    Knowledge(ROOT / "knowledge")


@pytest.fixture
def shop(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_path=tmp_path / "shop.sqlite3",
        admin_token="unit-test-admin-token-" + "x" * 32,
        whatsapp_mode="simulator",
        llm_provider="mock",
        bot_default_enabled=True,
        knowledge_dir=PACK,
        system_prompt_path=ROOT / "prompts/jewellery-system.txt",
    )
    h = Harness(settings)
    h.worker.knowledge = Knowledge(PACK)
    return h


class Scripted:
    """A stand-in AI model: returns replies or raises errors in order, counting calls."""

    def __init__(self, *steps):
        self.steps, self.calls = list(steps), 0

    async def generate(self, *args):
        self.calls += 1
        step = self.steps.pop(0) if self.steps else Decision(reply="How can I help?")
        if isinstance(step, Exception):
            raise step
        return ModelResult(step)

    async def close(self):
        pass


class ServerError(Exception):
    """Shaped like google.genai.errors.ServerError (HTTP 503 from Gemini)."""

    code = 503


def last(h):
    """The bot's latest reply, without the one-time intro on a chat's first reply."""
    return h.sender.sent[-1][1].split("\n\n")[-1]


# ------------------------------------------------------------------ parsing
@pytest.mark.parametrize(
    "text,said,stored",
    [
        ("Tommorow after 2 pm", "tomorrow after 2 PM", "tomorrow (Tue 15 Dec) after 2 PM"),
        ("tomorrow after 2 pm", "tomorrow after 2 PM", "tomorrow (Tue 15 Dec) after 2 PM"),
        ("tmrw 11am", "tomorrow 11 AM", "tomorrow (Tue 15 Dec) 11 AM"),
        ("Saturday evening", "Saturday evening", "Saturday (19 Dec) evening"),
        ("next monday at 4:30 pm", "next Monday at 4:30 PM", "next Monday (21 Dec) at 4:30 PM"),
        ("weekdays after 6pm", "a weekday after 6 PM", "a weekday after 6 PM"),
        ("this weekend", "this weekend", "this weekend"),
        ("20/12 2-4 pm", "20 Dec between 2 and 4 PM", "Sun 20 Dec between 2 and 4 PM"),
        ("Dec 18th 3pm", "18 Dec 3 PM", "Fri 18 Dec 3 PM"),
        ("on the 18th", "18 Dec", "Fri 18 Dec"),
        ("day after tomorrow morning", "day after tomorrow morning", None),
        ("kal shaam 5 baje", "tomorrow 5 PM", "tomorrow (Tue 15 Dec) 5 PM"),
        ("I am free", "any time that suits the team", booking.FLEXIBLE_ONLY),
        ("any time tomorrow", "tomorrow, any time", "tomorrow (Tue 15 Dec), any time"),
    ],
)
def test_day_and_time_replies_are_understood(text, said, stored):
    when = booking.parse_when(text, MONDAY_4PM)
    assert when and when.said == said
    if stored:
        assert when.stored == stored


@pytest.mark.parametrize(
    "text",
    ["Good morning", "18K ring at 50000", "1/2 carat solitaire", "what's the price", "ok thanks"],
)
def test_non_times_are_ignored(text):
    assert booking.parse_when(text, MONDAY_4PM) is None


@pytest.mark.parametrize(
    "text",
    [
        "Book my slot or not",
        "is my slot booked?",
        "Is it confirmed?",
        "booked or not",
        "any update on my visit",
        "what's the status of my appointment",
        "slot book hua?",
    ],
)
def test_status_questions(text):
    assert booking.asks_status(text)


@pytest.mark.parametrize(
    "text", ["Is it done in 18K gold?", "I want to cancel my booking", "Book a visit please"]
)
def test_not_status_questions(text):
    assert not booking.asks_status(text)


# ------------------------------------------------------------------ the chat
CONFIRMED = "Confirmed: your store visit is booked for "


def booked(h, cid):
    return next(b for b in workspace.bookings(h.store) if b["contact_id"] == cid)


async def say(h, text, sender="sim-riya"):
    cid = h.incoming(text, sender)
    await h.drain()
    return cid


async def test_visit_offers_hours_then_books_a_time(shop):
    shop.worker.model = ai = Scripted(*[ServerError()] * 10)  # the AI is never needed
    cid = await say(shop, "I want to visit the store tomorrow")
    assert last(shop).endswith("Tomorrow we're open 9 AM to 6 PM. What time suits you?")
    assert booked(shop, cid)["booking_state"] == "requested"

    await say(shop, "2 pm")
    assert last(shop) == CONFIRMED + "tomorrow at 2 PM. See you then!"
    row = booked(shop, cid)
    assert row["booking_state"] == "confirmed" and row["visit_time"] == "14:00"
    assert row["preferred_time"].endswith("at 2 PM") and row["preferred_excerpt"] == "2 pm"
    assert workspace.contact(shop.store, cid)["status"] == "booked"
    actions = [a["action"] for a in shop.store.rows("SELECT action FROM audit")]
    assert "booking_auto_confirmed" in actions
    assert ai.calls == 0

    await say(shop, "is my slot booked?")
    assert last(shop).startswith("Yes, your store visit is booked for tomorrow at 2 PM.")


async def test_times_outside_hours_or_unclear_ask_again(shop):
    cid = await say(shop, "Can I book a store visit tomorrow?", "sim-om")
    await say(shop, "8 pm", "sim-om")
    assert last(shop) == (
        "Sorry, 8 PM isn't available. Tomorrow we're open 9 AM to 6 PM. What time suits you?"
    )
    await say(shop, "after 2 pm", "sim-om")
    assert last(shop).startswith("Please tell me one exact time. Tomorrow we're open 9 AM to 6 PM.")
    await say(shop, "7", "sim-om")  # 7 AM and 7 PM are both outside the hours
    assert last(shop).startswith("Sorry, 7 PM isn't available.")
    await say(shop, "11:30", "sim-om")  # read as 11:30 AM, inside the hours
    assert last(shop) == CONFIRMED + "tomorrow at 11:30 AM. See you then!"
    assert booked(shop, cid)["visit_time"] == "11:30"


async def test_reported_chat_now_books(shop):
    """The live test chat: request, "Tommorow after 2 pm", "I am free", "Book my slot or not"."""
    shop.worker.model = Scripted(*[ServerError()] * 10)
    cid = await say(shop, "I want visit store to find best collection of in store")
    assert last(shop).endswith("We're open 9 AM to 6 PM. Which day would you like to visit?")
    await say(shop, "Tommorow after 2 pm")
    assert "Tomorrow we're open 9 AM to 6 PM" in last(shop) and "exact time" in last(shop)
    await say(shop, "I am free")
    assert last(shop) == "Tomorrow we're open 9 AM to 6 PM. What time suits you?"
    await say(shop, "Book my slot or not")
    assert last(shop).startswith("Not confirmed yet.")
    await say(shop, "3 pm")
    assert last(shop) == CONFIRMED + "tomorrow at 3 PM. See you then!"
    assert booked(shop, cid)["booking_state"] == "confirmed"


async def test_day_and_time_in_one_message_books_directly(shop):
    cid = await say(shop, "Can you my appointment for the. Tommorow 2 pm", "sim-npj")
    assert last(shop) == CONFIRMED + "tomorrow at 2 PM. See you then!"
    assert booked(shop, cid)["visit_time"] == "14:00"


async def test_time_first_then_day(shop):
    await say(shop, "I'd like to visit your showroom at 4 pm", "sim-dev")
    assert last(shop).startswith("Which day would you like to come at 4 PM?")
    await say(shop, "tomorrow", "sim-dev")
    assert last(shop) == CONFIRMED + "tomorrow at 4 PM. See you then!"


async def test_customer_changes_the_time_by_message(shop):
    cid = await say(shop, "Please book a store visit for tomorrow at 12 pm", "sim-ash")
    assert last(shop) == CONFIRMED + "tomorrow at 12 PM. See you then!"
    await say(shop, "Can we do Saturday 4 pm instead?", "sim-ash")
    assert last(shop).startswith(CONFIRMED) and last(shop).endswith("at 4 PM. See you then!")
    row = booked(shop, cid)
    assert row["booking_state"] == "confirmed" and row["visit_time"] == "16:00"
    assert dt.date.fromisoformat(row["visit_date"]).weekday() == 5
    actions = [a["action"] for a in shop.store.rows("SELECT action FROM audit")]
    assert "booking_rescheduled_by_customer" in actions


async def test_dashboard_reschedule_and_cancel(shop):
    cid = await say(shop, "Book a store visit tomorrow at 1 pm", "sim-kai")
    target = dt.date.today() + dt.timedelta(days=5)
    label = workspace.reschedule(
        shop.store, cid, workspace.RescheduleInput(date=target, time="17:30")
    )
    assert label.endswith("at 5:30 PM")
    row = booked(shop, cid)
    assert row["visit_date"] == target.isoformat() and row["booking_state"] == "confirmed"
    await say(shop, "is my visit confirmed?", "sim-kai")
    assert "5:30 PM" in last(shop) and last(shop).startswith("Yes, your store visit is booked")

    workspace.update_crm(shop.store, cid, workspace.CrmInput(booking_state="cancelled"))
    await say(shop, "is my booking confirmed?", "sim-kai")
    assert last(shop).startswith("Your earlier showroom visit request was cancelled.")
    await say(shop, "tomorrow 3 pm", "sim-kai")  # a new time books a new visit
    assert last(shop) == CONFIRMED + "tomorrow at 3 PM. See you then!"
    assert booked(shop, cid)["booking_state"] == "confirmed"


async def test_completed_visit_then_a_new_day(shop):
    cid = await say(shop, "I want visit store to find best collection of in store", "sim-zo")
    workspace.update_crm(shop.store, cid, workspace.CrmInput(booking_state="completed"))
    shop.worker.model = Scripted(Decision(reply="Our team will reach out to confirm your visit."))
    await say(shop, "Hello again", "sim-zo")
    await say(shop, "tommorow", "sim-zo")
    assert last(shop) == "Tomorrow we're open 9 AM to 6 PM. What time suits you?"
    await say(shop, "2", "sim-zo")  # a bare hour answers our time question
    assert last(shop) == CONFIRMED + "tomorrow at 2 PM. See you then!"


async def test_hours_setting_is_used(shop):
    workspace.set_setting(shop.store, "visit_hours", "10:00-20:00")
    await say(shop, "I want to visit the showroom tomorrow", "sim-hr")
    assert last(shop).endswith("Tomorrow we're open 10 AM to 8 PM. What time suits you?")
    await say(shop, "7 pm", "sim-hr")
    assert last(shop) == CONFIRMED + "tomorrow at 7 PM. See you then!"


async def test_auto_confirm_off_records_a_request(shop):
    workspace.set_setting(shop.store, "visit_auto_confirm", "false")
    cid = await say(shop, "I want to visit the store", "sim-off")
    await say(shop, "Tommorow after 2 pm", "sim-off")
    assert last(shop).startswith("Noted: tomorrow after 2 PM.")
    assert booked(shop, cid)["booking_state"] == "requested"


async def test_status_without_any_request(shop):
    await say(shop, "Hi", "sim-new")
    await say(shop, "is my appointment booked?", "sim-new")
    assert last(shop).startswith("I don't see a showroom visit request from you yet.")


async def test_times_outside_a_booking_go_to_the_model(shop):
    shop.worker.model = model = Scripted(Decision(reply="Happy to help with rings."))
    await say(shop, "Hi", "sim-zed")
    await say(shop, "tomorrow I will come with my wife to choose a ring", "sim-zed")
    assert model.calls == 2  # "Hi" and this message both went to the model
    assert shop.store.one("SELECT COUNT(*) AS n FROM booking_slots")["n"] == 0


@pytest.mark.parametrize(
    "text", ["Can you book my appointment tomorrow?", "Can you fix my visit for Saturday"]
)
def test_can_you_book_my_appointment_is_a_request(text):
    from app.policy import asks_meeting

    assert asks_meeting(text)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2 pm", 840),
        ("at 2:30", 870),
        ("14:00", 840),
        ("10", 600),
        ("after 2 pm", None),
        ("2-4 pm", None),
        ("evening", None),
        ("kal shaam 5 baje", 1020),
    ],
)
def test_exact_times(text, expected):
    minutes, said = booking.exact_time(text, 540, 1080, bare_ok=True)
    assert minutes == expected and said


# ------------------------------------------------------------------ AI errors
async def test_transient_ai_error_is_retried(shop):
    shop.worker.model = model = Scripted(
        ServerError(), Decision(reply="We have studs and pendants.")
    )
    shop.incoming("Show me earrings", "sim-kai")
    await shop.drain()
    assert model.calls == 2
    assert last(shop).endswith("We have studs and pendants.")
    results = shop.store.rows("SELECT result FROM usage")
    assert [r["result"] for r in results] == ["ok"]


async def test_permanent_ai_error_is_not_retried(shop):
    shop.worker.model = model = Scripted(ValueError("bad output"))
    shop.incoming("Show me earrings", "sim-lee")
    await shop.drain()
    assert model.calls == 1
    assert "trouble answering" in last(shop)


def test_gemini_server_errors_are_transient():
    from google.genai import errors

    assert transient(errors.ServerError(503, {"error": {"message": "overloaded"}}))
    assert transient(errors.ClientError(429, {"error": {"message": "rate limited"}}))
    assert not transient(errors.ClientError(400, {"error": {"message": "bad request"}}))
    assert not transient(ValueError("x"))
