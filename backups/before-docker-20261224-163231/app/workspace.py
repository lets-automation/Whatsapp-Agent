"""Lets Automation workspace: CRM, bookings, analytics, quick replies, catalogue,
knowledge-pack switching and a read-only Agent API.

Everything here reads or updates the local database only. Nothing in this module sends
a WhatsApp message or contacts an outside service.
"""

import hmac
import json
import re
import statistics
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app import booking as visits
from app import enquiries
from app.config import ROOT, Settings
from app.knowledge import Knowledge
from app.logs import logger, where
from app.policy import asks_contact, asks_meeting, asks_price, control_intent
from app.store import Store

BRAND = "Lets Automation"
STATUSES = ("new", "contacted", "booked", "won", "lost")
BOOKING_STATES = ("", "requested", "confirmed", "completed", "cancelled")
PACK_NAME = re.compile(r"^knowledge(?:-[a-z0-9][a-z0-9-]{0,40})?$")
TAG = re.compile(r"^[\w][\w &+-]{0,23}$")
MASK = "[Business]"
DEFAULT_QUICK_REPLIES = [
    ("Greeting", "Hi! Thanks for reaching out. How can we help you today?"),
    (
        "Taking over",
        "Hi, this is the team. I've read your messages and I'm happy to help from here.",
    ),
    (
        "Visit confirmed",
        "Your visit is confirmed. We look forward to seeing you! Reply here if your plans change.",
    ),
    (
        "Share details",
        "Could you share your preferred day and time, and any budget or details we should know?",
    ),
    ("Follow-up", "Just checking in: did you get a chance to look at the options we shared?"),
    ("Thank you", "Thank you for your time. Feel free to message us here anytime."),
]


# ---------------------------------------------------------------- knowledge packs
def discover_packs() -> list[Path]:
    return sorted(
        d
        for d in ROOT.iterdir()
        if d.is_dir() and PACK_NAME.match(d.name) and (d / "manifest.json").is_file()
    )


def setting(store: Store, key: str, default: str = "") -> str:
    row = store.one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(store: Store, key: str, value: str):
    with store.transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def active_pack_dir(store: Store, cfg: Settings) -> Path:
    """The pack chosen in Settings (remembered per database), else KNOWLEDGE_DIR."""
    chosen = setting(store, "knowledge_pack")
    if chosen and PACK_NAME.match(chosen) and (ROOT / chosen / "manifest.json").is_file():
        return ROOT / chosen
    return cfg.knowledge_dir


def apply_prompt(worker, knowledge: Knowledge, cfg: Settings):
    """Give AI adapters the prompt named by the pack (falls back to SYSTEM_PROMPT_PATH)."""
    name = knowledge.manifest.get("system_prompt")
    path = (ROOT / name).resolve() if isinstance(name, str) else cfg.system_prompt_path
    if not path.is_relative_to((ROOT / "prompts").resolve()) or not path.is_file():
        path = cfg.system_prompt_path
    if hasattr(worker.model, "system"):
        worker.model.system = path.read_text(encoding="utf-8")


def pack_label(directory: Path, manifest: dict) -> str:
    return str(manifest.get("pack_label") or directory.name.replace("-", " ").title())


def business_names() -> list[str]:
    """Business names from every pack except Lets Automation, longest first."""
    names = set()
    for d in discover_packs():
        try:
            name = json.loads((d / "manifest.json").read_text(encoding="utf-8")).get("company_name")
        except (OSError, ValueError):
            continue
        if isinstance(name, str) and name.strip() and name.strip() != BRAND:
            names.add(name.strip())
    return sorted(names, key=len, reverse=True)


class Masker:
    """Hides client/business names in dashboard text when the Settings toggle is on."""

    def __init__(self, store: Store, enabled: bool | None = None):
        on = setting(store, "mask_business_names", "true") == "true" if enabled is None else enabled
        names = business_names() if on else []
        self.pattern = (
            re.compile("|".join(re.escape(n) for n in names), re.IGNORECASE) if names else None
        )

    def text(self, value):
        if self.pattern is None or not isinstance(value, str):
            return value
        return self.pattern.sub(MASK, value)

    def row(self, row: dict | None, *keys: str):
        if row:
            for key in keys:
                row[key] = self.text(row.get(key))
        return row


