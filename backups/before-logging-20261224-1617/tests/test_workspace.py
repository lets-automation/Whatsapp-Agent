"""Workspace features: CRM, bookings, analytics, quick replies, masking, packs, Agent API."""

import re

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import ROOT
from app.knowledge import Knowledge
from app.llm import MockModel
from app.main import create_app
from app.whatsapp import SimulatorSender
from tests.conftest import Harness

AGENT_TOKEN = "agent-token-" + "y" * 32


@pytest.fixture(autouse=True)
def default_pack_afterwards():
    yield
    Knowledge(ROOT / "knowledge")


@pytest.fixture
def ws(settings):
    settings.agent_api_token = SecretStr(AGENT_TOKEN)
    settings.bot_default_enabled = True
    h = Harness(settings)
    app = create_app(settings, model=MockModel(), sender=SimulatorSender(), start_worker=False)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + settings.admin_token.get_secret_value()
        yield h, client


async def chat(h, *texts, sender="sim-asha"):
    cid = None
    for text in texts:
        cid = h.incoming(text, sender=sender)
        await h.drain()
    return cid


async def test_crm_status_tags_notes_and_validation(ws):
    h, client = ws
    cid = await chat(h, "Hi there")
    row = client.get(f"/api/crm/contacts/{cid}").json()
    assert row["status"] == "new" and row["tags"] == []
    ok = client.post(
        f"/api/crm/contacts/{cid}",
        json={"status": "contacted", "tags": ["VIP", "vip", "wedding"], "notes": " call after 6 "},
    )
    assert ok.status_code == 200
    row = client.get(f"/api/crm/contacts/{cid}").json()
    assert row["status"] == "contacted" and row["tags"] == ["vip", "wedding"]
    assert row["notes"] == "call after 6"
    assert client.post(f"/api/crm/contacts/{cid}", json={"status": "maybe"}).status_code == 422
    assert client.post(f"/api/crm/contacts/{cid}", json={"tags": ["<script>"]}).status_code == 422
    assert client.post("/api/crm/contacts/999", json={"status": "won"}).status_code == 404
    audit = client.get(f"/api/conversations/{cid}").json()["audit"]
    assert any(a["action"] == "status_contacted" for a in audit)


async def test_booking_request_confirm_moves_lead_to_booked(ws):
    h, client = ws
    cid = await chat(h, "Hello", "I'd like to visit your showroom on Saturday")
    rows = client.get("/api/bookings").json()
    assert len(rows) == 1 and rows[0]["booking_state"] == "requested"
    assert "showroom" in rows[0]["request"]
    client.post(f"/api/crm/contacts/{cid}", json={"booking_state": "confirmed"})
    assert client.get("/api/bookings").json()[0]["booking_state"] == "confirmed"
    assert client.get(f"/api/crm/contacts/{cid}").json()["status"] == "booked"


async def test_analytics_counts_reply_time_and_topics(ws):
    h, client = ws
    await chat(h, "Hi", "What are your prices?", "I'd like to visit your store")
    await chat(h, "What are your prices?", sender="sim-ravi")
    a = client.get("/api/analytics?days=7").json()
    assert a["totals"]["conversations"] == 2
    assert a["totals"]["incoming"] == 4 and a["totals"]["bot"] == 4
    assert a["reply_time"]["count"] == 4 and a["reply_time"]["average_seconds"] is not None
    topics = {t["topic"]: t["count"] for t in a["topics"]}
    assert topics["Greetings"] == 1 and topics["Prices & quotes"] == 2
    assert topics["Visits & appointments"] == 1
    assert a["pipeline"]["new"] == 2 and len(a["per_day"]) == 7
    assert a["top_messages"][0] == {"text": "what are your prices?", "count": 2}


def test_quick_replies_seed_create_delete(ws):
    _, client = ws
    seeded = client.get("/api/quick-replies").json()
    assert len(seeded) >= 5
    new = client.post("/api/quick-replies", json={"title": "Hours", "text": "Open 11 to 8."})
    qid = new.json()["id"]
    assert any(q["id"] == qid for q in client.get("/api/quick-replies").json())
    assert client.delete(f"/api/quick-replies/{qid}").status_code == 200
    assert not any(q["id"] == qid for q in client.get("/api/quick-replies").json())
    assert len(client.get("/api/quick-replies").json()) == len(seeded)  # not re-seeded


async def test_team_reply_marks_contacted(ws):
    h, client = ws
    cid = await chat(h, "Hi")
    client.post(f"/api/conversations/{cid}/control", json={"action": "pause"})
    assert (
        client.post(f"/api/conversations/{cid}/reply", json={"text": "Hello!"}).status_code == 200
    )
    assert client.get(f"/api/crm/contacts/{cid}").json()["status"] == "contacted"


async def test_business_names_masked_in_dashboard_not_in_agent_api(ws):
    h, client = ws
    assert client.post("/api/packs/activate", json={"id": "knowledge-jewellery"}).status_code == 200
    h.worker.knowledge = Knowledge(ROOT / "knowledge-jewellery")
    cid = await chat(h, "Hi")
    name = h.worker.knowledge.manifest["company_name"]
    shown = client.get(f"/api/conversations/{cid}").text
    assert name not in shown and "[Business]" in shown
    assert name not in str(client.get("/api/crm/contacts").json())
    raw = client.get(
        f"/api/v1/conversations/{cid}", headers={"Authorization": "Bearer " + AGENT_TOKEN}
    )
    assert name in raw.text  # other agents get the real record
    client.post("/api/workspace", json={"mask_business_names": False})
    assert name in client.get(f"/api/conversations/{cid}").text


