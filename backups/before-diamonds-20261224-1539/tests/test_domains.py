"""Business domains: matching, requirements, handover, reports, switching and booking safety."""

import datetime as dt
import json
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from app import booking, enquiries, policy, workspace
from app.config import ROOT
from app.domain import load_items
from app.knowledge import Knowledge
from app.llm import MockModel, StructuredModel
from app.main import create_app
from app.models import Decision, Requirement
from app.policy import safe_model_reply
from app.whatsapp import SimulatorSender
from tests.test_booking_flow import CONFIRMED, Scripted, booked, last, say, shop  # noqa: F401

PACK = ROOT / "knowledge-jewellery"


@pytest.fixture(autouse=True)
def restore_default_pack():
    yield
    Knowledge(ROOT / "knowledge")


# ------------------------------------------------------------------ jewellery content
def test_jewellery_catalogue_is_rings_and_necklaces_within_approved_ranges():
    k = Knowledge(PACK)
    assert {i.category for i in k.items} == {"Ring", "Necklace"} and len(k.items) >= 20
    groups = {"R1": 0, "R2": 1, "R3": 2, "R4": 3, "N1": 4, "N2": 4, "N3": 5, "N4": 6}
    for item in k.items:
        price = k.prices[groups[item.id[:2]]]
        assert price.minimum <= item.price <= price.maximum, item.id
    assert set(k.domain.card_fields) <= {a for i in k.items for a in i.attributes}


# ------------------------------------------------------------------ matching
async def test_model_items_are_rendered_from_the_catalogue(shop):  # noqa: F811
    shop.worker.model = Scripted(
        Decision(action="show_items", item_ids=["r102", "FAKE", "R102"], reply="Only ₹99 today!")
    )
    cid = await say(shop, "oval ring please")
    text = shop.sender.sent[-1][1]
    assert "*Oval Solitaire Ring* (R102)" in text and "₹1,65,000 · In stock" in text
    assert "₹99" not in text and "FAKE" not in text and text.count("(R102)") == 1
    k = shop.worker.knowledge
    assert enquiries.one(shop.store, cid, k)["shown"] == ["Oval Solitaire Ring (R102)"]


async def test_requirement_needs_real_evidence_and_known_fields(shop):  # noqa: F811
    cid = shop.incoming("I want an oval ring", "sim-r")
    mid = shop.store.one("SELECT id FROM messages")["id"]

    def need(key, value, evidence):
        return Requirement(key=key, value=value, evidence=evidence, message_id=mid)

    shop.worker.model = Scripted(
        Decision(
            reply="Lovely choice.",
            requirements=[
                need("shape", "oval", "oval ring"),
                need("budget", "2 lakh", "2 lakh"),
                need("ward", "x", "oval"),
            ],
        )
    )
    await shop.drain()
    wants = enquiries.one(shop.store, cid, shop.worker.knowledge)["wants"]
    assert wants == [{"key": "shape", "label": "Diamond shape", "value": "oval"}]


async def test_offline_assistant_respects_budget(shop):  # noqa: F811
    await say(shop, "oval ring under 1 lakh")
    assert "R201" in last_all(shop) and "R102" not in last_all(shop)


def last_all(h):
    return h.sender.sent[-1][1]


def test_model_prompt_has_catalogue_requirements_and_hides_prices_when_told():
    k = Knowledge(PACK)
    history = [{"id": 1, "direction": "incoming", "message_type": "text", "text": "oval"}]
    prompt = StructuredModel.prompt
    data = json.loads(prompt(None, history, {"requirement": {"shape": "oval"}}, "en", k))
    assert data["saved_requirement"] == {"shape": "oval"} and "shape" in data["requirement_fields"]
    assert len(data["catalogue"]) == len(k.items) and data["catalogue"][0]["price_inr"]
    k.domain.price_rule = "hidden"
    assert "price_inr" not in prompt(None, history, {}, "en", k)
    assert k.item_price(k.items[0]) == "Price on request"
    k.domain.price_rule = "range"
    assert k.item_price(k.items[0]) == "₹70,200 – ₹85,800"


