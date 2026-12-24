import hashlib
import hmac
import json
import time
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from google import genai
from google.genai import types
from pydantic import SecretStr, ValidationError

from app.config import ROOT
from app.knowledge import Knowledge, Price
from app.llm import GeminiModel, MockModel, OllamaModel
from app.main import create_app, csv_export
from app.models import Decision
from app.policy import safe_model_reply
from app.store import Store
from app.webhooks import authenticated, parse_payload
from app.whatsapp import SimulatorSender, WhatsAppSender


def live_settings(settings, mode="meta_cloud"):
    return settings.model_copy(
        update={
            "whatsapp_mode": mode,
            "llm_provider": "gemini_paid",
            "whatsapp_phone_number_id": "123456789",
            "whatsapp_waba_id": "987654321",
            "whatsapp_access_token": SecretStr("test-provider-secret"),
            "whatsapp_api_version": "v99.0",
            "meta_app_secret": SecretStr("test-app-secret-12345678"),
            "webhook_verify_token": SecretStr("test-verification-" + "v" * 32),
            "provider_webhook_auth": SecretStr("Basic " + "dGVzdGluZy1vbmx5" * 4),
            "gemini_api_key": SecretStr("test-gemini-secret"),
            "gemini_model": "test-configured-model",
            "gemini_billing_confirmed": True,
        }
    )


def payload(settings, messages=None, statuses=None, field="messages"):
    value = {
        "metadata": {"phone_number_id": settings.whatsapp_phone_number_id},
        "messages": messages or [],
        "statuses": statuses or [],
    }
    if field == "smb_message_echoes":
        value["message_echoes"] = value.pop("messages")
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": settings.whatsapp_waba_id, "changes": [{"field": field, "value": value}]}],
    }


def message(mid="wamid.test", sender="919876543210", text="DEMO"):
    return {
        "id": mid,
        "from": sender,
        "type": "text",
        "timestamp": str(int(time.time())),
        "text": {"body": text},
    }


def signed(settings, body):
    return {
        "x-hub-signature-256": "sha256="
        + hmac.new(
            settings.meta_app_secret.get_secret_value().encode(), body, hashlib.sha256
        ).hexdigest(),
        "content-type": "application/json",
    }


def test_admin_auth_static_files_and_request_limits(settings):
    with TestClient(create_app(settings, start_worker=False)) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/").status_code == 200
        assert "frame-ancestors 'none'" in client.get("/").headers["content-security-policy"]
        assert client.get("/assets/console.js").status_code == 200
        for route in [
            "/api/overview",
            "/api/conversations",
            "/api/leads",
            "/api/leads.csv",
            "/api/demo-qr",
        ]:
            assert client.get(route).status_code == 401
        assert client.get("/.env").status_code == 404
        assert client.get("/data/demo.sqlite3").status_code == 404
        assert (
            client.post(
                "/webhook", content=b"{}", headers={"x-hub-signature-256": "wrong"}
            ).status_code
            == 401
        )
        assert client.post("/webhook", content=b"x" * 1_048_577).status_code == 413
        headers = {"Authorization": "Bearer " + settings.admin_token.get_secret_value()}
        overview = client.get("/api/overview", headers=headers)
        assert overview.status_code == 200
        assert settings.admin_token.get_secret_value() not in overview.text
        assert (
            client.post(
                "/api/simulate", json={"sender": "919876543210", "text": "DEMO"}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/simulate", json={"sender": "sim-owner", "text": "DEMO"}, headers=headers
            ).status_code
            == 202
        )


@pytest.mark.parametrize("webhook_path", ["/webhook", "/webhooks/whatsapp"])
def test_webhook_challenge_signature_dedup_and_batch_processing(settings, webhook_path):
    cfg = live_settings(settings)
    app = create_app(cfg, model=MockModel(), sender=SimulatorSender(), start_worker=False)
    with TestClient(app) as client:
        challenge = client.get(
            webhook_path,
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": cfg.webhook_verify_token.get_secret_value(),
                "hub.challenge": "challenge-123",
            },
        )
        assert challenge.status_code == 200 and challenge.text == "challenge-123"
        assert (
            client.get(
                webhook_path,
                params={
                    "hub.mode": "subscribe",
                    "hub.verify_token": "wrong",
                    "hub.challenge": "123",
                },
            ).status_code
            == 403
        )
        data = payload(cfg, [message("first"), message("second", "919876543211")])
        raw = json.dumps(data).encode()
        assert client.post(webhook_path, content=raw).status_code == 401
        accepted = client.post(webhook_path, content=raw, headers=signed(cfg, raw))
        assert accepted.status_code == 200 and accepted.json()["received"] == 2
        assert (
            client.post(webhook_path, content=raw, headers=signed(cfg, raw)).json()["received"] == 0
        )
        assert app.state.store.stats()["queue"] == 2
        assert (
            client.post(
                "/api/simulate",
                json={"sender": "sim-user", "text": "DEMO"},
                headers={"Authorization": "Bearer " + cfg.admin_token.get_secret_value()},
            ).status_code
            == 404
        )
        tampered = raw + b" "
        assert (
            client.post(webhook_path, content=tampered, headers=signed(cfg, raw)).status_code == 401
        )