# ---------------------------------------------------------------- CRM queries
CONTACTS_SQL = """SELECT c.id,c.whatsapp_id,c.language,c.last_inbound,c.created_at,
 s.state,s.expires_at,s.reply_count,
 l.name,l.business,l.industry,l.problem,l.service_interest,l.budget,l.timeline,l.email,l.next_step,
 COALESCE(k.status,'new') AS status,COALESCE(k.tags,'[]') AS tags,COALESCE(k.notes,'') AS notes,
 COALESCE(k.booking_state,'') AS booking_state,
 (SELECT NULLIF(preferred,'') FROM booking_slots WHERE contact_id=c.id) AS preferred_time,
 (SELECT visit_date FROM booking_slots WHERE contact_id=c.id) AS visit_date,
 (SELECT visit_time FROM booking_slots WHERE contact_id=c.id) AS visit_time,
 (SELECT COUNT(*) FROM messages WHERE contact_id=c.id) AS message_count,
 (SELECT text FROM messages WHERE contact_id=c.id ORDER BY id DESC LIMIT 1) AS preview,
 (SELECT direction FROM messages WHERE contact_id=c.id ORDER BY id DESC LIMIT 1) AS last_direction,
 COALESCE((SELECT MAX(created_at) FROM messages WHERE contact_id=c.id),c.created_at) AS last_activity
FROM contacts c JOIN sessions s ON s.contact_id=c.id
LEFT JOIN leads l ON l.contact_id=c.id LEFT JOIN crm k ON k.contact_id=c.id"""


def contacts(store: Store, since: float | None = None) -> list[dict]:
    rows = store.rows(
        f"SELECT * FROM ({CONTACTS_SQL}) WHERE last_activity>=? ORDER BY last_activity DESC LIMIT 1000",
        (since or 0,),
    )
    for row in rows:
        row["tags"] = json.loads(row["tags"] or "[]")
        if row["next_step"] and not row["booking_state"]:
            row["booking_state"] = "requested"
    return rows


def contact(store: Store, cid: int) -> dict | None:
    rows = store.rows(f"SELECT * FROM ({CONTACTS_SQL}) WHERE id=?", (cid,))
    if not rows:
        return None
    row = rows[0]
    row["tags"] = json.loads(row["tags"] or "[]")
    if row["next_step"] and not row["booking_state"]:
        row["booking_state"] = "requested"
    return row


class CrmInput(BaseModel):
    status: Literal["new", "contacted", "booked", "won", "lost"] | None = None
    tags: list[str] | None = Field(default=None, max_length=8)
    notes: str | None = Field(default=None, max_length=2000)
    booking_state: Literal["requested", "confirmed", "completed", "cancelled"] | None = None


def update_crm(store: Store, cid: int, body: CrmInput):
    tags = None
    if body.tags is not None:
        tags = []
        for tag in body.tags:
            tag = " ".join(tag.strip().lower().split())
            if not TAG.match(tag):
                raise ValueError("Tags use letters, numbers, spaces or - & + (max 24 characters).")
            if tag not in tags:
                tags.append(tag)
    now = time.time()
    with store.transaction() as con:
        if not con.execute("SELECT 1 FROM contacts WHERE id=?", (cid,)).fetchone():
            raise LookupError("Contact not found.")
        con.execute("INSERT OR IGNORE INTO crm(contact_id,updated_at) VALUES (?,?)", (cid, now))
        current = con.execute("SELECT status FROM crm WHERE contact_id=?", (cid,)).fetchone()[0]
        status = body.status
        if body.booking_state == "confirmed" and status is None and current in {"new", "contacted"}:
            status = "booked"  # confirming a visit moves the lead along the pipeline
        changes = {
            "status": status,
            "tags": json.dumps(tags, ensure_ascii=False) if tags is not None else None,
            "notes": body.notes.strip() if body.notes is not None else None,
            "booking_state": body.booking_state,
        }
        for column, value in changes.items():
            if value is not None:
                con.execute(
                    f"UPDATE crm SET {column}=?,updated_at=? WHERE contact_id=?", (value, now, cid)
                )
        for label, value in (("status", status), ("booking", body.booking_state)):
            if value and not (label == "status" and value == current):
                con.execute(
                    "INSERT INTO audit(contact_id,action,created_at) VALUES (?,?,?)",
                    (cid, f"{label}_{value}", now),
                )


