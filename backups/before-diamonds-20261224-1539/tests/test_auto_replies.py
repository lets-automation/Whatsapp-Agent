import time

import pytest
from conftest import Harness


@pytest.fixture
def auto(settings):
    settings.bot_default_enabled = True
    return Harness(settings)


async def test_first_question_answers_without_demo_and_keeps_senders_separate(auto):
    auto.incoming("What services do you offer?", "sim-new-one", event_id="one")
    auto.incoming("What services do you offer?", "sim-new-one", event_id="one")
    auto.incoming("My business is a bakery", "sim-new-two")
    await auto.drain()
    assert len(auto.sender.sent) == 2
    assert len(auto.model.calls) == 2
    assert auto.model.calls[0]["history"][-1]["text"] == "What services do you offer?"
    assert auto.model.calls[1]["history"][-1]["text"] == "My business is a bakery"
    assert all("AI assistant" in x[1] and "STOP" in x[1] for x in auto.sender.sent)
    assert auto.store.stats()["active"] == 2


@pytest.mark.parametrize("command", ["STOP", "HUMAN"])
async def test_pause_cancels_pending_answer_and_does_not_auto_resume(auto, command):
    cid = auto.incoming("What services do you offer?")
    auto.incoming(command)
    auto.incoming("hello again")
    await auto.drain()
    assert not auto.sender.sent
    with auto.store.transaction() as con:
        con.execute("UPDATE sessions SET expires_at=0 WHERE contact_id=?", (cid,))
    auto.incoming("hello after expiry")
    await auto.drain()
    assert not auto.sender.sent


async def test_global_pause_and_stale_message_do_not_reply_but_team_can_read_them(auto):
    auto.incoming("old private content", stamp=time.time() - 1000)
    auto.store.global_control(False)
    auto.incoming("new private content", "sim-other")
    await auto.drain()
    assert not auto.sender.sent
    texts = [x["text"] for x in auto.store.rows("SELECT text FROM messages")]
    assert texts == ["old private content", "new private content"]


async def test_automatic_session_limit_and_renewal_on_fresh_inbound(auto):
    auto.settings.auto_reply_limit = 1
    cid = auto.incoming("hello")
    await auto.drain()
    auto.incoming("another question")
    await auto.drain()
    assert len(auto.sender.sent) == 1
    with auto.store.transaction() as con:
        con.execute("UPDATE sessions SET expires_at=0 WHERE contact_id=?", (cid,))
    auto.incoming("question next day")
    await auto.drain()
    assert len(auto.sender.sent) == 2
    assert auto.model.calls[-1]["history"][-1]["text"] == "question next day"
