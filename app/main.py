import csv
import hmac
import io
import json
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field, ValidationError

from app import workspace
from app.config import ROOT, Settings
from app.domain import PHOTO_NAME
from app.knowledge import Knowledge
from app.logs import logger, setup, where
from app.models import IncomingEvent
from app.store import QueueFull, Store
from app.webhooks import authenticated, parse_payload
from app.worker import Worker


class BodyLimitMiddleware:
    def __init__(self, app, limit=1_048_576):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        data = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            data.extend(message.get("body", b""))
            if len(data) > self.limit:
                return await JSONResponse({"detail": "Request too large."}, 413)(
                    scope, receive, send
                )
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(data), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


class SimulateInput(BaseModel):
    sender: str = Field(pattern=r"^sim-[a-zA-Z0-9_-]{1,40}$")
    text: str = Field(min_length=1, max_length=4000)
    message_type: Literal["text", "image", "audio"] = "text"
    event_id: str | None = Field(default=None, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")


class ControlInput(BaseModel):
    action: Literal["pause", "resume", "reset", "extend"]


class GlobalInput(BaseModel):
    enabled: bool


class ManualInput(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ResolveInput(BaseModel):
    outcome: Literal["sent", "not_sent"]


def csv_export(rows: list[dict]) -> str:
    fields = [
        "contact_id",
        "whatsapp_id",
        "name",
        "business",
        "industry",
        "problem",
        "service_interest",
        "budget",
        "timeline",
        "email",
        "next_step",
        "updated_at",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        clean = {}
        for key in fields:
            value = str(row.get(key) or "")
            # Prevent formula evaluation when customer-supplied data is opened in Excel.
            clean[key] = (
                "'" + value
                if value.lstrip().startswith(("=", "+", "-", "@"))
                or value.startswith(("\t", "\r", "\n"))
                else value
            )
        writer.writerow(clean)
    return output.getvalue()


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
PROXY_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-forwarded-host", "forwarded")


def docker_gateway(routes: Path = Path("/proc/net/route")) -> str:
    """The address Docker uses for connections from the host computer, or ""."""
    try:
        for line in routes.read_text().splitlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000" and fields[2] != "00000000":
                return ".".join(str(b) for b in reversed(bytes.fromhex(fields[2])))
    except (OSError, ValueError, IndexError):
        pass
    return ""


def on_this_computer(request: Request, gateway: str = "") -> bool:
    """A browser on this machine talking to the server directly, not through the tunnel.

    The tunnel also connects from 127.0.0.1, so its requests are told apart by the public
    Host name and the proxy headers Cloudflare adds. Cross-site pages and DNS-rebinding
    (another site name pointing at 127.0.0.1) are refused by the Host/Origin checks.
    """
    if not request.client or request.client.host not in {"127.0.0.1", "::1", gateway or "::1"}:
        return False
    if any(h in request.headers for h in PROXY_HEADERS):
        return False
    host = urlparse("http://" + request.headers.get("host", "")).hostname or ""
    if host not in LOCAL_HOSTS:
        return False
    origin = request.headers.get("origin")
    if origin and (urlparse(origin).hostname or "") not in LOCAL_HOSTS:
        return False
    return request.headers.get("sec-fetch-site", "same-origin") in {"same-origin", "none"}


def create_app(settings: Settings | None = None, *, model=None, sender=None, start_worker=True):
    cfg = settings or Settings()
    if settings is None:  # the real server; tests pass their own settings
        setup(cfg)
    store = Store(cfg)
    failed_auth: dict[str, list[float]] = {}
    gateway = docker_gateway() if cfg.dashboard_docker_host else ""

    @asynccontextmanager
    async def lifespan(app):
        problems = cfg.problems()
        for problem in problems:
            logger.error("Configuration: {}", problem)
        if problems:
            raise RuntimeError("Configuration needs attention:\n" + "\n".join(problems))
        store.initialize()
        # The knowledge pack chosen in the dashboard's Settings is remembered per database.
        knowledge = Knowledge(workspace.active_pack_dir(store, cfg))
        if cfg.live and not knowledge.approved:
            raise RuntimeError(
                "Configuration needs attention:\n"
                "Review and approve the knowledge pack's manifest.json before receiving live chats."
            )
        worker = Worker(cfg, store, knowledge, model=model, sender=sender)
        workspace.apply_prompt(worker, knowledge, cfg)
        app.state.worker, app.state.knowledge = worker, knowledge
        if start_worker:
            await worker.start()
        logger.info(
            "Agent ready: WhatsApp {}, AI {}, business {}, database {}",
            cfg.whatsapp_mode,
            cfg.gemini_model if cfg.llm_provider == "gemini_paid" else cfg.llm_provider,
            knowledge.directory.name,
            cfg.database_path.name,
        )
        try:
            yield
        finally:
            await worker.stop()

    app = FastAPI(
        title="Lets Automation WhatsApp Agent",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.store, app.state.settings = store, cfg
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def response_headers(request, call_next):
        started = time.perf_counter()
        # The path only: a query string can hold the webhook verify token.
        what = request.method + " " + request.url.path.encode("unicode_escape").decode()[:120]
        try:
            response = await call_next(request)
        except Exception as exc:
            logger.error("{} crashed: {}", what, where(exc))
            raise
        took, code = time.perf_counter() - started, response.status_code
        level = "ERROR" if code >= 500 else "WARNING" if code >= 400 or took > 3 else "DEBUG"
        if level == "DEBUG" and request.method in {"POST", "DELETE"}:
            level = "DEBUG" if "/webhook" in request.url.path else "INFO"
        logger.log(level, "{} -> {} in {:.0f} ms", what, code, took * 1000)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    async def admin(request: Request, authorization: Annotated[str | None, Header()] = None):
        if cfg.dashboard_local_no_login and on_this_computer(request, gateway):
            return
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        recent = [t for t in failed_auth.get(ip, []) if now - t < 60]
        if len(recent) >= 20:
            raise HTTPException(429, "Too many failed unlock attempts. Try again in a minute.")
        expected = "Bearer " + cfg.admin_token.get_secret_value()
        if len(cfg.admin_token.get_secret_value()) < 32 or not hmac.compare_digest(
            expected.encode(), (authorization or "").encode()
        ):
            if len(failed_auth) > 256:
                failed_auth.clear()
            failed_auth[ip] = recent + [now]
            if authorization:  # a dashboard that is simply locked sends no key
                logger.warning(
                    "Dashboard unlock failed: wrong key ({} in a minute)", len(recent) + 1
                )
            raise HTTPException(401, "Enter the ADMIN_TOKEN from your private .env file.")
        failed_auth.pop(ip, None)

    admin_only = [Depends(admin)]

    @app.get("/api/session")
    async def session_info(request: Request):
        """Tells the dashboard whether it may open without the access key."""
        return {
            "no_login": bool(cfg.dashboard_local_no_login and on_this_computer(request, gateway))
        }

    @app.get("/healthz")
    async def health():
        worker = app.state.worker
        alive = bool(worker.task and not worker.task.done()) if start_worker else True
        return JSONResponse(
            {"status": "ok" if alive and not worker.last_error else "degraded"},
            status_code=200 if alive and not worker.last_error else 503,
        )

    @app.get("/")
    async def console():
        return FileResponse(ROOT / "app/static/index.html")

    @app.get("/assets/{name}")
    async def asset(name: str):
        if name not in {"console.css", "console.js"}:
            raise HTTPException(404)
        return FileResponse(ROOT / "app/static" / name)

    @app.get("/photos/{pack}/photos/{name}")
    async def photo(pack: str, name: str):
        """Product pictures for the dashboard. Only image files inside a knowledge pack."""
        if not workspace.PACK_NAME.match(pack) or not PHOTO_NAME.fullmatch(name):
            raise HTTPException(404)
        path = ROOT / pack / "photos" / name
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path)

    @app.get("/webhooks/whatsapp")
    @app.get("/webhook")
    async def verify(request: Request):
        q = request.query_params
        token = cfg.webhook_verify_token.get_secret_value()
        if (
            cfg.whatsapp_mode != "meta_cloud"
            or not token
            or q.get("hub.mode") != "subscribe"
            or not hmac.compare_digest(q.get("hub.verify_token", "").encode(), token.encode())
        ):
            logger.warning("Webhook verification refused: wrong token or mode")
            raise HTTPException(403, "Verification failed.")
        challenge = q.get("hub.challenge", "")
        if not challenge or len(challenge) > 512:
            raise HTTPException(400, "Invalid challenge.")
        logger.info("Webhook address verified")
        return PlainTextResponse(challenge)

    @app.post("/webhooks/whatsapp")
    @app.post("/webhook")
    async def webhook(request: Request):
        raw = await request.body()
        if not authenticated(raw, request.headers, cfg):
            logger.warning("Webhook refused: bad signature. Check META_APP_SECRET in .env")
            raise HTTPException(401, "Invalid webhook authentication.")
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError()
            events = parse_payload(payload, cfg)
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning("Webhook refused: unreadable content, {}", where(exc))
            raise HTTPException(400, "Invalid webhook payload.") from None
        try:
            accepted = store.ingest(events)
        except QueueFull:
            raise HTTPException(503, "Queue is full; retry later.") from None
        logger.debug("Webhook: {} event(s), {} new", len(events), accepted)
        return {"received": accepted}

    @app.get("/api/overview", dependencies=admin_only)
    async def overview():
        return {
            "mode": cfg.whatsapp_mode,
            "automatic_replies": cfg.bot_default_enabled,
            "ai": cfg.llm_provider,
            "model": cfg.gemini_model
            if cfg.llm_provider == "gemini_paid"
            else cfg.ollama_model
            if cfg.llm_provider == "ollama"
            else "Offline rehearsal",
            "company": app.state.knowledge.manifest.get("company_name"),
            "sample_prompts": app.state.knowledge.domain.sample_prompts,
            "knowledge_approved": app.state.knowledge.approved,
            "session_minutes": cfg.session_minutes,
            "reply_cap": cfg.reply_limit,
            "stats": store.stats(),
            "worker_error": app.state.worker.last_error,
            "demo_link": f"https://wa.me/{cfg.company_whatsapp_number}?text=DEMO"
            if cfg.company_whatsapp_number
            else None,
        }

    @app.get("/api/conversations", dependencies=admin_only)
    async def conversations():
        mask = workspace.Masker(store)
        return [mask.row(r, "preview", "name", "business") for r in store.conversations()]

    @app.get("/api/conversations/{cid}", dependencies=admin_only)
    async def conversation(cid: int):
        detail = store.detail(cid)
        if not detail:
            raise HTTPException(404, "Conversation not found.")
        mask = workspace.Masker(store)
        for message in detail["messages"]:
            mask.row(message, "text")
        mask.row(detail["lead"], "name", "business", "problem", "service_interest")
        return detail

    @app.post("/api/conversations/{cid}/control", dependencies=admin_only)
    async def control(cid: int, body: ControlInput):
        try:
            store.control(cid, body.action)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"ok": True}

    @app.post("/api/conversations/{cid}/reply", dependencies=admin_only)
    async def manual(cid: int, body: ManualInput):
        if not body.text.strip():
            raise HTTPException(422, "Write a message first.")
        try:
            oid = store.queue_manual(cid, body.text.strip())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        workspace.mark_contacted(store, cid)
        return {"queued": oid}

    @app.post("/api/automation", dependencies=admin_only)
    async def global_toggle(body: GlobalInput):
        store.global_control(body.enabled)
        return {"ok": True}

    @app.post("/api/outbox/{oid}/resolve", dependencies=admin_only)
    async def resolve(oid: str, body: ResolveInput):
        try:
            store.resolve_unknown(oid, body.outcome)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"ok": True}

    @app.get("/api/leads", dependencies=admin_only)
    async def leads():
        mask = workspace.Masker(store)
        return [
            mask.row(r, "name", "business", "problem", "service_interest")
            for r in store.rows(
                "SELECT l.*,c.whatsapp_id FROM leads l JOIN contacts c ON c.id=l.contact_id ORDER BY l.updated_at DESC LIMIT 500"
            )
        ]

    @app.get("/api/leads.csv", dependencies=admin_only)
    async def export():
        rows = store.rows(
            "SELECT l.*,c.whatsapp_id FROM leads l JOIN contacts c ON c.id=l.contact_id ORDER BY l.updated_at DESC"
        )
        return Response(
            "\ufeff" + csv_export(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="lets-automation-leads.csv"'},
        )

    @app.get("/api/demo-qr", dependencies=admin_only)
    async def qr():
        if not re.fullmatch(r"[1-9][0-9]{6,14}", cfg.company_whatsapp_number):
            raise HTTPException(409, "Set your confirmed COMPANY_WHATSAPP_NUMBER in .env first.")
        import qrcode

        output = io.BytesIO()
        qrcode.make(f"https://wa.me/{cfg.company_whatsapp_number}?text=DEMO").save(
            output, format="PNG"
        )
        return Response(output.getvalue(), media_type="image/png")

    @app.post("/api/simulate", dependencies=admin_only, status_code=202)
    async def simulate(body: SimulateInput):
        if cfg.live:
            raise HTTPException(404, "The simulator is unavailable for live WhatsApp.")
        identifier = body.event_id or uuid.uuid4().hex
        event = IncomingEvent(
            key="sim:" + identifier,
            kind="incoming",
            sender=body.sender,
            timestamp=time.time(),
            text=body.text,
            message_type=body.message_type,
            provider_id="sim-in-" + identifier,
        )
        try:
            count = store.ingest([event])
        except QueueFull:
            raise HTTPException(503, "Demo queue is full.") from None
        contact = store.one("SELECT id FROM contacts WHERE whatsapp_id=?", (body.sender,))
        return {"accepted": count, "contact_id": contact["id"], "event_id": identifier}

    workspace.register(app, store, cfg, admin_only)

    @app.exception_handler(ValidationError)
    async def internal_validation_error(request, exc):
        logger.error("Invalid data returned: {}", where(exc))
        return JSONResponse({"detail": "The operation returned invalid data."}, 500)

    return app


app = create_app()