def mark_contacted(store: Store, cid: int):
    """A team reply moves a new lead to 'contacted'."""
    now = time.time()
    with store.transaction() as con:
        con.execute("INSERT OR IGNORE INTO crm(contact_id,updated_at) VALUES (?,?)", (cid, now))
        con.execute(
            "UPDATE crm SET status='contacted',updated_at=? WHERE contact_id=? AND status='new'",
            (now, cid),
        )


def bookings(store: Store) -> list[dict]:
    rows = store.rows(
        """SELECT c.id AS contact_id,c.whatsapp_id,c.language,l.name,l.service_interest,l.budget,
        l.timeline,l.next_step,l.evidence,l.updated_at,COALESCE(k.status,'new') AS status,
        COALESCE(k.booking_state,'') AS booking_state,COALESCE(k.notes,'') AS notes,
        NULLIF(b.preferred,'') AS preferred_time,b.excerpt AS preferred_excerpt,
        b.visit_date,b.visit_time
        FROM leads l JOIN contacts c ON c.id=l.contact_id LEFT JOIN crm k ON k.contact_id=c.id
        LEFT JOIN booking_slots b ON b.contact_id=c.id
        WHERE l.next_step IS NOT NULL ORDER BY l.updated_at DESC LIMIT 500"""
    )
    for row in rows:
        evidence = json.loads(row.pop("evidence") or "{}").get("next_step", {})
        row["request"] = evidence.get("excerpt", "")
        message = store.one(
            "SELECT created_at FROM messages WHERE id=?", (evidence.get("message_id", -1),)
        )
        row["requested_at"] = message["created_at"] if message else row["updated_at"]
        row["booking_state"] = row["booking_state"] or "requested"
    return rows


# ---------------------------------------------------------------- analytics
PRODUCT_WORDS = re.compile(
    r"\b(products?|services?|designs?|collections?|catalog(?:ue)?|rings?|earrings?|pendants?|"
    r"bracelets?|necklaces?|available|availability|stock|options?|show me|models?|menu)\b"
    r"|सेवा|डिज़ाइन|कलेक्शन|સેવા|ડિઝાઇન|કલેક્શન",
    re.I,
)
PRICE_WORDS = re.compile(
    r"\b(?:prices?|pricing|costs?|quotes?|quotations?|rates?|charges?)\b", re.I
)
GREETING = re.compile(
    r"^\s*(?:hi+|hello|hey|hii+|namaste|namaskar|good (?:morning|afternoon|evening))\b|नमस्ते|નમસ્તે",
    re.I,
)


def topic(text: str) -> str:
    intent = control_intent(text)
    if intent == "human":
        return "Asked for a person"
    if intent == "stop":
        return "Stop / opt-out"
    if intent == "demo":
        return "Started demo"
    if asks_meeting(text):
        return "Visits & appointments"
    if asks_price(text) or PRICE_WORDS.search(text):
        return "Prices & quotes"
    if asks_contact(text):
        return "Contact details"
    if PRODUCT_WORDS.search(text):
        return "Products & services"
    if GREETING.search(text):
        return "Greetings"
    return "Other questions"