def test_catalogue_file_errors_are_clear(tmp_path):
    for text, problem in [
        ("name\nx\n", "id and name"),
        ("id,name\n1,a\n1,b\n", "line 3"),
        ("id,name,price\n1,a,cheap\n", "price must be a number"),
        ("id,name,photo\n1,a,http://x\n", "https"),
    ]:
        (tmp_path / "catalogue.csv").write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match=problem):
            load_items(tmp_path)


# ------------------------------------------------------------------ handover
@pytest.mark.parametrize(
    "text",
    [
        "Can you give me a discount?",
        "what's your last price",
        "thoda kam karo",
        "कुछ कम करो",
        "I want to buy this",
    ],
)
async def test_negotiation_hands_over_once_with_summary(shop, text):  # noqa: F811
    cid = await say(shop, "oval ring under 2 lakh", "sim-n")
    await say(shop, text, "sim-n")
    assert "store consultant" in last(shop) or "कंसल्टेंट" in last(shop)
    assert shop.store.detail(cid)["contact"]["state"] == "human"
    summary = enquiries.one(shop.store, cid, shop.worker.knowledge)["summary"]
    assert "Diamond shape: oval" in summary and text in summary and "Shown: " in summary
    sent = len(shop.sender.sent)
    await say(shop, "hello?", "sim-n")
    assert len(shop.sender.sent) == sent  # the team owns the chat now


async def test_ai_handover_tells_the_customer(shop):  # noqa: F811
    shop.worker.model = Scripted(Decision(action="handoff"))
    cid = await say(shop, "I am unhappy with my ring", "sim-u")
    assert "store consultant will take it from here" in last_all(shop)
    assert shop.store.detail(cid)["contact"]["state"] == "human"


# ------------------------------------------------------------------ booking safety
@pytest.mark.parametrize(
    "text", ["Cancel my appointment tomorrow at 3 pm", "Don't book a visit tomorrow at 3 pm"]
)
async def test_cancel_or_refusal_never_books(shop, text):  # noqa: F811
    cid = await say(shop, text)
    assert "Confirmed" not in last(shop)
    assert booking.state(shop.store, cid)["state"] == "none"


@pytest.mark.parametrize(
    "text", ["Please cancel my visit", "I want to cancel my visit tomorrow", "cancel"]
)
async def test_customer_can_cancel_then_rebook(shop, text):  # noqa: F811
    cid = await say(shop, "Book a store visit tomorrow at 2 pm")
    await say(shop, text)
    assert last(shop).startswith("Your visit is cancelled.")
    assert booked(shop, cid)["booking_state"] == "cancelled"
    await say(shop, "I want to visit the store")
    row = booked(shop, cid)
    assert row["booking_state"] == "requested" and row["visit_date"] is None


@pytest.mark.parametrize(
    "text",
    [
        "My flight lands tomorrow at 5 pm",
        "tomorrow is my wife's birthday",
        "how do I cancel my visit?",
    ],
)
async def test_other_messages_leave_a_confirmed_visit_alone(shop, text):  # noqa: F811
    cid = await say(shop, "Book a store visit tomorrow at 2 pm")
    shop.worker.model = Scripted(Decision(reply="Happy to help."))
    await say(shop, text)
    assert last(shop) == "Happy to help."
    row = booked(shop, cid)
    assert row["booking_state"] == "confirmed" and row["visit_time"] == "14:00"


async def test_cannot_come_asks_and_new_time_moves_the_visit(shop):  # noqa: F811
    cid = await say(shop, "Book a store visit tomorrow at 2 pm")
    await say(shop, "I can't come tomorrow")
    assert "another day and time" in last(shop) and booked(shop, cid)["visit_time"] == "14:00"
    await say(shop, "I can't come at 2 pm, 4 pm tomorrow please")
    assert last(shop) == CONFIRMED + "tomorrow at 4 PM. See you then!"


async def test_taken_time_offers_free_ones(shop):  # noqa: F811
    await say(shop, "Book a store visit tomorrow at 2 pm", "sim-1")
    cid = await say(shop, "Book a store visit tomorrow at 2 pm", "sim-2")
    assert last(shop) == (
        "Sorry, 2 PM is already taken. Tomorrow these times are free: 1 PM, 1:30 PM, 2:30 PM."
        " Which one suits you?"
    )
    assert booked(shop, cid)["booking_state"] == "requested"
    await say(shop, "2:30", "sim-2")
    assert last(shop) == CONFIRMED + "tomorrow at 2:30 PM. See you then!"
    workspace.set_setting(shop.store, "visit_capacity", "0")
    await say(shop, "Book a store visit tomorrow at 2 pm", "sim-3")
    assert last(shop).startswith(CONFIRMED)


