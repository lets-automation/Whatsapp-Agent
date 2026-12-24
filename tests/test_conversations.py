import asyncio
import json
import time

import pytest
from conftest import Harness

from app.models import Decision, IncomingEvent, LeadFact, ModelResult
from app.policy import copy
from app.store import QueueFull, Store
from app.whatsapp import SendResult


async def test_ordinary_customer_never_calls_model_or_receives_reply(harness):
    harness.incoming("This is an existing client's confidential question")
    await harness.drain()
    assert harness.model.calls == [] and harness.sender.sent == []
    assert "confidential" not in harness.store.rows("SELECT text FROM messages")[0]["text"]


async def test_demo_to_lead_to_discussion_to_human(harness):
    cid = await harness.enroll()
    assert "AI assistant" in harness.sender.sent[-1][1]
    harness.incoming("My name is Asha. My business is Lotus Retail. Problem: manual follow ups")
    await harness.drain()
    lead = harness.store.one("SELECT * FROM leads WHERE contact_id=?", (cid,))
    assert lead["name"] == "Asha" and lead["business"] == "Lotus Retail"
    assert lead["budget"] is None and lead["timeline"] is None
    harness.incoming("Please schedule a discussion with your team")
    await harness.drain()
    # Auto-confirm (default): the bot offers the visiting hours and asks for a day.
    assert "We're open 9 AM to 6 PM. Which day" in harness.sender.sent[-1][1]
    assert harness.store.one("SELECT next_step FROM leads")["next_step"] == "Discussion requested"
    count = len(harness.sender.sent)
    harness.incoming("HUMAN")
    harness.incoming("DEMO")
    harness.incoming("More questions")
    await harness.drain()
    assert len(harness.sender.sent) == count
    assert harness.store.detail(cid)["contact"]["state"] == "human"


async def test_duplicate_deliveries_produce_one_reply(harness):
    harness.incoming("DEMO", event_id="duplicate")
    harness.incoming("DEMO", event_id="duplicate")
    await harness.drain()
    assert len(harness.sender.sent) == 1
    assert len(harness.store.rows("SELECT * FROM events")) == 1


async def test_two_contacts_do_not_share_history_or_leads(harness):
    await harness.enroll("sim-alice")
    harness.incoming("My business is Alice Secret Bakery", "sim-alice")
    await harness.drain()
    await harness.enroll("sim-bob")
    harness.incoming("Do you remember my business?", "sim-bob")
    await harness.drain()
    assert "Alice Secret" not in json.dumps(harness.model.calls[-1])
    assert "Alice Secret" not in harness.sender.sent[-1][1]


async def test_burst_order_excludes_future_messages_and_keeps_prior_replies(harness):
    await harness.enroll()
    for message in ["My business is FIRST", "My name is SECOND", "THIRD question"]:
        harness.incoming(message)
    await harness.drain()
    assert len(harness.model.calls) == 3
    assert "SECOND" not in json.dumps(harness.model.calls[0])
    assert "THIRD" not in json.dumps(harness.model.calls[1])
    assert harness.model.calls[1]["history"][-1]["text"] == "My name is SECOND"
    assert any(
        m["direction"] == "outgoing" and "saved" in m["text"]
        for m in harness.model.calls[1]["history"]
    )
    assert [x[0] for x in harness.sender.sent] == ["sim-alice"] * 4


@pytest.mark.parametrize(
    "stop",
    [
        "STOP",
        "Please stop messaging me",
        "बंद करो",
        "બંધ કરો",
        "HUMAN",
        "I want to speak to a person",
        "मुझे इंसान से बात करनी है",
        "મારે માણસ સાથે વાત કરવી છે",
    ],
)
async def test_control_requests_cancel_queued_reply(harness, stop):
    await harness.enroll()
    harness.incoming("Can you explain your services?")
    harness.incoming(stop)
    await harness.drain()
    assert len(harness.sender.sent) == 1
    assert harness.store.stats()["queue"] == 0


async def test_pause_during_llm_blocks_both_lead_write_and_send(harness):
    cid = await harness.enroll()
    started, finish = asyncio.Event(), asyncio.Event()

    class SlowModel:
        async def generate(self, history, lead, language, knowledge):
            started.set()
            await finish.wait()
            mid = next(m["id"] for m in reversed(history) if m["direction"] == "incoming")
            fact = LeadFact(field="name", value="Asha", evidence="My name is Asha", message_id=mid)
            return ModelResult(Decision(action="save_lead", facts=[fact], reply="Thanks Asha"))

    harness.worker.model = SlowModel()
    # Visit requests are answered by trusted booking code without the model, so use a
    # message that reaches the model and would save a lead fact.
    harness.incoming("My name is Asha")
    task = asyncio.create_task(harness.worker.tick())
    await started.wait()
    harness.store.control(cid, "pause")
    finish.set()
    await task
    await harness.drain()
    assert harness.store.rows("SELECT * FROM leads") == []
    assert len(harness.sender.sent) == 1


