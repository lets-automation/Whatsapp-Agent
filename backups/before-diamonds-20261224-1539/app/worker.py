import asyncio
import logging
import time

import httpx
from filelock import FileLock, Timeout

from app import booking
from app.config import Settings
from app.knowledge import Knowledge
from app.llm import make_model
from app.models import Decision, LeadFact, Requirement
from app.policy import (
    asks_contact,
    asks_meeting,
    asks_negotiation,
    asks_price,
    copy,
    safe_text,
    stated_budget,
    stated_name,
)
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
        """Handle visit bookings with trusted code, before the model.

        Offers the visiting hours, books a time inside them as Confirmed, asks again for
        times outside them, and answers "is my slot booked?" from the real status.
        """
        text = job["text"] or ""
        plan = booking.plan_for(
            self.store,
            job["contact_id"],
            text,
            history,
            lang,
            time.time(),
            self.settings.business_utc_offset_minutes,
            asks_meeting(text),
        )
        if plan is None:
            return False
        facts, needs = [], []
        if budget := stated_budget(text):
            said = {"value": budget[0], "evidence": budget[0], "message_id": job["message_id"]}
            facts = [LeadFact(field="budget", **said)]
            if any(f.key == "budget" for f in self.knowledge.domain.fields):
                needs = [Requirement(key="budget", **said)]
        if name := stated_name(text):
            facts.append(
                LeadFact(field="name", value=name, evidence=name, message_id=job["message_id"])
            )
        self.store.finish_job(
            job,
            plan.reply[: self.settings.max_reply_characters],
            facts,
            history,
            pack=self.pack,
            requirements=needs,
            meeting=plan.meeting,
            slot=plan.slot,
            booking_state=plan.booking_state,
            audit=plan.audit,
        )
        return True

    @property
    def pack(self) -> str:
        return self.knowledge.directory.name

    async def process(self, job):
        session, history, lead = self.store.context(job)
        lang = session["language"]
        if job["kind"] == "welcome":
            self.store.finish_job(job, copy("welcome", lang), [], history, pack=self.pack)
            return
        if job["message_type"] != "text":
            self.store.finish_job(job, copy("media", lang), [], history, pack=self.pack)
            return
        if asks_contact(job["text"]):
            self.store.finish_job(
                job, self.knowledge.contact_reply(lang), [], history, pack=self.pack
            )
            return
        if self.booking_reply(job, history, lang):
            return
        if self.knowledge.domain.negotiation_handoff and asks_negotiation(job["text"]):
            self.store.finish_job(
                job,
                copy("handoff_ack", lang),
                [],
                history,
                pack=self.pack,
                handoff="Asked about a discount, final price or closing the deal",
            )
            return
        status = booking.state(
            self.store, job["contact_id"], offset=self.settings.business_utc_offset_minutes
        )
        saved = self.store.requirement(job["contact_id"], self.pack)
        lead["requirement"] = {k: v["value"] for k, v in saved.items()}
        lead = dict(lead, store_visiting_hours=booking.hours_text(*booking.hours(self.store)))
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
            self.store.finish_job(job, copy("fallback", lang), [], history, pack=self.pack)
            return
        # The model recognises Hindi or Gujarati typed in English letters; keep its reading.
        if decision.language != lang and "language" in decision.model_fields_set:
            lang = decision.language
            self.store.set_language(job["contact_id"], lang)
        # A late AI completion must not modify a newly resumed/reset session.
        with self.store.transaction() as con:
            if not self.store.eligible(con, job["contact_id"], job["generation"], time.time()):
                con.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job["id"],))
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
        keys = {f.key for f in self.knowledge.domain.fields}
        needs = [
            r
            for r in decision.requirements
            if r.key in keys and r.evidence in sources.get(r.message_id, "")
        ]
        needs, forget = self.knowledge.settle(saved, needs)
        if decision.action == "handoff":
            self.store.finish_job(
                job,
                copy("handoff_ack", lang),
                facts,
                history,
                pack=self.pack,
                requirements=needs,
                forget=forget,
                handoff="Asked for a person or needs help the assistant can't give",
            )
            return
        picked = self.knowledge.find_items(decision.item_ids)
        stated = {k: v for k, v in lead["requirement"].items() if k not in forget}
        stated |= {r.key: r.value for r in needs}
        items, exact = self.knowledge.fit(picked, stated)
        offered = []
        meeting = asks_meeting(job["text"])
        # An explicit visit/meeting request wins over a price mention in the same message
        # ("I'd like to visit the showroom, my budget is 2 lakh") so the request is saved.
        if meeting:
            reply = copy("meeting_saved", lang)
        elif picked and not items:
            reply = copy("items_none", lang)
        elif not items and (asks_price(job["text"]) or decision.action == "quote"):
            reply = self.knowledge.price_reply(
                self.knowledge.price_for(decision.price_id, job["text"]), lang
            )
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
            own = safe_text(decision.reply, secrets, self.settings.max_reply_characters)
            reply = own or copy("unknown", lang)
            if items:
                reply = self.knowledge.items_reply(
                    items, own if exact else copy("items_closest", lang), lang
                )
                offered = [i.id for i in items]
            elif decision.action == "request_meeting":
                # The model may only offer a visit; the customer's own words must ask for one.
                hours = booking.hours_text(*booking.hours(self.store))
                reply = copy("visit_ask_day", lang).replace("{hours}", hours)
            elif facts and decision.action == "save_lead":
                reply = copy("lead_saved", lang) + " " + reply
        self.store.finish_job(
            job,
            reply[: self.settings.max_reply_characters],
            facts,
            history,
            meeting,
            pack=self.pack,
            requirements=needs,
            forget=forget,
            offered=offered,
        )
