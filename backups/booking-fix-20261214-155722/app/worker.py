import asyncio
import logging
import time

from filelock import FileLock, Timeout

from app.config import Settings
from app.knowledge import Knowledge
from app.llm import make_model
from app.models import Decision
from app.policy import asks_contact, asks_meeting, asks_price, copy, safe_model_reply
from app.store import Store
from app.whatsapp import make_sender

log = logging.getLogger(__name__)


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
        started = time.monotonic()
        try:
            async with asyncio.timeout(self.settings.model_timeout_seconds):
                result = await self.model.generate(history, lead, lang, self.knowledge)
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