def analytics(store: Store, days: int = 14) -> dict:
    now = time.time()
    start = now - days * 86400
    day0 = time.localtime(start)
    labels = []
    for i in range(days):
        t = time.mktime((day0.tm_year, day0.tm_mon, day0.tm_mday + 1 + i, 0, 0, 0, 0, 0, -1))
        labels.append(time.strftime("%Y-%m-%d", time.localtime(t)))
    per_day = {d: {"date": d, "incoming": 0, "bot": 0, "team": 0} for d in labels}
    messages = store.rows(
        "SELECT id,contact_id,direction,text,message_type,created_at FROM messages WHERE created_at>=? ORDER BY id",
        (start,),
    )
    for m in messages:
        day = time.strftime("%Y-%m-%d", time.localtime(m["created_at"]))
        if day in per_day:
            key = {"incoming": "incoming", "outgoing": "bot", "manual": "team"}[m["direction"]]
            per_day[day][key] += 1
    # Reply time: each customer message -> the next reply (bot or team) in that chat.
    waits, pending = [], {}
    for m in messages:
        if m["direction"] == "incoming":
            pending.setdefault(m["contact_id"], m["created_at"])
        elif m["contact_id"] in pending:
            waits.append(max(0.0, m["created_at"] - pending.pop(m["contact_id"])))
    incoming = [m for m in messages if m["direction"] == "incoming" and m["message_type"] == "text"]
    topics = Counter(topic(m["text"]) for m in incoming)
    common = Counter(
        " ".join(m["text"].casefold().split())[:80]
        for m in incoming
        if len(m["text"].strip()) > 2 and not control_intent(m["text"])
    )
    pipeline = {s: 0 for s in STATUSES}
    for row in store.rows(
        "SELECT COALESCE(k.status,'new') AS status,COUNT(*) AS n FROM contacts c LEFT JOIN crm k ON k.contact_id=c.id GROUP BY 1"
    ):
        pipeline[row["status"]] = row["n"]
    booking_rows = bookings(store)
    takeovers = store.one(
        "SELECT COUNT(*) AS n FROM audit WHERE created_at>=? AND action IN ('customer_human','admin_pause','model_detected_human_request','manual_app_reply')",
        (start,),
    )["n"]
    usage = store.one(
        "SELECT COUNT(*) calls,COALESCE(SUM(input_tokens+output_tokens),0) tokens,COALESCE(ROUND(AVG(latency_ms)),0) latency_ms FROM usage WHERE created_at>=?",
        (start,),
    )
    return {
        "days": days,
        "per_day": list(per_day.values()),
        "totals": {
            "conversations": store.one("SELECT COUNT(*) AS n FROM contacts")["n"],
            "new_contacts": store.one(
                "SELECT COUNT(*) AS n FROM contacts WHERE created_at>=?", (start,)
            )["n"],
            "incoming": sum(d["incoming"] for d in per_day.values()),
            "bot": sum(d["bot"] for d in per_day.values()),
            "team": sum(d["team"] for d in per_day.values()),
            "leads": store.one("SELECT COUNT(*) AS n FROM leads")["n"],
            "bookings": len(booking_rows),
            "bookings_open": sum(1 for b in booking_rows if b["booking_state"] == "requested"),
            "takeovers": takeovers,
        },
        "reply_time": {
            "count": len(waits),
            "average_seconds": round(statistics.fmean(waits), 1) if waits else None,
            "median_seconds": round(statistics.median(waits), 1) if waits else None,
            "within_minute": round(100 * sum(w <= 60 for w in waits) / len(waits))
            if waits
            else None,
        },
        "topics": [{"topic": t, "count": n} for t, n in topics.most_common()],
        "top_messages": [{"text": t, "count": n} for t, n in common.most_common(6)],
        "pipeline": pipeline,
        "ai": usage,
    }


# ---------------------------------------------------------------- catalogue
def catalogue(knowledge: Knowledge) -> dict:
    text = (knowledge.directory / "services.md").read_text(encoding="utf-8")
    items = []
    if re.search(r"^## ", text, re.M):
        for block in re.split(r"^## ", text, flags=re.M)[1:]:
            title, _, body = block.partition("\n")
            items.append({"name": title.strip(), "description": " ".join(body.split())})
    else:
        for line in text.splitlines():
            if line.startswith("- "):
                name, _, desc = line[2:].partition(":")
                items.append({"name": name.strip(), "description": desc.strip()})
            elif items and line.startswith("  "):
                items[-1]["description"] += " " + line.strip()
    prices = []
    for p in knowledge.prices:
        if p.approved(date.today()):
            prices.append(
                {
                    "id": p.id,
                    "name": p.service,
                    "range": Knowledge._range(p),
                    "includes": p.inclusions,
                    "valid_until": p.valid_until.isoformat(),
                }
            )
    stock = [
        {
            "id": i.id,
            "name": i.name,
            "category": i.category,
            "details": " · ".join(
                i.attributes[k] for k in knowledge.domain.card_fields if i.attributes.get(k)
            ),
            "price": knowledge.item_price(i),
            "availability": i.availability,
        }
        for i in knowledge.items
    ]
    return {"items": items, "prices": prices, "stock": stock}


