import asyncio
import re
import time

import httpx
from filelock import FileLock, Timeout

from app import booking
from app.config import Settings
from app.domain import words
from app.knowledge import Knowledge
from app.llm import make_model
from app.logs import logger, where
from app.models import Decision, LeadFact, Requirement
from app.policy import (
    asks_contact,
    asks_list,
    asks_meeting,
    asks_negotiation,
    asks_person,
    asks_photo,
    asks_price,
    copy,
    is_greeting,
    safe_text,
    stated_budget,
    stated_name,
    typed_language,
)
from app.store import Store
from app.typos import heard, tidy
from app.whatsapp import make_sender

TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def transient(exc: Exception) -> bool:
    """Provider hiccups worth one more try: overload, rate limit, 5xx, dropped connection."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in TRANSIENT_STATUS or code >= 500
    return type(exc).__name__ == "ServerError" or isinstance(exc, httpx.TransportError)


def failure(exc: Exception) -> str:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return type(exc).__name__ + (f" {code}" if isinstance(code, int) else "")


def says_nothing(decision) -> bool:
    decision = Decision.model_validate(decision)
    return decision.action == "reply" and not decision.reply.strip() and not decision.item_ids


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
            logger.error("Another agent is already using this database. Run deploy.bat stop first.")
            raise RuntimeError(
                "Another worker already owns this database. Run one Uvicorn worker."
            ) from exc
        try:
            self.store.recover()
            self.task = asyncio.create_task(self.run())
            logger.info("Worker started")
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
            logger.info("Worker stopped")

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
                logger.error("Worker operation failed: {}", where(exc))
                await asyncio.sleep(1)

    async def tick(self):
        pending = self.store.claim_send()
        if pending:
            with logger.contextualize(chat=pending["contact_id"]):
                await self.send(pending)
            return True
        job = self.store.claim_job()
        if not job:
            return False
        with logger.contextualize(chat=job["contact_id"]):
            try:
                await self.process(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.store.fail_job(job["id"], type(exc).__name__)
                logger.error("Job {} failed, the customer got no reply: {}", job["id"], where(exc))
        return True

    async def send(self, pending):
        """Submit one queued message or photo and record the outcome."""
        what = {"photo": "Photo", "manual": "Team reply"}.get(pending["kind"], "Reply")
        started = time.monotonic()
        # claim_send checks ownership, generation, expiry and reply window immediately
        # before this await. Once HTTP submission starts it cannot be recalled.
        try:
            if pending["kind"] == "photo":
                result = await self.sender.send_photo(
                    pending["whatsapp_id"], pending["media"], pending["text"], pending["id"]
                )
            else:
                result = await self.sender.send_text(
                    pending["whatsapp_id"], pending["text"], pending["id"]
                )
        except asyncio.CancelledError:
            self.store.send_result(pending["id"], "unknown", error="send_interrupted")
            raise
        except Exception as exc:
            self.store.send_result(pending["id"], "unknown", error="unexpected_send_failure")
            logger.error("{} may or may not have been sent: {}", what, where(exc))
            return
        if result.state == "retry" and pending["attempts"] >= self.settings.max_send_attempts:
            result.state, result.error = "failed", "retry_limit_reached"
        self.store.send_result(
            pending["id"],
            result.state,
            result.provider_id,
            result.error,
            max(result.retry_after, 2 ** pending["attempts"]) if result.state == "retry" else 0,
        )
        took = time.monotonic() - started
        if result.state in {"submitted", "delivered"}:
            waited = time.time() - pending["created_at"]
            logger.info("{} sent in {:.1f}s ({:.1f}s after it was ready)", what, took, waited)
        elif result.state == "retry":
            logger.warning(
                "{} not sent ({}), attempt {}; trying again",
                what,
                result.error,
                pending["attempts"],
            )
        elif result.state == "unknown":
            logger.error(
                "{} may or may not have been sent ({}); check it in the Inbox", what, result.error
            )
        else:
            logger.error("{} was not sent ({})", what, result.error)

    async def generate(self, history, lead, lang):
        """Call the model, retrying transient provider errors within the overall timeout."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.model_timeout_seconds
        attempt, empty = 0, None
        while True:
            attempt += 1
            try:
                async with asyncio.timeout_at(deadline):
                    result = await self.model.generate(history, lead, lang, self.knowledge)
                if empty:
                    result.input_tokens += empty.input_tokens
                    result.output_tokens += empty.output_tokens
                elif says_nothing(result.decision) and deadline - loop.time() > 5:
                    # Gemini sometimes returns a valid answer with no text, even to "Hello".
                    logger.warning("AI returned an empty answer, asking once more")
                    empty = result
                    continue
                return result
            except Exception as exc:
                if empty:
                    return empty  # still usable: trusted wording fills in
                wait = min(2.0 ** (attempt - 1), 4.0)
                if (
                    attempt >= self.settings.model_attempts
                    or not transient(exc)
                    or deadline - loop.time() < wait + 2
                ):
                    raise
                logger.warning(
                    "AI call failed ({}), trying again (attempt {})", failure(exc), attempt + 1
                )
                await asyncio.sleep(wait)

    def booking_reply(self, job, history, lang, handoff=None) -> bool:
        """Handle visit bookings with trusted code, before the model.

        Offers the visiting hours, books a time inside them as Confirmed, asks again for
        times outside them, and answers "is my slot booked?" from the real status.
        """
        text = tidy(job["text"])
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
        if name := stated_name(job["text"] or ""):
            facts.append(
                LeadFact(field="name", value=name, evidence=name, message_id=job["message_id"])
            )
        reply = plan.reply + ("\n\n" + copy("handoff_ack", lang) if handoff else "")
        self.store.finish_job(
            job,
            reply[: self.settings.max_reply_characters],
            facts,
            history,
            pack=self.pack,
            requirements=needs,
            meeting=plan.meeting,
            slot=plan.slot,
            booking_state=plan.booking_state,
            audit=plan.audit,
            handoff=handoff,
        )
        logger.info(
            "Answered by the visit booking step{}{}",
            f", booking {plan.booking_state or 'requested'}"
            if plan.booking_state is not None
            else "",
            ", handed to the team" if handoff else "",
        )
        return True

    @property
    def pack(self) -> str:
        return self.knowledge.directory.name

    async def process(self, job):
        session, history, lead = self.store.context(job)
        lang = session["language"]
        logger.debug("Working on job {} ({} earlier messages)", job["id"], len(history))
        if job["kind"] == "welcome":
            logger.info("Answered with the welcome message")
            self.store.finish_job(job, copy("welcome", lang), [], history, pack=self.pack)
            return
        if job["message_type"] != "text":
            logger.info("Customer sent a {}: asked them to type instead", job["message_type"])
            self.store.finish_job(job, copy("media", lang), [], history, pack=self.pack)
            return
        said = tidy(job["text"])  # typos corrected, for the fixed rules only
        if asks_contact(said):
            logger.info("Answered with the approved contact details")
            self.store.finish_job(
                job, self.knowledge.contact_reply(lang), [], history, pack=self.pack
            )
            return
        bargaining = self.knowledge.domain.negotiation_handoff and asks_negotiation(said)
        # "Is the price flexible?" is about price, not flexible visit timing. "I'll take that
        # one" can still pick a visit time, so bookings are checked first for it.
        about_price = asks_price(said) or "%" in job["text"]
        price_talk = bargaining and about_price and not asks_meeting(said)
        # "Can I visit tomorrow at 3? Any discount?" books the visit and tells the team.
        both = "Asked about a discount or price while booking a visit"
        handoff = both if bargaining and about_price else None
        if not price_talk and self.booking_reply(job, history, lang, handoff):
            return
        if bargaining:
            logger.info("Price talk: handed to the team")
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
        # What was asked in an earlier chat (before a reset, or a day ago) must not limit this one.
        stale = {k for k, v in saved.items() if v["message_id"] < session["history_start"]}
        saved = {k: v for k, v in saved.items() if k not in stale}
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
            logger.info(
                "AI answered in {:.1f}s: action {}, language {}, {} item(s), {} + {} tokens",
                time.monotonic() - started,
                decision.action,
                decision.language,
                len(decision.item_ids),
                result.input_tokens,
                result.output_tokens,
            )
        except Exception as exc:
            logger.error(
                "AI gave no usable answer in {:.1f}s ({}): sent the apology message",
                time.monotonic() - started,
                failure(exc),
            )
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
        clear = typed_language(job["text"])
        if not clear and decision.language != lang and "language" in decision.model_fields_set:
            lang = decision.language
            self.store.set_language(job["contact_id"], lang)
        # A late AI completion must not modify a newly resumed/reset session.
        with self.store.transaction() as con:
            if not self.store.eligible(con, job["contact_id"], job["generation"], time.time()):
                con.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job["id"],))
                logger.info("AI answer dropped: the chat was paused, reset or taken over meanwhile")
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
            if r.key in keys
            and heard(r.evidence, sources.get(r.message_id, ""))
            and self.knowledge.is_preference(r.key, r.value)
        ]
        needs, forget = self.knowledge.settle(saved, needs)
        if needs:
            forget = forget | stale  # a new enquiry replaces the old one on the dashboard too
        again = False
        if asks_photo(said) and not self.knowledge.find_items(decision.item_ids):
            # "Send a photo" means the items just shown.
            shown = self.store.offered(job["contact_id"], self.pack)[-3:]
            if any(i.photo for i in self.knowledge.find_items(shown)):
                decision.action, decision.item_ids, decision.reply = "show_items", shown, ""
                again = True
        wants_list = asks_list(said) and not asks_price(said)
        if wants_list and self.knowledge.items and not asks_person(said):
            if decision.action == "handoff":
                decision.action = "reply"  # the assistant can send a list itself
        if decision.action == "handoff":
            logger.info("The AI handed the chat to the team")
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
        items, exact = (picked, True) if again else self.knowledge.fit(picked, stated)
        offered, photos, too_low, closest = [], [], False, "items_closest"
        if wants_list and not again and decision.action in {"reply", "save_lead", "show_items"}:
            # "Can you send a list?" gets the list, never another question.
            seen = self.store.offered(job["contact_id"], self.pack)
            listed, listed_exact = self.knowledge.choices(stated, seen=seen)
            if all(i.id in seen for i in listed):
                # Everything matching was already shown: open up to the wider stock.
                wide = {k: v for k, v in stated.items() if k in {"piece", "category", "budget"}}
                listed, listed_exact = self.knowledge.choices(wide, seen=seen)
            if not listed and "budget" in stated and self.knowledge.sells(stated):
                # Nothing is that cheap: still answer with a list, lowest prices first.
                free = {k: v for k, v in stated.items() if k != "budget"}
                listed, listed_exact = self.knowledge.choices(free, limit=len(self.knowledge.items))
                listed, listed_exact, closest = listed[:3], False, "items_over_budget"
            if listed:
                picked = items = listed
                exact, decision.reply = listed_exact, ""
        elif not picked and decision.action in {"reply", "save_lead", "show_items"}:
            # "2 carat lab-grown oval?" describes an item: show it, not just "yes, we have it".
            details = {k for i in self.knowledge.items for k in i.attributes}
            details |= {"piece", "category", "budget"}
            now = {n.key for n in needs if n.message_id == job["message_id"]} & details
            if len(now) >= 2:
                listed, listed_exact = self.knowledge.choices(stated, limit=3)
                too_low = "budget" in now and not listed and self.knowledge.sells(stated)
                if listed and (listed_exact or decision.action == "show_items"):
                    picked = items = listed
                    exact, decision.reply = listed_exact, ""
        meeting = asks_meeting(said)
        if says_nothing(decision) and not items and not meeting and not asks_price(said):
            # The AI gave no answer even when asked again. "Ring" still deserves rings.
            kinds = set().union(*(words(i.category) for i in self.knowledge.items))
            named = words(said) & kinds
            if named and len(said.split()) <= 8:
                wanted = {k: v for k, v in stated.items() if k != "category"}
                wanted["piece"] = " ".join(sorted(named))
                items, exact = self.knowledge.choices(wanted, limit=3)
                if not items:
                    items, exact = self.knowledge.choices({"piece": wanted["piece"]}, limit=3)
                    exact = False
                picked = items
                logger.info("Showing items for the customer's own words instead")
        # An explicit visit/meeting request wins over a price mention in the same message
        # ("I'd like to visit the showroom, my budget is 2 lakh") so the request is saved.
        if meeting:
            reply = copy("meeting_saved", lang)
        elif (picked and not items) or too_low:
            logger.info("Nothing fits the budget the customer gave in this chat")
            reply = copy("items_none", lang)
        elif not items and (asks_price(said) or decision.action == "quote"):
            reply = self.knowledge.price_reply(
                self.knowledge.price_for(decision.price_id, said), lang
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
            if not own and decision.reply.strip():
                logger.warning("The AI's sentence was withheld by the safety filter")
            reply = own or copy("greeting" if is_greeting(said) else "unknown", lang)
            if items:
                script = {"hi": r"[\u0900-\u097f]", "gu": r"[\u0a80-\u0aff]"}.get(lang)
                if script and not re.search(script, own or ""):
                    own = None  # a sentence in another language above a Hindi or Gujarati reply
                intro = own if exact else copy(closest, lang)
                reply = self.knowledge.items_reply(items, intro, lang)
                room = self.settings.max_reply_characters - len(copy("auto_intro", lang)) - 2
                while len(reply) > room and len(items) > 1:
                    items = items[:-1]  # whole cards only, never half a price
                    reply = self.knowledge.items_reply(items, intro, lang)
                offered = [i.id for i in items]
                photos = self.knowledge.photos(items)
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
            photos=photos,
        )
        logger.info(
            "Reply ready: {} characters, items [{}], {} photo(s)",
            len(reply),
            ", ".join(offered),
            len(photos),
        )
