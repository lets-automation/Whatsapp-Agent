import asyncio
import logging
import time

import httpx
from filelock import FileLock, Timeout

from app import booking
from app.config import Settings
from app.knowledge import Knowledge
from app.llm import make_model
from app.models import Decision
from app.policy import asks_contact, asks_meeting, asks_price, copy, safe_model_reply
from app.store import Store
from app.whatsapp import make_sender

log = logging.getLogger(__name__)

TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def transient(exc: Exception) -> bool:
    """Provider hiccups worth one more try: overload, rate limit, 5xx, dropped connection."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in TRANSIENT_STATUS or code >= 500
    return type(exc).__name__ == "ServerError" or isinstance(exc, httpx.TransportError)


class Worker:
    def __init__(
        self, settings: Settings, store: Store, knowledge: Knowledge, model=None, sender=None
    ):
        self.settings, self.store, self.knowledge = settings, store, knowledge
        self.model = model or make_model(settings)
        self.sender = sender or make_sender(settings)
        self.task = None
        self.lock = FileLock(str(store.path) + ".worker.lock")
        self.last_error = None

    async def start(self):
        try:
            self.lock.acquire(timeout=0)
        except Timeout as exc:
            raise RuntimeError(
                "Another worker already owns this database. Run one Uvicorn worker."
            ) from exc
        try:
            self.store.recover()
            self.task = asyncio.create_task(self.run())
        except BaseException:
            self.lock.release()
            raise

    async def stop(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        try:
            await self.model.close()
            await self.sender.close()
        finally:
            self.lock.release()

    async def run(self):
        while True:
            try:
                worked = await self.tick()
                self.last_error = None
                if not worked:
                    await asyncio.sleep(self.settings.worker_poll_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Never log exception strings: providers can include credentials or content.
                self.last_error = type(exc).__name__
                log.error("Worker operation failed (%s)", self.last_error)
                await asyncio.sleep(1)

    async def tick(self):
        pending = self.store.claim_send()
        if pending:
            # claim_send checks ownership, generation, expiry and reply window immediately
            # before this await. Once HTTP submission starts it cannot be recalled.
            try:
                result = await self.sender.send_text(
                    pending["whatsapp_id"], pending["text"], pending["id"]
                )
            except asyncio.CancelledError:
                self.store.send_result(pending["id"], "unknown", error="send_interrupted")
                raise
            except Exception:
                self.store.send_result(pending["id"], "unknown", error="unexpected_send_failure")
                return True
            if result.state == "retry" and pending["attempts"] >= self.settings.max_send_attempts:
                result.state, result.error = "failed", "retry_limit_reached"
            self.store.send_result(
                pending["id"],
                result.state,
                result.provider_id,
                result.error,
                max(result.retry_after, 2 ** pending["attempts"]) if result.state == "retry" else 0,
            )
            return True
        job = self.store.claim_job()
        if not job:
            return False
        try:
            await self.process(job)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.store.fail_job(job["id"], type(exc).__name__)
            log.error("Job %s failed (%s)", job["id"], type(exc).__name__)
        return True

    async def generate(self, history, lead, lang):
        """Call the model, retrying transient provider errors within the overall timeout."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.model_timeout_seconds
        attempt = 0
        while True:
            attempt += 1
            try:
                async with asyncio.timeout_at(deadline):
                    return await self.model.generate(history, lead, lang, self.knowledge)
            except Exception as exc:
                wait = min(2.0 ** (attempt - 1), 4.0)
                if (
                    attempt >= self.settings.model_attempts
                    or not transient(exc)
                    or deadline - loop.time() < wait + 2
                ):
                    raise
                log.warning(
                    "Model call failed (%s); retrying, attempt %s", type(exc).__name__, attempt + 1
                )
                await asyncio.sleep(wait)

    def booking_reply(self, job, history, lang) -> bool:
        """Handle visit/appointment follow-ups with trusted code, before the model.

        Covers "is my slot booked?" and day/time answers such as "tomorrow after 2 pm" or
        "I am free" once a visit was requested or the bot asked for a time.
        """
        text = job["text"] or ""
        cid = job["contact_id"]
        current = booking.state(self.store, cid)
        active = current["state"] in booking.ACTIVE
        if booking.asks_status(text) and (active or booking.mentions_booking(text)):
            self.store.finish_job(job, booking.status_reply(current, lang), [], history)
            return True
        meeting = asks_meeting(text)
        awaiting = booking.asked_for_time(history)
        words = len(text.split())
        # Strong signals: an explicit request, booking words ("my appointment ... 2 pm"),
        # or the bot's own day/time question.
        strong = meeting or awaiting or (booking.mentions_booking(text) and words <= 20)
        # Weaker context: an open booking, or the bot just talked about a visit.
        nearby = active or booking.talking_about_visit(history)
        # Any earlier visit (even completed/cancelled) still makes a bare "tommorow" a time.
        earlier = current["state"] != "none"
        if not (strong or nearby or earlier):
            return False
        when = booking.parse_when(text, time.time(), self.settings.business_utc_offset_minutes)
        if not when:
            return False
        # A long message that merely mentions "tomorrow" is not an answer about a visit.
        if not strong and words > (12 if nearby else 5):
            return False
        new_request = meeting or not active
        # "I am free" / "any time" with no day or time of its own.
        vague = when.flexible and when.stored == booking.FLEXIBLE_ONLY
        reopen = current["state"] in {"completed", "cancelled"} or (
            current["state"] == "confirmed" and not vague and when.stored != current["preferred"]
        )
        if current["state"] == "confirmed" and not reopen and not meeting:
            # Repeating the confirmed time: just read back the real status.
            self.store.finish_job(job, booking.status_reply(current, lang), [], history)
            return True
        if vague and current["preferred"] and not new_request:
            # "I am free" after giving a time keeps the time they already gave.
            reply = copy("visit_time_noted", lang).replace("{when}", current["preferred"])
            self.store.finish_job(job, reply, [], history)
            return True
        if vague:
            reply = copy("visit_time_flexible", lang)
        elif meeting:
            reply = copy("meeting_saved_with_time", lang).replace("{when}", when.said)
        else:
            reply = copy("visit_time_noted", lang).replace("{when}", when.said)
        self.store.finish_job(
            job, reply, [], history, meeting=new_request, slot=when.stored, reopen=reopen
        )
        return True

    async def process(self, job):
        session, history, lead = self.store.context(job)
        lang = session["language"]
        if job["kind"] == "welcome":
            self.store.finish_job(job, copy("welcome", lang), [], history)
            return
        if job["message_type"] != "text":
            self.store.finish_job(job, copy("media", lang), [], history)
            return
        if asks_contact(job["text"]):
            self.store.finish_job(job, self.knowledge.contact_reply(lang), [], history)
            return
        if self.booking_reply(job, history, lang):
            return
        status = booking.state(self.store, job["contact_id"])
        if status["state"] != "none":
            # Lets the model talk about the visit without guessing its status.
            lead = dict(
                lead,
                visit_request_status=status["state"],
                preferred_visit_time=status["preferred"],
            )
        started = time.monotonic()
        try:
            result = await self.generate(history, lead, lang)
            decision = Decision.model_validate(result.decision)
            self.store.record_usage(
                job["id"],
                self.settings.llm_provider,
                result.input_tokens,
                result.output_tokens,
                int((time.monotonic() - started) * 1000),
                "ok",
            )
        except Exception as exc:
            self.store.record_usage(
                job["id"],
                self.settings.llm_provider,
                0,
                0,
                int((time.monotonic() - started) * 1000),
                type(exc).__name__,
            )
            self.store.finish_job(job, copy("fallback", lang), [], history)
            return
        # A late AI completion must not modify a newly resumed/reset session.
        with self.store.transaction() as con:
            if not self.store.eligible(con, job["contact_id"], job["generation"], time.time()):
                con.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job["id"],))
                return
            if decision.action == "handoff":
                self.store._pause(
                    con, job["contact_id"], "human", time.time(), "model_detected_human_request"
                )
                return
        sources = {
            m["id"]: m["text"]
            for m in history
            if m["direction"] == "incoming" and m["message_type"] == "text"
        }
        facts = [
            f
            for f in decision.facts
            if f.evidence in sources.get(f.message_id, "") and f.value in f.evidence
        ]
        meeting = asks_meeting(job["text"])
        # An explicit visit/meeting request wins over a price mention in the same message
        # ("I'd like to visit the showroom, my budget is 2 lakh") so the request is saved.
        if meeting:
            reply = copy("meeting_saved", lang)
        elif asks_price(job["text"]) or decision.action == "quote":
            reply = self.knowledge.price_reply(decision.price_id, lang)
            if len(reply) > self.settings.max_reply_characters:
                # Do not truncate a quotation and accidentally hide a recurring charge or scope.
                reply = copy("unknown", lang)
        else:
            secrets = [
                s.get_secret_value()
                for s in (
                    self.settings.admin_token,
                    self.settings.agent_api_token,
                    self.settings.gemini_api_key,
                    self.settings.whatsapp_access_token,
                    self.settings.meta_app_secret,
                    self.settings.provider_webhook_auth,
                    self.settings.webhook_verify_token,
                )
            ]
            reply = safe_model_reply(
                decision.reply, lang, secrets, self.settings.max_reply_characters
            )
            if facts and decision.action == "save_lead":
                reply = copy("lead_saved", lang) + " " + reply
        self.store.finish_job(
            job, reply[: self.settings.max_reply_characters], facts, history, meeting
        )