# ---------------------------------------------------------------- quick replies
def quick_replies(store: Store) -> list[dict]:
    if setting(store, "quick_replies_seeded") != "true":
        now = time.time()
        with store.transaction() as con:
            if not con.execute("SELECT 1 FROM quick_replies").fetchone():
                con.executemany(
                    "INSERT INTO quick_replies(title,text,created_at) VALUES (?,?,?)",
                    [(t, x, now) for t, x in DEFAULT_QUICK_REPLIES],
                )
            con.execute(
                "INSERT INTO settings(key,value) VALUES ('quick_replies_seeded','true') ON CONFLICT(key) DO UPDATE SET value='true'"
            )
    return store.rows("SELECT id,title,text FROM quick_replies ORDER BY id")


class QuickReplyInput(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=1000)


class PackInput(BaseModel):
    id: str = Field(max_length=60)


class SettingsInput(BaseModel):
    mask_business_names: bool | None = None
    visit_open: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    visit_close: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    visit_auto_confirm: bool | None = None
    visit_capacity: int | None = Field(default=None, ge=0, le=50)


class EnquiryInput(BaseModel):
    lost_reason: str | None = Field(default=None, max_length=200)
    follow_up_on: date | Literal[""] | None = None


class RescheduleInput(BaseModel):
    date: date
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


def reschedule(store: Store, cid: int, body: RescheduleInput):
    """Team moves a visit to a new date/time; it stays (or becomes) Confirmed."""
    h, m = map(int, body.time.split(":"))
    label = visits.slot_label(body.date, h * 60 + m)
    now = time.time()
    with store.transaction() as con:
        if not con.execute(
            "SELECT 1 FROM leads WHERE contact_id=? AND next_step IS NOT NULL", (cid,)
        ).fetchone():
            raise LookupError("No visit request for this contact.")
        con.execute(
            "INSERT OR IGNORE INTO booking_slots(contact_id,preferred,updated_at) VALUES (?,'',?)",
            (cid, now),
        )
        con.execute(
            """UPDATE booking_slots SET preferred=?,visit_date=?,visit_time=?,stage='',
            pending_date=NULL,pending_time=NULL,excerpt='Set by the team',message_id=NULL,
            updated_at=? WHERE contact_id=?""",
            (label, body.date.isoformat(), body.time, now, cid),
        )
        con.execute(
            """INSERT INTO crm(contact_id,booking_state,updated_at) VALUES (?,'confirmed',?)
            ON CONFLICT(contact_id) DO UPDATE SET booking_state='confirmed',updated_at=excluded.updated_at""",
            (cid, now),
        )
        con.execute(
            "UPDATE crm SET status='booked' WHERE contact_id=? AND status IN ('new','contacted')",
            (cid,),
        )
        con.execute(
            "INSERT INTO audit(contact_id,action,created_at) VALUES (?,?,?)",
            (cid, "booking_rescheduled", now),
        )
    return label