async def test_pause_and_resume_during_generation_does_not_revive_old_reply(harness):
    cid = await harness.enroll()
    harness.incoming("A question")
    job = harness.store.claim_job()
    _, history, _ = harness.store.context(job)
    harness.store.control(cid, "pause")
    harness.store.control(cid, "resume")
    assert not harness.store.finish_job(job, "This should never send", [], history)
    await harness.drain()
    assert len(harness.sender.sent) == 1


async def test_takeover_blocks_an_outbox_reply_before_submission(harness):
    cid = await harness.enroll()
    harness.incoming("What services do you offer?")
    await harness.worker.tick()
    assert harness.store.one("SELECT COUNT(*) n FROM outbox WHERE state='ready'")["n"] == 1
    harness.store.control(cid, "pause")
    await harness.drain()
    assert len(harness.sender.sent) == 1


async def test_repeated_demo_cannot_reset_reply_budget(settings):
    settings.max_demo_replies_per_session = 2
    h = Harness(settings)
    await h.enroll()
    h.incoming("DEMO")
    await h.drain()
    for _ in range(3):
        h.incoming("DEMO")
        await h.drain()
    assert len(h.sender.sent) == 2


async def test_expired_session_and_reply_window_block_sends(harness):
    cid = await harness.enroll()
    harness.incoming("Services please")
    await harness.worker.tick()
    with harness.store.transaction() as con:
        con.execute("UPDATE sessions SET expires_at=? WHERE contact_id=?", (time.time() - 1, cid))
    await harness.drain()
    assert len(harness.sender.sent) == 1
    with harness.store.transaction() as con:
        con.execute("UPDATE contacts SET last_inbound=? WHERE id=?", (time.time() - 86401, cid))
    with pytest.raises(ValueError, match="window"):
        harness.store.control(cid, "reset")


@pytest.mark.parametrize("kind", ["image", "audio", "document"])
async def test_media_is_not_fabricated(harness, kind):
    await harness.enroll()
    harness.incoming("", kind=kind)
    await harness.drain()
    assert harness.sender.sent[-1][1] == copy("media", "en")
    assert harness.model.calls == []


@pytest.mark.parametrize(
    ("message", "language"),
    [("हिंदी में बात करें", "hi"), ("ગુજરાતીમાં વાત કરો", "gu"), ("Please speak English", "en")],
)
async def test_language_routing(harness, message, language):
    await harness.enroll()
    harness.incoming(message)
    await harness.drain()
    assert harness.sender.sent[-1][1] == copy("discovery", language)


async def test_model_timeout_has_one_bounded_fallback(harness):
    await harness.enroll()

    class TimeoutModel:
        async def generate(self, *args):
            raise TimeoutError("private request and key must not enter logs")

    harness.worker.model = TimeoutModel()
    harness.incoming("Services please")
    await harness.drain()
    assert harness.sender.sent[-1][1] == copy("fallback", "en")
    assert len(harness.sender.sent) == 2
    assert harness.store.one("SELECT result FROM usage")["result"] == "TimeoutError"


async def test_unproven_lead_fact_and_forged_meeting_action_rejected(harness):
    cid = await harness.enroll()

    class ForgedModel:
        async def generate(self, history, *args):
            return ModelResult(
                Decision(
                    action="request_meeting",
                    reply="I booked a meeting and saved your budget of INR 5000",
                    facts=[
                        LeadFact(
                            field="budget",
                            value="5000",
                            evidence="budget 5000",
                            message_id=history[-1]["id"],
                        )
                    ],
                )
            )

    harness.worker.model = ForgedModel()
    harness.incoming("What do you do?")
    await harness.drain()
    assert harness.store.detail(cid)["lead"] is None
    assert "booked" not in harness.sender.sent[-1][1]
    assert "5000" not in harness.sender.sent[-1][1]


async def test_price_request_never_uses_invented_model_amount(harness):
    await harness.enroll()

    class PriceModel:
        async def generate(self, *args):
            return ModelResult(Decision(reply="Only INR 999", action="quote", price_id="fake"))

    harness.worker.model = PriceModel()
    harness.incoming("How much does it cost?")
    await harness.drain()
    assert harness.sender.sent[-1][1] == copy("price", "en")