def test_webhook_routing_and_malformed_item_isolation(settings):
    cfg = live_settings(settings)
    malformed = message("bad")
    malformed["text"] = None
    data = payload(cfg, [None, malformed, message("good")])
    assert [e.provider_id for e in parse_payload(data, cfg)] == ["good"]
    data["entry"][0]["id"] = "wrong-account"
    assert parse_payload(data, cfg) == []
    data = payload(cfg, [message()], field="history")
    assert parse_payload(data, cfg) == []
    data = payload(cfg, [message()])
    data["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "wrong-number"
    assert parse_payload(data, cfg) == []


def test_coexistence_echo_and_status_parser(settings):
    cfg = live_settings(settings, "360dialog")
    msg = message()
    msg["to"] = "919876543299"
    events = parse_payload(payload(cfg, [msg], field="smb_message_echoes"), cfg)
    assert events[0].kind == "echo" and events[0].sender == msg["to"]
    statuses = [
        {
            "id": "outbound",
            "recipient_id": "919876543299",
            "timestamp": "12345",
            "status": "delivered",
            "biz_opaque_callback_data": "outbox-operation",
        }
    ]
    event = parse_payload(payload(cfg, statuses=statuses), cfg)[0]
    assert event.kind == "status" and event.callback_id == "outbox-operation"
    auth = cfg.provider_webhook_auth.get_secret_value()
    assert authenticated(b"{}", {"authorization": auth}, cfg)
    assert not authenticated(
        b"{}", {"authorization": "Bearer " + cfg.whatsapp_access_token.get_secret_value()}, cfg
    )


@pytest.mark.parametrize("mode", ["meta_cloud", "360dialog"])
async def test_live_sender_uses_correct_auth_and_authenticated_recipient(settings, mode):
    cfg = live_settings(settings, mode)
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.accepted"}]})

    sender = WhatsAppSender(cfg, httpx.MockTransport(handler))
    result = await sender.send_text("919876543210", "Hello", "operation-123")
    assert result.state == "submitted" and result.provider_id == "wamid.accepted"
    request = seen[0]
    data = json.loads(request.content)
    assert data["to"] == "919876543210" and data["biz_opaque_callback_data"] == "operation-123"
    if mode == "meta_cloud":
        assert request.url.host == "graph.facebook.com"
        assert request.headers["authorization"] == "Bearer test-provider-secret"
        assert "d360-api-key" not in request.headers
    else:
        assert str(request.url) == "https://waba-v2.360dialog.io/messages"
        assert request.headers["d360-api-key"] == "test-provider-secret"
        assert "authorization" not in request.headers
    await sender.close()


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (429, "retry"),
        (401, "failed"),
        (400, "failed"),
        (500, "unknown"),
        (503, "unknown"),
        (408, "unknown"),
        (302, "failed"),
        (200, "unknown"),
    ],
)
async def test_provider_failures_classify_delivery_ambiguity(settings, status, state):
    sender = WhatsAppSender(
        live_settings(settings),
        httpx.MockTransport(lambda request: httpx.Response(status, json={})),
    )
    assert (await sender.send_text("919876543210", "test", "op")).state == state
    await sender.close()


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (httpx.ReadTimeout, "unknown"),
        (httpx.WriteTimeout, "unknown"),
        (httpx.ConnectTimeout, "retry"),
        (httpx.ConnectError, "retry"),
    ],
)
async def test_network_failures_do_not_blindly_retry(settings, error, state):
    def handler(request):
        raise error("test")

    sender = WhatsAppSender(live_settings(settings), httpx.MockTransport(handler))
    assert (await sender.send_text("919876543210", "test", "op")).state == state
    await sender.close()


