import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from app import enquiries
from app.config import Settings
from app.logs import logger
from app.models import IncomingEvent, LeadFact
from app.policy import control_intent, copy, language_of
from app.typos import heard
from app.whatsapp import reason


class QueueFull(Exception):
    pass


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.path = settings.database_path.resolve()

    def connect(self):
        con = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=5000")
        return con

    @contextmanager
    def transaction(self):
        con = self.connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = self.connect()
        try:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version not in {0, 1}:
                raise RuntimeError(
                    "Unsupported database schema; restore the matching application version."
                )
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=FULL")
            con.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            # Columns added after a database was first created (no data is rewritten).
            have = {r[1] for r in con.execute("PRAGMA table_info(booking_slots)")}
            for column, kind in (
                ("visit_date", "TEXT"),
                ("visit_time", "TEXT"),
                ("pending_date", "TEXT"),
                ("pending_time", "TEXT"),
                ("stage", "TEXT NOT NULL DEFAULT ''"),
            ):
                if column not in have:
                    con.execute(f"ALTER TABLE booking_slots ADD COLUMN {column} {kind}")
            if "media" not in {r[1] for r in con.execute("PRAGMA table_info(messages)")}:
                con.execute("ALTER TABLE messages ADD COLUMN media TEXT NOT NULL DEFAULT ''")
            con.execute(
                "INSERT OR IGNORE INTO settings(key,value) VALUES ('transport_mode',?)",
                (self.settings.whatsapp_mode,),
            )
            if (
                con.execute("SELECT value FROM settings WHERE key='transport_mode'").fetchone()[0]
                != self.settings.whatsapp_mode
            ):
                raise RuntimeError(
                    "Use a separate DATABASE_PATH when changing WhatsApp mode, so rehearsal records cannot enter live chats."
                )
        finally:
            con.close()

    def rows(self, sql, values=()):
        con = self.connect()
        try:
            return [dict(r) for r in con.execute(sql, values).fetchall()]
        finally:
            con.close()

    def one(self, sql, values=()):
        rows = self.rows(sql, values)
        return rows[0] if rows else None

    @staticmethod
    def _enabled(con):
        return (
            con.execute("SELECT value FROM settings WHERE key='automation_enabled'").fetchone()[0]
            == "true"
        )

    @staticmethod
    def _cancel(con, contact_id):
        con.execute(
            "UPDATE jobs SET state='cancelled' WHERE contact_id=? AND state IN ('queued','processing')",
            (contact_id,),
        )
        con.execute(
            "UPDATE outbox SET state='cancelled' WHERE contact_id=? AND state IN ('ready','retry')",
            (contact_id,),
        )

    def _pause(self, con, contact_id, state, now, reason):
        con.execute(
            "UPDATE sessions SET state=?,generation=generation+1,control_at=? WHERE contact_id=?",
            (state, now, contact_id),
        )
        self._cancel(con, contact_id)
        con.execute(
            "INSERT INTO audit(contact_id,action,created_at) VALUES (?,?,?)",
            (contact_id, reason, now),
        )

    def ingest(self, events: list[IncomingEvent], now: float | None = None) -> int:
        now = time.time() if now is None else now
        accepted = 0
        # Each event commits independently. If capacity is reached, the provider can retry
        # the batch; already committed event keys remain idempotent.
        for event in events:
            note = None
            with self.transaction() as con:
                if con.execute("SELECT 1 FROM events WHERE event_key=?", (event.key,)).fetchone():
                    continue
                if event.kind == "status":
                    self._status(con, event, now)
                    con.execute(
                        "INSERT INTO events VALUES (?,?,?,?)",
                        (event.key, event.kind, now, json.dumps(asdict(event))),
                    )
                    accepted += 1
                    continue
                if event.timestamp > now + 300 or event.timestamp < 0:
                    logger.warning("Message ignored: its time is in the future; check the PC clock")
                    continue
                con.execute(
                    "INSERT OR IGNORE INTO contacts(whatsapp_id,created_at) VALUES (?,?)",
                    (event.sender, now),
                )
                contact = con.execute(
                    "SELECT * FROM contacts WHERE whatsapp_id=?", (event.sender,)
                ).fetchone()
                cid = contact["id"]
                con.execute("INSERT OR IGNORE INTO sessions(contact_id) VALUES (?)", (cid,))
                session = con.execute(
                    "SELECT * FROM sessions WHERE contact_id=?", (cid,)
                ).fetchone()
                if event.kind == "echo":
                    if not con.execute(
                        "SELECT 1 FROM messages WHERE provider_id=? AND direction IN ('outgoing','manual')",
                        (event.provider_id,),
                    ).fetchone():
                        con.execute(
                            "INSERT OR IGNORE INTO messages(contact_id,event_key,provider_id,direction,text,created_at) VALUES (?,?,?,'manual',?,?)",
                            (cid, event.key, event.provider_id, event.text, event.timestamp),
                        )
                        if event.timestamp >= session["control_at"]:
                            self._pause(con, cid, "human", now, "manual_app_reply")
                    con.execute(
                        "INSERT INTO events VALUES (?,?,?,?)",
                        (
                            event.key,
                            event.kind,
                            now,
                            json.dumps({"provider_id": event.provider_id}),
                        ),
                    )
                    accepted += 1
                    continue
                intent = control_intent(event.text) if event.message_type == "text" else None
                fresh = now - event.timestamp <= self.settings.max_job_age_seconds
                # Automatic enrollment never overrides STOP or human takeover.
                auto_start = (
                    self.settings.bot_default_enabled
                    and fresh
                    and event.timestamp >= session["control_at"]
                    and self._enabled(con)
                    and session["state"] in {"idle", "bot"}
                    and intent not in {"stop", "human"}
                )
                retain = (
                    auto_start
                    # On an automatic business number the team needs to read every message,
                    # including while bots are paused or after a customer's session ends.
                    or self.settings.bot_default_enabled
                    or (session["state"] == "human" and session["history_start"] > 0)
                    or intent is not None
                    or (
                        session["history_start"] > 0
                        and session["expires_at"] > now
                        and session["state"] in {"bot", "human"}
                    )
                )
                stored_text = event.text if retain else "[Outside demo; content not retained]"
                mid = con.execute(
                    "INSERT INTO messages(contact_id,event_key,provider_id,direction,text,message_type,created_at) VALUES (?,?,?,'incoming',?,?,?)",
                    (
                        cid,
                        event.key,
                        event.provider_id or None,
                        stored_text,
                        event.message_type,
                        event.timestamp,
                    ),
                ).lastrowid
                lang = language_of(event.text, contact["language"])
                queued = False
                con.execute(
                    "UPDATE contacts SET last_inbound=MAX(last_inbound,?),language=? WHERE id=?",
                    (min(event.timestamp, now), lang, cid),
                )
                if intent in {"stop", "human"} and event.timestamp >= session["control_at"]:
                    self._pause(
                        con,
                        cid,
                        "stopped" if intent == "stop" else "human",
                        now,
                        "customer_" + intent,
                    )
                elif fresh and event.timestamp >= session["control_at"] and self._enabled(con):
                    if auto_start or (intent == "demo" and session["state"] != "human"):
                        if session["expires_at"] <= now or session["state"] == "idle":
                            self._cancel(con, cid)
                            con.execute(
                                "UPDATE sessions SET state='bot',generation=generation+1,expires_at=?,reply_count=0,history_start=?,control_at=? WHERE contact_id=?",
                                (
                                    now + self.settings.session_minutes * 60,
                                    mid,
                                    event.timestamp,
                                    cid,
                                ),
                            )
                        elif session["state"] == "stopped":
                            # Deliberate re-enrollment, preserving the same period's reply budget.
                            con.execute(
                                "UPDATE sessions SET state='bot',generation=generation+1,control_at=? WHERE contact_id=?",
                                (event.timestamp, cid),
                            )
                    current = con.execute(
                        "SELECT * FROM sessions WHERE contact_id=?", (cid,)
                    ).fetchone()
                    if (
                        current["state"] == "bot"
                        and current["expires_at"] > now
                        and current["reply_count"] < self.settings.reply_limit
                    ):
                        pending = con.execute(
                            "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','processing')"
                        ).fetchone()[0]
                        if pending >= self.settings.max_pending_jobs:
                            logger.error("Queue is full ({} waiting), message refused", pending)
                            raise QueueFull()
                        con.execute(
                            "INSERT INTO jobs(message_id,contact_id,generation,kind,created_at) VALUES (?,?,?,?,?)",
                            (
                                mid,
                                cid,
                                current["generation"],
                                "welcome" if intent == "demo" else "reply",
                                now,
                            ),
                        )
                        queued = True
                con.execute(
                    "INSERT INTO events VALUES (?,?,?,?)",
                    (
                        event.key,
                        event.kind,
                        now,
                        json.dumps({"message_id": mid, "type": event.message_type}),
                    ),
                )
                accepted += 1
                note = (
                    cid,
                    lang,
                    queued or self._why_no_reply(con, cid, intent, fresh, now, event.timestamp),
                )
            if note:
                cid, lang, outcome = note
                logger.bind(chat=cid).info(
                    "Message received: {}, {} characters, language {}. {}",
                    event.message_type,
                    len(event.text),
                    lang,
                    "Reply queued" if outcome is True else "No automatic reply: " + outcome,
                )
        return accepted

    def _why_no_reply(self, con, cid, intent, fresh, now, sent) -> str:
        session = con.execute("SELECT * FROM sessions WHERE contact_id=?", (cid,)).fetchone()
        if intent in {"stop", "human"}:
            return f"customer sent {intent.upper()}"
        if not self._enabled(con):
            return "all bots are paused"
        if not fresh:
            return "it arrived too late"
        if session["state"] == "human":
            return "the team has this chat (press Hand back to AI to resume)"
        if session["state"] == "stopped":
            return "the customer stopped replies"
        if sent < session["control_at"]:
            return "it was sent before the chat was last reset or changed"
        if session["reply_count"] >= self.settings.reply_limit and session["expires_at"] > now:
            return "the reply limit for this session is used up"
        return "no active session"

    def _status(self, con, event, now):
        row = con.execute(
            "SELECT o.*,c.whatsapp_id FROM outbox o JOIN contacts c ON c.id=o.contact_id WHERE o.provider_id=? OR o.id=?",
            (event.provider_id, event.callback_id),
        ).fetchone()
        if not row or row["whatsapp_id"] != event.sender:
            return
        if row["provider_id"] and row["provider_id"] != event.provider_id:
            return
        said = logger.bind(chat=row["contact_id"])
        if event.status == "failed":
            said.error("WhatsApp could not deliver a message: {}", reason(event.error_code))
        else:
            said.debug("Message {}", event.status)
        # A late status cannot downgrade a delivered or read message.
        target = "submitted" if event.status == "sent" else event.status
        ranks = {
            "ready": 0,
            "sending": 0,
            "unknown": 0,
            "retry": 0,
            "failed": 0,
            "cancelled": 0,
            "submitted": 1,
            "delivered": 2,
            "read": 3,
        }
        may_update = ranks.get(target, 0) >= ranks.get(row["state"], 0)
        if target == "failed":
            may_update = row["state"] not in {"delivered", "read"}
        elif row["state"] == "failed" and target == "submitted":
            may_update = False
        if may_update:
            con.execute(
                "UPDATE outbox SET state=?,provider_id=?,updated_at=?,error=? WHERE id=?",
                (
                    target,
                    event.provider_id,
                    now,
                    "delivery_failed" if target == "failed" else None,
                    row["id"],
                ),
            )
            con.execute(
                "UPDATE messages SET provider_id=? WHERE id=?",
                (event.provider_id, row["message_id"]),
            )

    def control(self, contact_id: int, action: str, now: float | None = None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            session = con.execute(
                "SELECT s.*,c.last_inbound FROM sessions s JOIN contacts c ON c.id=s.contact_id WHERE contact_id=?",
                (contact_id,),
            ).fetchone()
            if not session:
                raise ValueError("Conversation not found.")
            if action == "pause":
                self._pause(con, contact_id, "human", now, "admin_pause")
                logger.bind(chat=contact_id).info("Taken over by the team")
                return
            if action not in {"resume", "reset", "extend"}:
                raise ValueError("Unknown conversation action.")
            if not self._enabled(con):
                raise ValueError("Enable demo enrollment before resuming a conversation.")
            if now - session["last_inbound"] >= 24 * 3600:
                raise ValueError("The customer must message again to reopen the reply window.")
            if action == "resume" and (
                session["expires_at"] <= now or session["reply_count"] >= self.settings.reply_limit
            ):
                raise ValueError(
                    "Session expired or reply cap reached. Use Reset demo for a fresh session."
                )
            self._cancel(con, contact_id)
            expires = (
                now + self.settings.session_minutes * 60
                if action in {"reset", "extend"}
                else session["expires_at"]
            )
            history_start = (
                con.execute(
                    "SELECT COALESCE(MAX(id),0)+1 FROM messages WHERE contact_id=?", (contact_id,)
                ).fetchone()[0]
                if action == "reset"
                else session["history_start"]
            )
            state = session["state"] if action == "extend" else "bot"
            count = 0 if action == "reset" else session["reply_count"]
            con.execute(
                "UPDATE sessions SET state=?,generation=generation+1,expires_at=?,reply_count=?,history_start=?,control_at=? WHERE contact_id=?",
                (state, expires, count, history_start, now, contact_id),
            )
            con.execute(
                "INSERT INTO audit(contact_id,action,created_at) VALUES (?,?,?)",
                (contact_id, "admin_" + action, now),
            )
        logger.bind(chat=contact_id).info("Chat {} from the dashboard", action)

    def global_control(self, enabled: bool):
        now = time.time()
        with self.transaction() as con:
            con.execute(
                "UPDATE settings SET value=? WHERE key='automation_enabled'",
                ("true" if enabled else "false",),
            )
            if not enabled:
                for row in con.execute(
                    "SELECT contact_id FROM sessions WHERE state='bot'"
                ).fetchall():
                    self._pause(con, row[0], "human", now, "global_off")
            con.execute(
                "INSERT INTO audit(action,created_at) VALUES (?,?)",
                ("enrollment_enabled" if enabled else "global_off", now),
            )
        logger.warning("All bots {}", "enabled" if enabled else "paused")

    def eligible(self, con, cid, generation, now, kind="bot", reserved=False):
        row = con.execute(
            "SELECT s.*,c.last_inbound FROM sessions s JOIN contacts c ON c.id=s.contact_id WHERE contact_id=?",
            (cid,),
        ).fetchone()
        if not row or row["generation"] != generation or now - row["last_inbound"] >= 24 * 3600:
            return False
        if kind in {"manual", "handoff"}:
            return row["state"] == "human"
        return (
            self._enabled(con)
            and row["state"] == "bot"
            and row["expires_at"] > now
            and row["reply_count"] < self.settings.reply_limit + int(reserved)
        )

    def claim_job(self):
        now = time.time()
        with self.transaction() as con:
            rows = con.execute(
                "SELECT j.*,m.text,m.message_type FROM jobs j JOIN messages m ON m.id=j.message_id WHERE j.state='queued' ORDER BY j.id LIMIT 100"
            ).fetchall()
            for row in rows:
                if now - row["created_at"] > self.settings.max_job_age_seconds or not self.eligible(
                    con, row["contact_id"], row["generation"], now
                ):
                    con.execute(
                        "UPDATE jobs SET state='cancelled',error='ineligible_or_stale' WHERE id=?",
                        (row["id"],),
                    )
                    logger.bind(chat=row["contact_id"]).warning(
                        "Message not answered: too old, or the chat was paused or closed"
                    )
                    continue
                # Do not overtake an unresolved send for the same person.
                if con.execute(
                    "SELECT 1 FROM outbox WHERE contact_id=? AND state IN ('ready','retry','sending','unknown')",
                    (row["contact_id"],),
                ).fetchone():
                    continue
                con.execute("UPDATE jobs SET state='processing' WHERE id=?", (row["id"],))
                return dict(row)
        return None

    def context(self, job):
        session = self.one(
            "SELECT s.*,c.language,c.whatsapp_id FROM sessions s JOIN contacts c ON c.id=s.contact_id WHERE s.contact_id=?",
            (job["contact_id"],),
        )
        # Outgoing messages are recorded later than the incoming message that prompted
        # them. Select by job order so queued bursts still see previous actual replies.
        history = self.rows(
            """SELECT m.id,m.direction,m.text,m.message_type FROM messages m
            LEFT JOIN outbox o ON o.message_id=m.id
            LEFT JOIN jobs reply_job ON reply_job.id=o.job_id
            WHERE m.contact_id=? AND m.id>=? AND COALESCE(o.kind,'')!='photo' AND
            ((m.direction='incoming' AND m.id<=?) OR
             (m.direction IN ('outgoing','manual') AND o.state IN ('submitted','delivered','read') AND (o.job_id IS NULL OR o.job_id<?)) OR
             (m.direction='manual' AND o.id IS NULL AND m.provider_id IS NOT NULL AND m.id<=?))
            ORDER BY COALESCE(reply_job.message_id + 0.5, m.id) DESC LIMIT ?""",
            (
                job["contact_id"],
                session["history_start"],
                job["message_id"],
                job["id"],
                job["message_id"],
                self.settings.max_history_messages,
            ),
        )
        history.reverse()
        lead = self.one("SELECT * FROM leads WHERE contact_id=?", (job["contact_id"],)) or {}
        # Details given to another business domain must not reach this one's assistant.
        since = self.domain_since()
        evidence = json.loads(lead.get("evidence") or "{}")
        for key in (
            "business",
            "industry",
            "problem",
            "service_interest",
            "budget",
            "timeline",
            "next_step",
        ):
            told = evidence.get(key, {}).get("message_id", 0)
            # The plans belong to one chat; who the customer is stays known.
            old = key not in {"business", "industry"} and told < session["history_start"]
            if (since and told <= since) or old:
                lead.pop(key, None)
        return session, history, lead

    def domain_since(self) -> int:
        """The last message id from before the active knowledge pack was switched on."""
        row = self.one("SELECT value FROM settings WHERE key='knowledge_pack_since'")
        return int(row["value"]) if row else 0

    def requirement(self, contact_id: int, pack: str) -> dict[str, dict]:
        row = self.one(
            "SELECT requirement FROM enquiries WHERE contact_id=? AND pack=?", (contact_id, pack)
        )
        return json.loads(row["requirement"]) if row else {}

    def offered(self, contact_id: int, pack: str) -> list[str]:
        row = self.one(
            "SELECT offered FROM enquiries WHERE contact_id=? AND pack=?", (contact_id, pack)
        )
        return json.loads(row["offered"]) if row else []

    def set_language(self, contact_id: int, language: str):
        with self.transaction() as con:
            con.execute("UPDATE contacts SET language=? WHERE id=?", (language, contact_id))

    def switch_pack(self, pack: str):
        """Remember the active domain and start every AI chat afresh in it."""
        with self.transaction() as con:
            last = con.execute("SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0]
            for key, value in (("knowledge_pack", pack), ("knowledge_pack_since", str(last))):
                con.execute(
                    "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            for row in con.execute("SELECT contact_id FROM sessions WHERE state='bot'").fetchall():
                self._cancel(con, row[0])
            con.execute(
                "UPDATE sessions SET expires_at=0,generation=generation+1 WHERE state='bot'"
            )
            con.execute(
                "UPDATE sessions SET history_start=? WHERE state='human' AND history_start>0",
                (last + 1,),
            )
            con.execute(
                "INSERT INTO audit(action,created_at) VALUES (?,?)", ("domain_" + pack, time.time())
            )

    def finish_job(
        self,
        job,
        reply: str,
        facts: list[LeadFact],
        history: list[dict],
        meeting: bool = False,
        slot: dict | None = None,
        booking_state: str | None = None,
        audit: str | None = None,
        pack: str | None = None,
        requirements=(),
        forget=(),
        offered=(),
        handoff: str | None = None,
        photos=(),
    ):
        """Record the reply and any verified facts, atomically with the booking change.

        slot holds booking_slots columns read from this job's own message (a preferred
        time, a booked date/time, or a half-finished booking chat). booking_state sets the
        dashboard booking status ("confirmed", or "" for requested) with an audit entry.
        handoff is why the team takes over: the bot pauses and this reply is its last one.
        """
        now = time.time()
        with self.transaction() as con:
            row = con.execute("SELECT state FROM jobs WHERE id=?", (job["id"],)).fetchone()
            if (
                not row
                or row[0] != "processing"
                or not self.eligible(con, job["contact_id"], job["generation"], now)
            ):
                con.execute(
                    "UPDATE jobs SET state='cancelled' WHERE id=? AND state='processing'",
                    (job["id"],),
                )
                return False
            sources = {
                m["id"]: m["text"]
                for m in history
                if m["direction"] == "incoming" and m["message_type"] == "text"
            }
            checked = [
                f
                for f in facts
                if f.evidence in sources.get(f.message_id, "") and f.value in f.evidence
            ]
            cid = job["contact_id"]
            if pack:
                enquiries.record(
                    con,
                    cid,
                    pack,
                    now,
                    [r for r in requirements if heard(r.evidence, sources.get(r.message_id, ""))],
                    offered,
                    (handoff, job["text"]) if handoff else None,
                    forget,
                )
            if checked or meeting or slot or booking_state is not None:
                con.execute(
                    "INSERT OR IGNORE INTO leads(contact_id,updated_at) VALUES (?,?)", (cid, now)
                )
                evidence = json.loads(
                    con.execute("SELECT evidence FROM leads WHERE contact_id=?", (cid,)).fetchone()[
                        0
                    ]
                )
                allowed = {
                    "name",
                    "business",
                    "industry",
                    "problem",
                    "service_interest",
                    "budget",
                    "timeline",
                    "email",
                }
                for fact in checked:
                    if fact.field in allowed:
                        con.execute(
                            f"UPDATE leads SET {fact.field}=?,updated_at=? WHERE contact_id=?",
                            (fact.value, now, cid),
                        )
                        evidence[fact.field] = {
                            "message_id": fact.message_id,
                            "excerpt": fact.evidence,
                        }
                if meeting:
                    con.execute(
                        "UPDATE leads SET next_step=?,updated_at=? WHERE contact_id=?",
                        (copy("meeting_next_step", "en"), now, cid),
                    )
                    evidence["next_step"] = {
                        "message_id": job["message_id"],
                        "excerpt": job["text"],
                    }
                if slot:
                    allowed_slot = {
                        "preferred",
                        "visit_date",
                        "visit_time",
                        "pending_date",
                        "pending_time",
                        "stage",
                    }
                    values = {k: v for k, v in slot.items() if k in allowed_slot}
                    if "preferred" in values:
                        values |= {"message_id": job["message_id"], "excerpt": job["text"]}
                        evidence["preferred_time"] = {
                            "message_id": job["message_id"],
                            "excerpt": job["text"],
                        }
                    con.execute(
                        "INSERT OR IGNORE INTO booking_slots(contact_id,preferred,updated_at) VALUES (?,'',?)",
                        (cid, now),
                    )
                    con.execute(
                        "UPDATE booking_slots SET "
                        + ",".join(f"{k}=?" for k in values)
                        + ",updated_at=? WHERE contact_id=?",
                        (*values.values(), now, cid),
                    )
                    con.execute("UPDATE leads SET updated_at=? WHERE contact_id=?", (now, cid))
                if booking_state is not None:
                    con.execute(
                        """INSERT INTO crm(contact_id,booking_state,updated_at) VALUES (?,?,?)
                        ON CONFLICT(contact_id) DO UPDATE SET
                        booking_state=excluded.booking_state,updated_at=excluded.updated_at""",
                        (cid, booking_state, now),
                    )
                    if booking_state == "confirmed":
                        con.execute(
                            "UPDATE crm SET status='booked' WHERE contact_id=? AND status IN ('new','contacted')",
                            (cid,),
                        )
                    if booking_state == "cancelled":
                        con.execute(
                            "UPDATE crm SET status='contacted' WHERE contact_id=? AND status='booked'",
                            (cid,),
                        )
                    con.execute(
                        "INSERT INTO audit(contact_id,action,created_at) VALUES (?,?,?)",
                        (cid, audit or f"booking_{booking_state or 'requested'}", now),
                    )
                con.execute(
                    "UPDATE leads SET evidence=? WHERE contact_id=?",
                    (json.dumps(evidence, ensure_ascii=False), cid),
                )
            session = con.execute(
                "SELECT s.reply_count,c.language FROM sessions s JOIN contacts c ON c.id=s.contact_id WHERE contact_id=?",
                (cid,),
            ).fetchone()
            if (
                self.settings.bot_default_enabled
                and session["reply_count"] == 0
                and job["kind"] != "welcome"
            ):
                intro = copy("auto_intro", session["language"]) + "\n\n"
                reply = intro + reply[: max(0, self.settings.max_reply_characters - len(intro))]
            generation = job["generation"]
            if handoff:
                self._pause(con, cid, "human", now, "handed_to_team")
                generation += 1
            mid = con.execute(
                "INSERT INTO messages(contact_id,direction,text,created_at) VALUES (?,'outgoing',?,?)",
                (cid, reply, now),
            ).lastrowid
            con.execute(
                "INSERT INTO outbox(id,job_id,contact_id,generation,message_id,kind,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex,
                    job["id"],
                    cid,
                    generation,
                    mid,
                    "handoff" if handoff else "bot",
                    now,
                    now,
                ),
            )
            for photo, caption in photos:
                mid = con.execute(
                    "INSERT INTO messages(contact_id,direction,text,message_type,media,created_at) VALUES (?,'outgoing',?,'image',?,?)",
                    (cid, caption, photo, now),
                ).lastrowid
                con.execute(
                    "INSERT INTO outbox(id,contact_id,generation,message_id,kind,created_at,updated_at) VALUES (?,?,?,?,'photo',?,?)",
                    (uuid.uuid4().hex, cid, generation, mid, now, now),
                )
            con.execute("UPDATE jobs SET state='done' WHERE id=?", (job["id"],))
            return True

    def queue_manual(self, cid: int, text: str):
        now = time.time()
        with self.transaction() as con:
            session = con.execute("SELECT * FROM sessions WHERE contact_id=?", (cid,)).fetchone()
            if not session:
                raise ValueError("Conversation not found.")
            if not self.eligible(con, cid, session["generation"], now, "manual"):
                raise ValueError(
                    "Pause this conversation first; a customer message within 24 hours is required."
                )
            if con.execute(
                "SELECT 1 FROM outbox WHERE contact_id=? AND state='unknown'", (cid,)
            ).fetchone():
                raise ValueError("Resolve the uncertain send before sending another message.")
            mid = con.execute(
                "INSERT INTO messages(contact_id,direction,text,created_at) VALUES (?,'manual',?,?)",
                (cid, text, now),
            ).lastrowid
            oid = uuid.uuid4().hex
            con.execute(
                "INSERT INTO outbox(id,contact_id,generation,message_id,kind,created_at,updated_at) VALUES (?,?,?,?,'manual',?,?)",
                (oid, cid, session["generation"], mid, now, now),
            )
            return oid

    def claim_send(self):
        now = time.time()
        with self.transaction() as con:
            rows = con.execute(
                """SELECT o.*,m.text,m.media,c.whatsapp_id FROM outbox o
                JOIN messages m ON m.id=o.message_id JOIN contacts c ON c.id=o.contact_id
                WHERE o.state IN ('ready','retry') AND o.next_attempt<=?
                ORDER BY o.created_at,o.rowid LIMIT 100""",
                (now,),
            ).fetchall()
            for row in rows:
                if now - row["created_at"] > self.settings.max_job_age_seconds or not self.eligible(
                    con,
                    row["contact_id"],
                    row["generation"],
                    now,
                    row["kind"],
                    reserved=row["attempts"] > 0,
                ):
                    con.execute(
                        "UPDATE outbox SET state='cancelled',error='ineligible_or_stale' WHERE id=?",
                        (row["id"],),
                    )
                    logger.bind(chat=row["contact_id"]).warning(
                        "Queued {} not sent: too old, or the chat was paused or closed", row["kind"]
                    )
                    continue
                # A manual reply also must not overtake a delayed earlier send.
                if con.execute(
                    "SELECT 1 FROM outbox WHERE contact_id=? AND id!=? AND state IN ('ready','retry','sending','unknown') AND rowid<(SELECT rowid FROM outbox WHERE id=?)",
                    (row["contact_id"], row["id"], row["id"]),
                ).fetchone():
                    continue
                con.execute(
                    "UPDATE outbox SET state='sending',attempts=attempts+1,updated_at=? WHERE id=?",
                    (now, row["id"]),
                )
                if row["kind"] == "bot" and row["attempts"] == 0:
                    con.execute(
                        "UPDATE sessions SET reply_count=reply_count+1 WHERE contact_id=?",
                        (row["contact_id"],),
                    )
                result = dict(row)
                result["attempts"] += 1
                return result
        return None

    def send_result(self, oid, state, provider_id=None, error=None, delay=0):
        now = time.time()
        with self.transaction() as con:
            row = con.execute("SELECT * FROM outbox WHERE id=?", (oid,)).fetchone()
            if not row or row["state"] in {"delivered", "read"}:
                return
            if row["state"] == "failed" and row["error"] == "delivery_failed":
                return  # A provider failure receipt may precede the send HTTP response.
            if row["state"] == "submitted" and state in {"unknown", "retry", "failed"}:
                return  # An authenticated receipt already resolved the send.
            con.execute(
                "UPDATE outbox SET state=?,provider_id=COALESCE(?,provider_id),error=?,next_attempt=?,updated_at=? WHERE id=?",
                (state, provider_id, error, now + delay, now, oid),
            )
            if provider_id:
                con.execute(
                    "UPDATE messages SET provider_id=? WHERE id=?", (provider_id, row["message_id"])
                )
            if state == "unknown":
                self._pause(con, row["contact_id"], "human", now, "uncertain_send_review_required")

    def recover(self):
        now = time.time()
        with self.transaction() as con:
            con.execute(
                "UPDATE outbox SET state='failed',error='interrupted',updated_at=? WHERE state='sending' AND kind='photo'",
                (now,),
            )
            uncertain = con.execute(
                "SELECT contact_id FROM outbox WHERE state='sending'"
            ).fetchall()
            con.execute(
                "UPDATE outbox SET state='unknown',error='process_interrupted_during_send',updated_at=? WHERE state='sending'",
                (now,),
            )
            for row in uncertain:
                self._pause(con, row[0], "human", now, "interrupted_send_review_required")
            con.execute("UPDATE jobs SET state='queued' WHERE state='processing'")
            con.execute(
                "UPDATE jobs SET state='cancelled',error='stale_after_restart' WHERE state='queued' AND created_at<?",
                (now - self.settings.max_job_age_seconds,),
            )
            waiting = con.execute("SELECT COUNT(*) FROM jobs WHERE state='queued'").fetchone()[0]
        if uncertain:
            logger.warning(
                "{} message(s) were interrupted by the last shutdown: check them in the Inbox",
                len(uncertain),
            )
        if waiting:
            logger.info("{} message(s) were waiting and will be answered now", waiting)

    def resolve_unknown(self, oid: str, outcome: str):
        if outcome not in {"sent", "not_sent"}:
            raise ValueError("Choose sent or not_sent after checking the provider/chat.")
        with self.transaction() as con:
            row = con.execute(
                "SELECT * FROM outbox WHERE id=? AND state='unknown'", (oid,)
            ).fetchone()
            if not row:
                raise ValueError("Uncertain send not found.")
            con.execute(
                "UPDATE outbox SET state=?,error='operator_reconciled',updated_at=? WHERE id=?",
                ("submitted" if outcome == "sent" else "failed", time.time(), oid),
            )
            con.execute(
                "INSERT INTO audit(contact_id,action,created_at) VALUES (?,?,?)",
                (row["contact_id"], f"reconcile_{oid}_{outcome}", time.time()),
            )

    def record_usage(self, job_id, provider, input_tokens, output_tokens, latency_ms, result):
        with self.transaction() as con:
            con.execute(
                "INSERT INTO usage(job_id,provider,input_tokens,output_tokens,latency_ms,result,created_at) VALUES (?,?,?,?,?,?,?)",
                (job_id, provider, input_tokens, output_tokens, latency_ms, result, time.time()),
            )

    def fail_job(self, job_id, error):
        with self.transaction() as con:
            con.execute(
                "UPDATE jobs SET state='failed',error=? WHERE id=? AND state='processing'",
                (error, job_id),
            )

    def conversations(self):
        return self.rows("""SELECT c.id,c.whatsapp_id,c.language,c.last_inbound,s.*,
            l.name,l.business,l.next_step,
            (SELECT text FROM messages WHERE contact_id=c.id ORDER BY id DESC LIMIT 1) AS preview
            FROM contacts c JOIN sessions s ON s.contact_id=c.id
            LEFT JOIN leads l ON l.contact_id=c.id ORDER BY c.last_inbound DESC LIMIT 200""")

    def detail(self, cid):
        contact = self.one(
            "SELECT c.*,s.state,s.generation,s.expires_at,s.reply_count FROM contacts c JOIN sessions s ON s.contact_id=c.id WHERE c.id=?",
            (cid,),
        )
        if not contact:
            return None
        return {
            "contact": contact,
            "messages": list(
                reversed(
                    self.rows(
                        "SELECT m.*,o.state AS delivery,o.id AS outbox_id,o.error FROM messages m LEFT JOIN outbox o ON o.message_id=m.id WHERE m.contact_id=? ORDER BY m.id DESC LIMIT 200",
                        (cid,),
                    )
                )
            ),
            "lead": self.one("SELECT * FROM leads WHERE contact_id=?", (cid,)),
            "audit": self.rows(
                "SELECT action,created_at FROM audit WHERE contact_id=? ORDER BY id DESC LIMIT 20",
                (cid,),
            ),
        }

    def stats(self):
        return {
            "automation_enabled": self.one(
                "SELECT value FROM settings WHERE key='automation_enabled'"
            )["value"]
            == "true",
            "contacts": self.one("SELECT COUNT(*) n FROM contacts")["n"],
            "active": self.one(
                "SELECT COUNT(*) n FROM sessions WHERE state='bot' AND expires_at>? AND reply_count<?",
                (time.time(), self.settings.reply_limit),
            )["n"],
            "leads": self.one("SELECT COUNT(*) n FROM leads")["n"],
            "queue": self.one("SELECT COUNT(*) n FROM jobs WHERE state IN ('queued','processing')")[
                "n"
            ],
            "uncertain": self.one("SELECT COUNT(*) n FROM outbox WHERE state='unknown'")["n"],
            "usage": self.one(
                "SELECT COUNT(*) calls,COALESCE(SUM(input_tokens),0) input_tokens,COALESCE(SUM(output_tokens),0) output_tokens,COALESCE(ROUND(AVG(latency_ms)),0) latency_ms FROM usage"
            ),
        }

    def backup(self, destination: Path):
        if destination.resolve() == self.path:
            raise ValueError("Backup destination must differ from the live database.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise ValueError("Backup already exists; choose a new destination.")
        source = self.connect()
        target = sqlite3.connect(destination)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