# ---------------------------------------------------------------- routes
def register(app: FastAPI, store: Store, cfg: Settings, admin_only: list):
    failed: dict[str, list[float]] = {}

    def masker():
        return Masker(store)

    def contact_out(row, m: Masker):
        return m.row(row, "preview", "name", "business", "notes", "service_interest")

    @app.get("/api/analytics", dependencies=admin_only)
    async def analytics_view(days: int = 14):
        data = analytics(store, max(1, min(days, 90)))
        m = masker()
        for item in data["top_messages"]:
            item["text"] = m.text(item["text"])
        return data

    @app.get("/api/crm/contacts", dependencies=admin_only)
    async def crm_contacts():
        m = masker()
        return [contact_out(r, m) for r in contacts(store)]

    @app.get("/api/crm/contacts/{cid}", dependencies=admin_only)
    async def crm_contact(cid: int):
        row = contact(store, cid)
        if not row:
            raise HTTPException(404, "Contact not found.")
        m = masker()
        row["enquiry"] = m.row(enquiries.one(store, cid, app.state.knowledge), "summary")
        return contact_out(row, m)

    @app.get("/api/report", dependencies=admin_only)
    async def report_view(days: int = 7, quiet_hours: int = 24):
        days, quiet_hours = max(1, min(days, 90)), max(0, min(quiet_hours, 720))
        speed = analytics(store, days)["reply_time"]
        return enquiries.report(store, app.state.knowledge, days, speed, quiet_hours)

    @app.post("/api/enquiries/{cid}", dependencies=admin_only)
    async def enquiry_update(cid: int, body: EnquiryInput):
        follow_up = None if body.follow_up_on is None else str(body.follow_up_on)
        reason = None if body.lost_reason is None else body.lost_reason.strip()
        try:
            enquiries.update(store, cid, app.state.knowledge.directory.name, reason, follow_up)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        return {"ok": True}

    @app.post("/api/crm/contacts/{cid}", dependencies=admin_only)
    async def crm_update(cid: int, body: CrmInput):
        try:
            update_crm(store, cid, body)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        logger.bind(chat=cid).info("Contact updated: {}", ", ".join(sorted(body.model_fields_set)))
        return {"ok": True}

    @app.post("/api/bookings/{cid}/reschedule", dependencies=admin_only)
    async def booking_reschedule(cid: int, body: RescheduleInput):
        try:
            label = reschedule(store, cid, body)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        logger.bind(chat=cid).info("Visit moved by the team")
        return {"ok": True, "preferred_time": label}

    @app.get("/api/bookings", dependencies=admin_only)
    async def bookings_view():
        m = masker()
        return [
            m.row(b, "request", "preferred_excerpt", "notes", "name", "service_interest")
            for b in bookings(store)
        ]

    @app.get("/api/catalogue", dependencies=admin_only)
    async def catalogue_view():
        data = catalogue(app.state.knowledge)
        m = masker()
        for item in data["items"]:
            m.row(item, "name", "description")
        for price in data["prices"]:
            m.row(price, "name")
        manifest = app.state.knowledge.manifest
        data["pack"] = pack_label(app.state.knowledge.directory, manifest)
        return data

    @app.get("/api/quick-replies", dependencies=admin_only)
    async def quick_list():
        return quick_replies(store)

    @app.post("/api/quick-replies", dependencies=admin_only)
    async def quick_create(body: QuickReplyInput):
        if len(quick_replies(store)) >= 50:
            raise HTTPException(409, "Up to 50 quick replies are supported.")
        with store.transaction() as con:
            qid = con.execute(
                "INSERT INTO quick_replies(title,text,created_at) VALUES (?,?,?)",
                (body.title.strip(), body.text.strip(), time.time()),
            ).lastrowid
        return {"id": qid}

    @app.delete("/api/quick-replies/{qid}", dependencies=admin_only)
    async def quick_delete(qid: int):
        with store.transaction() as con:
            con.execute("DELETE FROM quick_replies WHERE id=?", (qid,))
        return {"ok": True}

    @app.get("/api/workspace", dependencies=admin_only)
    async def workspace_settings():
        active = app.state.knowledge.directory.resolve()
        packs = []
        for d in discover_packs():
            try:
                k = Knowledge(d, apply_copy=False) if d.resolve() != active else app.state.knowledge
                packs.append(
                    {
                        "id": d.name,
                        "label": pack_label(d, k.manifest),
                        "approved": k.approved,
                        "version": k.manifest.get("version"),
                        "prices": len(k.available_prices()),
                        "active": d.resolve() == active,
                    }
                )
            except Exception as exc:  # a broken pack is listed, never activated
                logger.warning("Business {} has a problem: {}", d.name, where(exc))
                packs.append({"id": d.name, "label": d.name, "error": type(exc).__name__})
        return {
            "brand": BRAND,
            "packs": packs,
            "mask_business_names": setting(store, "mask_business_names", "true") == "true",
            "visit_hours": {
                "open": f"{visits.hours(store)[0] // 60:02d}:{visits.hours(store)[0] % 60:02d}",
                "close": f"{visits.hours(store)[1] // 60:02d}:{visits.hours(store)[1] % 60:02d}",
                "text": visits.hours_text(*visits.hours(store)),
            },
            "visit_auto_confirm": visits.auto_confirm(store),
            "visit_capacity": visits.capacity(store),
            "agent_token_configured": len(cfg.agent_api_token.get_secret_value()) >= 32,
            "mode": cfg.whatsapp_mode,
        }

    @app.post("/api/workspace", dependencies=admin_only)
    async def workspace_update(body: SettingsInput):
        if body.mask_business_names is not None:
            set_setting(
                store, "mask_business_names", "true" if body.mask_business_names else "false"
            )
        if body.visit_open or body.visit_close:
            current = visits.hours(store)
            start = body.visit_open or f"{current[0] // 60:02d}:{current[0] % 60:02d}"
            end = body.visit_close or f"{current[1] // 60:02d}:{current[1] % 60:02d}"
            if start >= end:
                raise HTTPException(422, "Closing time must be after opening time.")
            set_setting(store, "visit_hours", f"{start}-{end}")
        if body.visit_auto_confirm is not None:
            set_setting(store, "visit_auto_confirm", "true" if body.visit_auto_confirm else "false")
        if body.visit_capacity is not None:
            set_setting(store, "visit_capacity", str(body.visit_capacity))
        logger.info("Settings saved: {}", ", ".join(sorted(body.model_fields_set)))
        return {"ok": True}

    @app.post("/api/packs/activate", dependencies=admin_only)
    async def activate_pack(body: PackInput):
        if not PACK_NAME.match(body.id) or not (ROOT / body.id / "manifest.json").is_file():
            raise HTTPException(404, "Knowledge pack not found.")
        try:
            candidate = Knowledge(ROOT / body.id, apply_copy=False)
        except Exception as exc:
            logger.error("Business {} could not be loaded: {}", body.id, where(exc))
            raise HTTPException(422, "That knowledge pack could not be loaded.") from None
        if cfg.live and not candidate.approved:
            raise HTTPException(409, "Approve that pack's manifest before using it on WhatsApp.")
        try:
            knowledge = Knowledge(ROOT / body.id)  # now apply its wording to the bot
        except Exception as exc:
            logger.error("Wording of {} could not be applied: {}", body.id, where(exc))
            Knowledge(app.state.knowledge.directory)
            raise HTTPException(422, "That pack's copy.json could not be applied.") from None
        changed = knowledge.directory.resolve() != app.state.knowledge.directory.resolve()
        app.state.knowledge = knowledge
        app.state.worker.knowledge = knowledge
        apply_prompt(app.state.worker, knowledge, cfg)
        if changed:  # activating the current pack again only reloads its files
            store.switch_pack(body.id)
        logger.info(
            "Active business {}: {} ({} items, {} approved prices)",
            "changed" if changed else "reloaded",
            body.id,
            len(knowledge.items),
            len(knowledge.available_prices()),
        )
        return {"ok": True, "label": pack_label(knowledge.directory, knowledge.manifest)}

    # ------------------------------------------------------------ Agent API (read-only)
    async def agent(request: Request, authorization: Annotated[str | None, Header()] = None):
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        recent = [t for t in failed.get(ip, []) if now - t < 60]
        if len(recent) >= 20:
            raise HTTPException(429, "Too many failed attempts. Try again in a minute.")
        given = (authorization or "").encode()
        for secret in (cfg.agent_api_token, cfg.admin_token):
            value = secret.get_secret_value()
            if len(value) >= 32 and hmac.compare_digest(("Bearer " + value).encode(), given):
                failed.pop(ip, None)
                return
        if len(failed) > 256:
            failed.clear()
        failed[ip] = recent + [now]
        logger.warning("Agent API refused: wrong or missing key ({} in a minute)", len(recent) + 1)
        raise HTTPException(401, "Send Authorization: Bearer <AGENT_API_TOKEN>.")

    agent_only = [Depends(agent)]

    @app.get("/api/v1/leads", dependencies=agent_only)
    async def v1_leads(status: str | None = None, tag: str | None = None, since: float = 0):
        rows = contacts(store, since)
        if status:
            rows = [r for r in rows if r["status"] == status]
        if tag:
            rows = [r for r in rows if tag.lower() in r["tags"]]
        return {"data": rows, "count": len(rows), "generated_at": time.time()}

    @app.get("/api/v1/conversations", dependencies=agent_only)
    async def v1_conversations(since: float = 0):
        rows = contacts(store, since)
        return {"data": rows, "count": len(rows), "generated_at": time.time()}

    @app.get("/api/v1/conversations/{cid}", dependencies=agent_only)
    async def v1_conversation(cid: int):
        detail = store.detail(cid)
        if not detail:
            raise HTTPException(404, "Conversation not found.")
        messages = [
            {k: m[k] for k in ("id", "direction", "text", "message_type", "created_at", "delivery")}
            for m in detail["messages"]
        ]
        return {"contact": contact(store, cid), "messages": messages}

    @app.get("/api/v1/bookings", dependencies=agent_only)
    async def v1_bookings():
        rows = bookings(store)
        return {"data": rows, "count": len(rows), "generated_at": time.time()}