async def test_global_off_persists_and_global_on_does_not_resume(harness):
    cid = await harness.enroll()
    harness.store.global_control(False)
    assert Store(harness.settings).stats()["automation_enabled"] is False
    harness.incoming("DEMO", "sim-new")
    await harness.drain()
    assert len(harness.sender.sent) == 1
    harness.store.global_control(True)
    harness.incoming("DEMO")
    await harness.drain()
    assert harness.store.detail(cid)["contact"]["state"] == "human"


async def test_manual_reply_requires_pause_and_preserves_sender(harness):
    cid = await harness.enroll()
    with pytest.raises(ValueError, match="Pause"):
        harness.store.queue_manual(cid, "Hello from the team")
    harness.store.control(cid, "pause")
    harness.store.queue_manual(cid, "Hello from the team")
    await harness.drain()
    assert harness.sender.sent[-1][:2] == ("sim-alice", "Hello from the team")


async def test_echo_pauses_only_manual_app_messages(harness):
    cid = await harness.enroll()
    outgoing = harness.store.one("SELECT provider_id FROM outbox")
    harness.store.ingest(
        [
            IncomingEvent(
                key="own-echo",
                kind="echo",
                sender="sim-alice",
                provider_id=outgoing["provider_id"],
                timestamp=time.time(),
            )
        ]
    )
    assert harness.store.detail(cid)["contact"]["state"] == "bot"
    harness.store.ingest(
        [
            IncomingEvent(
                key="manual-echo",
                kind="echo",
                sender="sim-alice",
                provider_id="manual-msg",
                text="I'll help you",
                timestamp=time.time(),
            )
        ]
    )
    assert harness.store.detail(cid)["contact"]["state"] == "human"


async def test_manual_app_reply_is_available_after_intentional_resume(harness):
    cid = await harness.enroll()
    harness.store.ingest(
        [
            IncomingEvent(
                key="manual-context",
                kind="echo",
                sender="sim-alice",
                provider_id="app-manual-context",
                text="Our team will review your enquiry.",
                timestamp=time.time(),
            )
        ]
    )
    harness.store.control(cid, "resume")
    harness.incoming("What did the person say earlier?")
    await harness.drain()
    assert "Our team will review your enquiry." in json.dumps(harness.model.calls[-1]["history"])


async def test_failed_delivery_overrides_submitted_and_cannot_be_downgraded_by_late_sent(harness):
    await harness.enroll()
    row = harness.store.one("SELECT * FROM outbox")
    with harness.store.transaction() as con:
        con.execute("UPDATE outbox SET state='submitted' WHERE id=?", (row["id"],))
    for i, status in enumerate(["failed", "sent"]):
        harness.store.ingest(
            [
                IncomingEvent(
                    key=f"delivery-{i}",
                    kind="status",
                    sender="sim-alice",
                    provider_id=row["provider_id"],
                    status=status,
                    timestamp=time.time(),
                )
            ]
        )
    harness.store.send_result(row["id"], "submitted", row["provider_id"])
    assert harness.store.one("SELECT state FROM outbox")["state"] == "failed"


async def test_unknown_send_pauses_and_is_not_retried(harness):
    cid = await harness.enroll()

    class UnknownSender:
        calls = 0

        async def send_text(self, *args):
            self.calls += 1
            return SendResult("unknown", error="read_timeout")

    sender = UnknownSender()
    harness.worker.sender = sender
    harness.incoming("Services please")
    await harness.drain()
    harness.incoming("Another question")
    await harness.drain()
    assert sender.calls == 1 and harness.store.detail(cid)["contact"]["state"] == "human"
    unknown = harness.store.one("SELECT * FROM outbox WHERE state='unknown'")
    harness.store.resolve_unknown(unknown["id"], "not_sent")
    assert harness.store.stats()["uncertain"] == 0


async def test_authenticated_delivery_reconciles_unknown_and_does_not_trigger_ai(harness):
    await harness.enroll()
    row = harness.store.one("SELECT * FROM outbox")
    with harness.store.transaction() as con:
        con.execute("UPDATE outbox SET state='unknown',provider_id=NULL WHERE id=?", (row["id"],))
        con.execute("UPDATE messages SET provider_id=NULL WHERE id=?", (row["message_id"],))
    event = IncomingEvent(
        key="status1",
        kind="status",
        sender="sim-alice",
        timestamp=time.time(),
        provider_id="provider-response",
        status="delivered",
        callback_id=row["id"],
    )
    harness.store.ingest([event])
    harness.store.ingest(
        [
            IncomingEvent(
                key="status2",
                kind="status",
                sender="sim-alice",
                timestamp=time.time(),
                provider_id="provider-response",
                status="sent",
            )
        ]
    )
    await harness.drain()
    assert harness.store.one("SELECT state FROM outbox")["state"] == "delivered"
    assert harness.model.calls == [] and len(harness.sender.sent) == 1