def test_pack_switch_applies_and_is_remembered(ws, settings):
    _, client = ws
    packs = {p["id"]: p for p in client.get("/api/workspace").json()["packs"]}
    assert {"knowledge", "knowledge-jewellery"} <= set(packs)
    assert packs["knowledge"]["active"] and packs["knowledge-jewellery"]["label"]
    assert client.post("/api/packs/activate", json={"id": "../app"}).status_code == 404
    assert client.post("/api/packs/activate", json={"id": "knowledge-jewellery"}).status_code == 200
    catalogue = client.get("/api/catalogue").json()
    assert len(catalogue["prices"]) == 7 and catalogue["items"]
    assert client.get("/api/overview").json()["company"] != "Lets Automation"
    # A restart with the same database keeps the chosen pack.
    again = create_app(settings, model=MockModel(), sender=SimulatorSender(), start_worker=False)
    with TestClient(again) as second:
        second.headers["Authorization"] = client.headers["Authorization"]
        active = [p for p in second.get("/api/workspace").json()["packs"] if p["active"]]
        assert active[0]["id"] == "knowledge-jewellery"


async def test_agent_api_is_read_only_and_authenticated(ws):
    h, client = ws
    await chat(h, "Hi", "I'd like to visit your showroom on Sunday")
    agent = {"Authorization": "Bearer " + AGENT_TOKEN}
    for path in ("/api/v1/leads", "/api/v1/conversations", "/api/v1/bookings"):
        assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
        body = client.get(path, headers=agent).json()
        assert body["count"] == 1 and isinstance(body["data"], list)
    assert client.get("/api/v1/leads?status=won", headers=agent).json()["count"] == 0
    assert client.get("/api/v1/conversations?since=9999999999", headers=agent).json()["count"] == 0
    assert client.post("/api/v1/leads", headers=agent).status_code == 405
    # The agent token cannot use the admin dashboard API.
    assert client.get("/api/crm/contacts", headers=agent).status_code == 401
    assert AGENT_TOKEN not in client.get("/api/workspace").text


def test_dashboard_files_carry_only_the_lets_automation_brand():
    text = "".join(
        (ROOT / "app/static" / f).read_text(encoding="utf-8")
        for f in ("index.html", "console.js", "console.css")
    )
    assert "Lets Automation" in text
    for name in ("NPJ", "Jewels", "Aurelia"):
        assert not re.search(name, text, re.I), name


def test_dashboard_opens_without_key_on_this_computer_only(settings):
    app = create_app(settings, model=MockModel(), sender=SimulatorSender(), start_worker=False)
    local = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    with local:
        assert local.get("/api/session").json() == {"no_login": True}
        assert local.get("/api/overview").status_code == 200
        # Through the Cloudflare tunnel (same loopback address, public host + proxy headers).
        tunnel = {"host": "abc.trycloudflare.com", "cf-connecting-ip": "203.0.113.9"}
        assert local.get("/api/overview", headers=tunnel).status_code == 401
        assert local.get("/api/session", headers=tunnel).json() == {"no_login": False}
        assert local.get("/api/overview", headers={"cf-ray": "x"}).status_code == 401
        # Another website open in the browser, or DNS rebinding, gets no free pass.
        cross = {"origin": "https://evil.example", "sec-fetch-site": "cross-site"}
        assert local.post("/api/workspace", json={}, headers=cross).status_code == 401
        assert local.get("/api/overview", headers={"host": "evil.example:8000"}).status_code == 401
    other = TestClient(app, base_url="http://127.0.0.1:8000", client=("192.168.1.20", 50000))
    with other:
        assert other.get("/api/overview").status_code == 401
    settings.dashboard_local_no_login = False
    app = create_app(settings, model=MockModel(), sender=SimulatorSender(), start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)) as c:
        assert c.get("/api/overview").status_code == 401


async def test_visit_hours_setting_and_reschedule_api(ws):
    h, client = ws
    w = client.get("/api/workspace").json()
    assert w["visit_hours"] == {"open": "09:00", "close": "18:00", "text": "9 AM to 6 PM"}
    assert w["visit_auto_confirm"] is True
    bad = client.post("/api/workspace", json={"visit_open": "19:00", "visit_close": "10:00"})
    assert bad.status_code == 422
    assert client.post("/api/workspace", json={"visit_open": "8:00"}).status_code == 422
    ok = client.post(
        "/api/workspace",
        json={"visit_open": "10:00", "visit_close": "19:30", "visit_auto_confirm": False},
    )
    assert ok.status_code == 200
    w = client.get("/api/workspace").json()
    assert w["visit_hours"]["text"] == "10 AM to 7:30 PM" and w["visit_auto_confirm"] is False
    assert w["mask_business_names"] is True  # untouched by the hours update

    cid = await chat(h, "Please schedule a discussion with your team", sender="sim-rs")
    assert (
        client.post(
            "/api/bookings/999/reschedule", json={"date": "2027-01-05", "time": "11:00"}
        ).status_code
        == 404
    )
    r = client.post(f"/api/bookings/{cid}/reschedule", json={"date": "2027-01-05", "time": "11:00"})
    assert r.json()["preferred_time"] == "Tue 5 Jan at 11 AM"
    row = next(b for b in client.get("/api/bookings").json() if b["contact_id"] == cid)
    assert row["booking_state"] == "confirmed" and row["visit_date"] == "2027-01-05"
    assert (
        client.post(f"/api/crm/contacts/{cid}", json={"booking_state": "cancelled"}).status_code
        == 200
    )
    row = next(b for b in client.get("/api/bookings").json() if b["contact_id"] == cid)
    assert row["booking_state"] == "cancelled"
