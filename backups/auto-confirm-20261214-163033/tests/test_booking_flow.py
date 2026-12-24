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
    return h.sender.sent[-1][1]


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
async def test_reported_chat_keeps_booking_context(shop):
    """The exact conversation from the test chat, with the AI unavailable throughout."""
    cid = shop.incoming("I want visit store to find best collection of in store", "sim-riya")
    await shop.drain()
    assert last(shop).endswith("Which day and time suit you best?")

    # Gemini returned HTTP 503 here: day/time replies must not depend on the AI at all.
    shop.worker.model = broken = Scripted(*[ServerError()] * 10)
    shop.incoming("Tommorow after 2 pm", "sim-riya")
    await shop.drain()
    assert (
        last(shop)
        == "Noted: tomorrow after 2 PM. I've saved this day and time on your request — our team will confirm your slot shortly."
    )

    shop.incoming("I am free", "sim-riya")
    await shop.drain()
    assert "tomorrow" in last(shop) and "after 2 PM" in last(shop)
    assert "approved information" not in last(shop)

    shop.incoming("Book my slot or not", "sim-riya")
    await shop.drain()
    reply = last(shop)
    assert (
        reply.startswith("Not confirmed yet.") and "tomorrow (" in reply and "after 2 PM" in reply
    )
    assert broken.calls == 0

    rows = workspace.bookings(shop.store)
    assert len(rows) == 1 and rows[0]["contact_id"] == cid
    assert rows[0]["booking_state"] == "requested"
    assert (
        rows[0]["preferred_time"].startswith("tomorrow (")
        and "after 2 PM" in rows[0]["preferred_time"]
    )
    assert rows[0]["preferred_excerpt"] == "Tommorow after 2 pm"
    assert workspace.contact(shop.store, cid)["preferred_time"] == rows[0]["preferred_time"]

    # The team confirms in the dashboard; the bot now reports the real status.
    workspace.update_crm(shop.store, cid, workspace.CrmInput(booking_state="confirmed"))
    shop.incoming("is my slot booked?", "sim-riya")
    await shop.drain()
    assert last(shop).startswith("Yes, your showroom visit is confirmed for tomorrow (")

    # A different time after confirmation goes back to the team as a new request.
    shop.incoming("Saturday 4 pm instead", "sim-riya")
    await shop.drain()
    assert (
        last(shop)
        == "Noted: Saturday 4 PM. I've saved this day and time on your request — our team will confirm your slot shortly."
    )
    row = workspace.bookings(shop.store)[0]
    assert row["booking_state"] == "requested"
    assert row["preferred_time"].startswith("Saturday (") and row["preferred_time"].endswith("4 PM")
    audit = shop.store.rows("SELECT action FROM audit WHERE contact_id=?", (cid,))
    assert "booking_requested_new_time" in [a["action"] for a in audit]


async def test_visit_request_with_time_in_one_message(shop):
    cid = shop.incoming("I'd like to visit your showroom on Saturday at 5 pm", "sim-om")
    await shop.drain()
    assert last(shop).startswith("Noted: Saturday at 5 PM. Your showroom visit request is saved")
    assert "isn't confirmed yet" in last(shop)
    row = workspace.bookings(shop.store)[0]
    assert row["contact_id"] == cid and row["preferred_time"].startswith("Saturday (")


async def test_flexible_answer_without_a_time(shop):
    shop.incoming("Please book a store visit for me", "sim-anu")
    await shop.drain()
    shop.incoming("I am free", "sim-anu")
    await shop.drain()
    assert "flexible" in last(shop)
    assert workspace.bookings(shop.store)[0]["preferred_time"] == booking.FLEXIBLE_ONLY


async def test_status_without_any_request(shop):
    shop.incoming("Hi", "sim-dev")
    await shop.drain()
    shop.incoming("is my appointment booked?", "sim-dev")
    await shop.drain()
    assert last(shop).startswith("I don't see a showroom visit request from you yet.")
    # Answering that question with a day starts a request.
    shop.incoming("Sunday 12 pm", "sim-dev")
    await shop.drain()
    assert last(shop).startswith("Noted: Sunday 12 PM. Your showroom visit request is saved")
    assert workspace.bookings(shop.store)[0]["booking_state"] == "requested"


async def test_times_outside_a_booking_go_to_the_model(shop):
    shop.worker.model = model = Scripted(Decision(reply="Happy to help with rings."))
    shop.incoming("Hi", "sim-zed")
    await shop.drain()
    shop.incoming("tomorrow I will come with my wife to choose a ring", "sim-zed")
    await shop.drain()
    assert model.calls == 2  # "Hi" and this message both went to the model
    assert shop.store.one("SELECT COUNT(*) AS n FROM booking_slots")["n"] == 0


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


# ------------------------------------------------- the live chat after the first fix
async def test_completed_visit_then_new_appointment_time(shop):
    """16:16 / 16:23 live chat: the earlier visit was marked Completed in the dashboard."""
    cid = shop.incoming("I want visit store to find best collection of in store", "sim-npj")
    await shop.drain()
    workspace.update_crm(shop.store, cid, workspace.CrmInput(booking_state="completed"))

    shop.worker.model = model = Scripted(
        Decision(
            reply="Our showroom is open Monday to Saturday and our team will confirm your visit."
        )
    )
    shop.incoming("Can you my appointment for the. Tommorow 2 pm", "sim-npj")
    await shop.drain()
    assert last(shop).startswith(
        "Noted: tomorrow 2 PM. Your showroom visit request is saved for this day and time."
    )
    row = workspace.bookings(shop.store)[0]
    assert row["booking_state"] == "requested"
    assert row["preferred_time"].startswith("tomorrow (") and row["preferred_time"].endswith("2 PM")
    assert model.calls == 0

    shop.incoming("tommorow", "sim-npj")
    await shop.drain()
    assert last(shop).startswith("Noted: tomorrow. I've saved this day and time on your request")
    assert model.calls == 0


async def test_bare_day_after_ai_talked_about_a_visit(shop):
    shop.worker.model = Scripted(
        Decision(reply="Our team will reach out to confirm your visit. Anything else?")
    )
    shop.incoming("Hello", "sim-ash")
    await shop.drain()
    shop.incoming("tommorow", "sim-ash")
    await shop.drain()
    assert last(shop).startswith("Noted: tomorrow. Your showroom visit request is saved")
    assert workspace.bookings(shop.store)[0]["preferred_time"].startswith("tomorrow (")


@pytest.mark.parametrize(
    "text", ["Can you book my appointment tomorrow?", "Can you fix my visit for Saturday"]
)
def test_can_you_book_my_appointment_is_a_request(text):
    from app.policy import asks_meeting

    assert asks_meeting(text)