async def test_restart_never_blindly_resends_inflight_or_stale_jobs(harness):
    cid = await harness.enroll()
    harness.incoming("Services please")
    await harness.worker.tick()
    pending = harness.store.claim_send()
    assert pending
    restarted = Store(harness.settings)
    restarted.initialize()
    restarted.recover()
    assert (
        restarted.one("SELECT state FROM outbox WHERE id=?", (pending["id"],))["state"] == "unknown"
    )
    assert restarted.detail(cid)["contact"]["state"] == "human"
    await harness.drain()
    assert len(harness.sender.sent) == 1


async def test_last_reply_reservation_can_retry_without_exceeding_cap(settings):
    settings.max_demo_replies_per_session = 1
    h = Harness(settings)
    h.incoming("DEMO")
    await h.worker.tick()
    first = h.store.claim_send()
    assert first and first["attempts"] == 1
    h.store.send_result(first["id"], "retry")
    retry = h.store.claim_send()
    assert retry and retry["attempts"] == 2
    assert h.store.detail(1)["contact"]["reply_count"] == 1


async def test_backup_is_consistent_and_does_not_overwrite(harness, tmp_path):
    cid = await harness.enroll()
    harness.incoming("My business is Backup Bakery")
    await harness.drain()
    destination = tmp_path / "backup.sqlite3"
    harness.store.backup(destination)
    settings = harness.settings.model_copy(update={"database_path": destination})
    assert Store(settings).detail(cid)["lead"]["business"] == "Backup Bakery"
    with pytest.raises(ValueError, match="already exists"):
        harness.store.backup(destination)


async def test_queue_backpressure_can_be_retried_without_duplicate_work(settings):
    settings.max_pending_jobs = 1
    h = Harness(settings)
    h.incoming("DEMO")
    with pytest.raises(QueueFull):
        h.incoming("First question", event_id="retry-me")
    await h.drain()
    h.incoming("First question", event_id="retry-me")
    await h.drain()
    assert len(h.sender.sent) == 2


async def test_old_demo_webhook_cannot_reactivate_session(harness):
    harness.incoming("DEMO", stamp=time.time() - 1000)
    await harness.drain()
    assert harness.sender.sent == []


@pytest.mark.parametrize(
    "text",
    [
        "Don't book a meeting",
        "Can your bot book a meeting?",
        "How do I schedule a meeting?",
        "मीटिंग बुक मत करें",
        "મીટિંગ નહીં ગોઠવો",
    ],
)
async def test_meeting_capability_questions_and_negations_do_not_save_requests(harness, text):
    cid = await harness.enroll()
    harness.incoming(text)
    await harness.drain()
    assert harness.store.detail(cid)["lead"] is None


async def test_approved_contact_information_is_available_without_model_invention(harness):
    await harness.enroll()
    harness.incoming("What are your contact details?")
    await harness.drain()
    assert "hello@letsautomation.com" in harness.sender.sent[-1][1]
    assert "+91 76002 40065" in harness.sender.sent[-1][1]
    assert harness.model.calls == []


async def test_reset_forgets_chat_context_but_retains_audited_lead(harness):
    cid = await harness.enroll()
    harness.incoming("Remember this private temporary detail")
    await harness.drain()
    harness.store.control(cid, "reset")
    harness.incoming("Services please")
    await harness.drain()
    assert "private temporary" not in json.dumps(harness.model.calls[-1]["history"])


async def test_expired_demo_does_not_retain_later_ordinary_customer_text(harness):
    cid = await harness.enroll()
    with harness.store.transaction() as con:
        con.execute("UPDATE sessions SET expires_at=? WHERE contact_id=?", (time.time() - 1, cid))
    harness.incoming("Private non-demo customer details")
    assert "Private non-demo" not in str(harness.store.detail(cid))


async def test_worker_lock_prevents_two_active_workers(harness):
    from app.worker import Worker

    second = Worker(
        harness.settings, harness.store, harness.worker.knowledge, harness.model, harness.sender
    )
    await harness.worker.start()
    try:
        with pytest.raises(RuntimeError, match="Another worker"):
            await second.start()
    finally:
        await harness.worker.stop()
        await second.stop()