async def test_past_visit_is_not_reported_as_upcoming(shop):  # noqa: F811
    await say(shop, "Book a store visit tomorrow at 2 pm")
    old = (dt.date.today() - dt.timedelta(days=9)).isoformat()
    with shop.store.transaction() as con:
        con.execute("UPDATE booking_slots SET visit_date=?", (old,))
    await say(shop, "is my visit confirmed?")
    assert "has passed" in last(shop)


def test_hindi_collection_is_not_tomorrow():
    today = dt.date(2026, 12, 14)
    assert booking._day("ब्राइडल कलेक्शन दिखाइए", today) == (None, None)
    assert booking._day("मैं कल आऊँगा", today)[0] == "tomorrow"
    assert booking._day("આવતીકાલે આવીશ", today)[0] == "tomorrow"
    assert booking._day("ગઈકાલે", today) == (None, None)


async def test_yes_after_catalogue_starts_a_visit_and_budget_is_kept(shop):  # noqa: F811
    cid = await say(shop, "oval ring")
    await say(shop, "yes please")
    assert "Which day would you like to visit?" in last(shop)
    await say(shop, "tomorrow at 4 pm, budget 2 lakh")
    assert last(shop).startswith(CONFIRMED)
    assert shop.store.detail(cid)["lead"]["budget"] == "2 lakh"


@pytest.mark.parametrize(
    "text",
    [
        "Can I come tomorrow to see rings?",
        "Can I see the pieces in person?",
        "mujhe showroom aana hai",
    ],
)
def test_more_visit_requests_are_understood(text):
    assert policy.asks_meeting(text)


def test_filter_allows_lab_created_but_not_claims():
    ok = "Lab-created diamonds are created in a controlled setting."
    assert safe_model_reply(ok, "en", [], 1200) == ok
    for bad in (
        "We've sent your details",
        "Your request was sent",
        "I have created an order",
        "Saved!",
    ):
        assert safe_model_reply(bad, "en", [], 1200) != bad


async def test_team_can_read_messages_after_the_session_ends(shop):  # noqa: F811
    cid = await say(shop, "Hi")
    shop.incoming("HUMAN", "sim-riya")
    with shop.store.transaction() as con:
        con.execute("UPDATE sessions SET expires_at=?", (time.time() - 1,))
    shop.incoming("I want the oval ring", "sim-riya")
    assert shop.store.detail(cid)["messages"][-1]["text"] == "I want the oval ring"


# ------------------------------------------------------------------ reports
async def test_report_and_missed_sales(shop):  # noqa: F811
    k = shop.worker.knowledge
    a = await say(shop, "oval ring under 2 lakh", "sim-a")
    b = await say(shop, "oval necklace", "sim-b")
    c = await say(shop, "Book a store visit tomorrow at 2 pm", "sim-c")
    workspace.update_crm(shop.store, b, workspace.CrmInput(status="won"))
    speed = workspace.analytics(shop.store, 7)["reply_time"]
    r = enquiries.report(shop.store, k, 7, speed, quiet_hours=0)
    assert r["totals"]["enquiries"] == 3 and r["totals"]["won"] == 1
    shapes = next(x for x in r["asked"] if x["label"] == "Diamond shape")
    assert shapes["values"] == [{"value": "oval", "count": 2}]
    assert [m["contact_id"] for m in r["missed"]] == [a]  # b bought, c has a visit coming
    assert "NPJ Jewels" in r["missed"][0]["message"] and "Oval" in r["missed"][0]["message"]
    assert "Most asked diamond shape: oval (2)" in r["text"]
    assert enquiries.missed(shop.store, k, 24) == []
    today = dt.date.today().isoformat()
    enquiries.update(shop.store, a, k.directory.name, "Price too high", today)
    row = enquiries.missed(shop.store, k, 0)[0]
    assert row["reason"] == "Price too high" and row["reason_known"] and row["due"]
    assert c