async def test_gemini_sdk_structured_output_and_token_usage(settings):
    cfg = live_settings(settings)
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "reply": "What would you like to automate?",
                                            "action": "reply",
                                            "language": "en",
                                            "facts": [],
                                            "price_id": None,
                                        }
                                    )
                                }
                            ],
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 10,
                    "candidatesTokenCount": 20,
                    "thoughtsTokenCount": 3,
                },
            },
        )

    model = GeminiModel(cfg)
    await model.close()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    model.client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(
            httpx_async_client=client, retry_options=types.HttpRetryOptions(attempts=1)
        ),
    )
    result = await model.generate(
        [{"id": 1, "direction": "incoming", "message_type": "text", "text": "Hi"}],
        {},
        "en",
        Knowledge(ROOT / "knowledge"),
    )
    assert (
        result.decision.action == "reply"
        and result.input_tokens == 10
        and result.output_tokens == 23
    )
    assert seen[0]["generationConfig"]["responseMimeType"] == "application/json"
    config = seen[0]["generationConfig"]
    assert "responseSchema" not in config
    schema = config["responseJsonSchema"]
    assert schema["additionalProperties"] is False
    assert schema["$defs"]["LeadFact"]["additionalProperties"] is False
    assert cfg.admin_token.get_secret_value() not in json.dumps(seen)
    await model.close()
    await client.aclose()


async def test_ollama_structured_output_is_local(settings):
    settings.llm_provider, settings.ollama_model = "ollama", "local-test-model"
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"reply":"How can I help?","language":"en"}'},
                "prompt_eval_count": 7,
                "eval_count": 9,
            },
        )

    model = OllamaModel(settings)
    await model.client.aclose()
    model.client = httpx.AsyncClient(
        base_url=settings.ollama_base_url, transport=httpx.MockTransport(handler)
    )
    result = await model.generate([], {}, "en", Knowledge(ROOT / "knowledge"))
    assert result.input_tokens == 7 and result.output_tokens == 9
    assert seen[0].url.host == "127.0.0.1" and json.loads(seen[0].content)["stream"] is False
    await model.close()


def test_configuration_fails_closed_for_unapproved_live_processing(settings):
    cfg = live_settings(settings)
    cfg.gemini_billing_confirmed = False
    assert any("BILLING" in problem for problem in cfg.problems())
    cfg.llm_provider = "mock"
    assert any("mock" in problem for problem in cfg.problems())
    cfg.llm_provider, cfg.ollama_base_url, cfg.ollama_model = (
        "ollama",
        "http://example.com",
        "model",
    )
    assert any("loopback" in problem for problem in cfg.problems())
    cfg.bot_default_enabled = True
    assert not any("BOT_DEFAULT_ENABLED" in problem for problem in cfg.problems())
    assert cfg.session_minutes == 1440
    assert cfg.reply_limit == 100


def test_transport_modes_cannot_reuse_simulator_database(settings):
    Store(settings).initialize()
    with pytest.raises(RuntimeError, match="separate DATABASE_PATH"):
        Store(live_settings(settings)).initialize()


def test_pricing_approval_and_expiry_are_enforced():
    today = date.today()
    p = Price(
        id="test",
        service="Synthetic test",
        currency="INR",
        minimum=100,
        maximum=200,
        approved_for_sharing=True,
        approved_by="test",
        approved_at=today,
        valid_until=today + timedelta(days=1),
        version="1",
        inclusions=["test scope"],
        recurring_costs=["test recurring charge"],
    )
    assert p.approved(today)
    assert not p.approved(today + timedelta(days=2))
    p.approved_for_sharing = False
    assert not p.approved(today)


@pytest.mark.parametrize(
    "text",
    [
        "Costs ₹999",
        "INR 999",
        "A thousand rupees",
        "We guarantee success",
        "Your meeting is booked",
        "We saved your lead",
        "The price is one hundred",
        "पाँच हजार रुपये",
        "પાંચ હજાર રૂપિયા",
    ],
)
def test_unsafe_model_claims_never_pass_through(text):
    assert safe_model_reply(text, "en", [], 1200) != text


def test_model_cannot_choose_recipient_or_add_tools():
    with pytest.raises(ValidationError):
        Decision.model_validate({"reply": "Hi", "recipient": "other-person"})


def test_blank_price_amounts_remain_unavailable():
    price = Price(
        id="pending",
        service="WhatsApp assistant",
        currency="INR",
        minimum=None,
        maximum=None,
        approved_for_sharing=False,
        approved_by=None,
        valid_until=None,
        version="draft",
        inclusions=[],
        recurring_costs=[],
    )
    assert not price.approved(date.today())


def test_csv_formula_injection_is_neutralized():
    output = csv_export(
        [
            {
                "name": '=HYPERLINK("https://evil.invalid")',
                "business": "  +cmd",
                "problem": "@SUM(A1)",
                "email": "normal@example.invalid",
            }
        ]
    )
    assert "'=HYPERLINK" in output and "'  +cmd" in output and "'@SUM" in output
    assert "normal@example.invalid" in output