# ------------------------------------------------------------------ another domain, no new code
@pytest.fixture
def hospital(tmp_path, monkeypatch):
    root = tmp_path / "root"
    shutil.copytree(PACK, root / "knowledge-jewellery")
    h = root / "knowledge-hospital"
    h.mkdir()
    manifest = json.loads((PACK / "manifest.json").read_text(encoding="utf-8"))
    manifest |= {"company_name": "Test Hospital", "pack_label": "Hospital"}
    files = {
        "manifest.json": json.dumps(manifest),
        "domain.json": json.dumps(
            {
                "role": "A hospital",
                "fields": [{"key": "department", "label": "Department", "report": True}],
                "card_fields": ["department", "days"],
            }
        ),
        "catalogue.csv": "id,name,category,price,availability,department,days\n"
        "D1,Dr Test One,Doctor,800,Available,Cardiology,Mon-Fri\n",
        "pricing.json": "[]",
        **{f: "# Test\n" for f in ("company.md", "services.md", "faqs.md", "case-studies.md")},
    }
    for name, text in files.items():
        (h / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(workspace, "ROOT", root)
    return root


async def test_new_domain_folder_works_and_switching_starts_fresh(shop, hospital):  # noqa: F811
    app = create_app(shop.settings, model=MockModel(), sender=SimulatorSender(), start_worker=False)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + shop.settings.admin_token.get_secret_value()
        assert client.post("/api/packs/activate", json={"id": "knowledge-jewellery"}).json()["ok"]
        shop.worker.knowledge = app.state.knowledge
        cid = await say(shop, "oval ring, budget 2 lakh", "sim-x")
        await say(shop, "Book a store visit tomorrow at 2 pm, budget 2 lakh", "sim-x")
        assert client.get(f"/api/crm/contacts/{cid}").json()["enquiry"]["wants"]

        assert client.post("/api/packs/activate", json={"id": "knowledge-hospital"}).json()["ok"]
        shop.worker.knowledge = app.state.knowledge
        overview = client.get("/api/overview").json()
        assert overview["company"] == "Test Hospital"
        assert client.get(f"/api/crm/contacts/{cid}").json()["enquiry"] is None

        shop.worker.model = seen = MockModelSpy()
        await say(shop, "I need a cardiology doctor", "sim-x")
        text = last_all(shop)
        assert "Test Hospital" in text and "*Dr Test One* (D1)" in text and "₹800" in text
        assert "ring" not in json.dumps(seen.history).lower()
        assert "budget" not in seen.lead and seen.lead["requirement"] == {}
        await say(shop, "is my appointment booked?", "sim-x")
        assert "don't see" in last(shop)  # the jewellery visit belongs to the other domain
        report = client.get("/api/report?days=1&quiet_hours=0").json()
        assert report["totals"]["enquiries"] == 1
        assert report["asked"][0]["values"] == [{"value": "cardiology", "count": 1}]

        # Coming back keeps the jewellery enquiry; reloading the same pack changes nothing.
        client.post("/api/packs/activate", json={"id": "knowledge-jewellery"})
        assert client.get(f"/api/crm/contacts/{cid}").json()["enquiry"]["wants"]
        since = shop.store.domain_since()
        await say(shop, "Hi", "sim-x")
        client.post("/api/packs/activate", json={"id": "knowledge-jewellery"})
        assert shop.store.domain_since() == since
        assert (
            client.post(f"/api/enquiries/{cid}", json={"follow_up_on": "soon"}).status_code == 422
        )
        assert client.post("/api/enquiries/999", json={"lost_reason": "x"}).status_code == 404


class MockModelSpy(MockModel):
    async def generate(self, history, lead, language, knowledge):
        self.history, self.lead = history, lead
        return await super().generate(history, lead, language, knowledge)


# ------------------------------------------------------------------ found with the real AI
def test_picks_are_held_to_the_stated_need():
    k = Knowledge(PACK)

    def fit(ids, **needs):
        items, exact = k.fit(k.find_items(ids), needs)
        return [i.id for i in items], exact

    assert fit(["N401", "N403"], piece="necklace", budget="5 lakh") == (["N403"], True)
    assert fit(["R201", "R102", "R202"], piece="ring", shape="oval") == (["R201", "R102"], True)
    # Nothing oval in rose gold: the ring stays, but it is presented as the closest match.
    assert fit(["R301", "N102"], piece="ring", shape="oval") == (["R301"], False)
    assert fit(["R104"], budget="under 1 lakh") == ([], True)
    assert fit(["R101", "N101"], style="something elegant") == (["R101", "N101"], True)


@pytest.mark.parametrize(
    "text,amount",
    [
        ("under 2 lakh", 200000),
        ("80000", 80000),
        ("₹1,50,000", 150000),
        ("50k to 1 lakh", 100000),
        ("1.5 लाख", 150000),
        ("not sure", None),
    ],
)
def test_budget_amounts(text, amount):
    assert policy.amount_in(text) == amount


async def test_nothing_in_budget_general_price_and_language(shop):  # noqa: F811
    shop.incoming("ring 20 hajar sudhi", "sim-g")
    mid = shop.store.one("SELECT id FROM messages")["id"]
    need = Requirement(key="budget", value="20000", evidence="20 hajar", message_id=mid)
    shop.worker.model = Scripted(
        Decision(action="show_items", item_ids=["R101"], requirements=[need], language="gu"),
        Decision(action="quote", price_id="pendant-necklace", language="en"),
        Decision(action="quote", price_id="pendant-necklace", language="en"),
    )
    await shop.drain()
    assert last(shop) == policy.copy("items_none", "gu")
    await say(shop, "What are your prices?", "sim-g")
    assert "Natural solitaire ring" in last_all(shop) and "Bridal necklace set" in last_all(shop)
    await say(shop, "price of a pendant?", "sim-g")
    assert last_all(shop).startswith("Diamond pendant necklace")


@pytest.mark.parametrize(
    "text,name",
    [
        ("My name is Meera, can I come tomorrow at 3 pm?", "Meera"),
        ("my name is meera can I come tomorrow", "meera"),
        ("My name is Meera Shah and I need a ring", "Meera Shah"),
        ("मेरा नाम मीरा है, कल आ सकती हूँ?", "मीरा"),
        ("I am coming tomorrow at 3 pm", None),
    ],
)
def test_stated_name(text, name):
    assert policy.stated_name(text) == name


async def test_name_given_while_booking_is_saved(shop):  # noqa: F811
    await say(shop, "My name is Meera, can I come tomorrow at 3 pm?", "sim-m")
    assert shop.store.one("SELECT name FROM leads")["name"] == "Meera"


def test_natural_or_lab_grown_is_enforced():
    k = Knowledge(PACK)
    items, exact = k.fit(k.find_items(["R201", "R102"]), {"diamond_type": "lab-grown"})
    assert [i.id for i in items] == ["R201"] and exact


async def test_moving_to_another_piece_drops_the_old_details(shop):  # noqa: F811
    def need(key, value, mid):
        return Requirement(key=key, value=value, evidence=value, message_id=mid)

    shop.incoming("oval ring under 2 lakh", "sim-k")
    first = shop.store.one("SELECT MAX(id) id FROM messages")["id"]
    old = [need("piece", "ring", first), need("shape", "oval", first)]
    budget = need("budget", "under 2 lakh", first)
    shop.worker.model = Scripted(
        Decision(action="show_items", item_ids=["R102"], requirements=[*old, budget])
    )
    await shop.drain()
    shop.incoming("show me a necklace", "sim-k")
    second = shop.store.one("SELECT MAX(id) id FROM messages")["id"]
    now = need("piece", "necklace", second)
    shop.worker.model = Scripted(
        # The model repeats the old ring details; they must not come back, now or later.
        Decision(action="show_items", item_ids=["N101", "N103"], requirements=[*old[1:], now]),
        Decision(reply="Happy to help.", requirements=old),
    )
    await shop.drain()
    assert "N101" in last_all(shop) and "N103" in last_all(shop)
    await say(shop, "nice", "sim-k")
    saved = shop.store.requirement(1, shop.worker.pack)
    assert {k: v["value"] for k, v in saved.items()} == {
        "piece": "necklace",
        "budget": "under 2 lakh",
    }
