"""The diamond-jewellery demo pack: browsing, prices, store visits and handover (offline)."""

import pytest

from app import policy
from app.config import ROOT, Settings
from app.knowledge import Knowledge
from app.models import Decision, ModelResult
from app.policy import asks_meeting, copy, safe_model_reply
from tests.conftest import Harness

PACK = ROOT / "knowledge-jewellery"


@pytest.fixture(autouse=True)
def restore_default_pack():
    yield
    Knowledge(ROOT / "knowledge")  # reset brand/copy for the rest of the suite


@pytest.fixture
def shop(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_path=tmp_path / "shop.sqlite3",
        admin_token="unit-test-admin-token-" + "x" * 32,
        whatsapp_mode="simulator",
        llm_provider="mock",
        bot_default_enabled=True,
        knowledge_dir=PACK,
        system_prompt_path=ROOT / "prompts/jewellery-system.txt",
    )
    h = Harness(settings)
    h.worker.knowledge = Knowledge(PACK)
    return h


def test_pack_loads_approved_with_prices():
    k = Knowledge(PACK)
    assert k.approved and len(k.available_prices()) == 7
    assert policy.BRAND == k.manifest["company_name"]
    assert "Lets Automation" not in copy("welcome", "en") + copy("auto_intro", "gu")


def test_default_pack_wording_is_unchanged():
    Knowledge(ROOT / "knowledge")
    assert copy("auto_intro", "en").startswith("I'm Lets Automation's AI assistant.")
    assert "18K" not in safe_model_reply("Try 18K gold", "en", [], 1200)


@pytest.mark.parametrize(
    "text",
    [
        "Can I book a store visit on Saturday?",
        "I'd like to visit your showroom this weekend",
        "Please schedule an appointment for me",
        "I want to come to the store tomorrow",
        "मैं शोरूम आना चाहता हूँ",
        "હું શોરૂમ આવવું છે",
    ],
)
def test_store_visit_requests_are_detected(text):
    assert asks_meeting(text)


@pytest.mark.parametrize(
    "text", ["Have you ever visited Antwerp?", "How do I book a visit?", "Do not book a visit"]
)
def test_non_requests_are_not_visits(text):
    assert not asks_meeting(text)


@pytest.mark.parametrize(
    "text",
    ["Our solitaires come in 18K white gold with a 0.50 ct round diamond and 4 prongs."],
)
def test_product_specs_pass(text):
    Knowledge(PACK)
    assert safe_model_reply(text, "en", [], 1200) == text


@pytest.mark.parametrize(
    "text",
    [
        "It starts at 45,000",
        "Around 65000 only",
        "about 2 lakh",
        "1.5L for this",
        "₹999",
        "10% off",
    ],
)
def test_invented_prices_still_blocked(text):
    Knowledge(PACK)
    assert safe_model_reply(text, "en", [], 1200) != text


async def test_browse_price_visit_and_handover_flow(shop):
    cid = shop.incoming("Hi", sender="sim-priya")
    await shop.drain()
    first = shop.sender.sent[-1][1]
    assert "NPJ Jewels" in first and "HUMAN" in first

    shop.incoming("What do engagement rings cost?", sender="sim-priya")
    await shop.drain()
    prices = shop.sender.sent[-1][1]
    assert "Natural solitaire engagement ring" in prices and "₹65,000 – ₹4,50,000" in prices
    assert "gold rate" in prices

    class PickRing:
        async def generate(self, *a):
            return ModelResult(Decision(action="quote", price_id="solitaire-ring"))

        async def close(self):
            pass

    mock, shop.worker.model = shop.worker.model, PickRing()
    shop.incoming("price of a solitaire ring?", sender="sim-priya")
    await shop.drain()
    shop.worker.model = mock
    one = shop.sender.sent[-1][1]
    assert one.startswith("Natural solitaire engagement ring") and "IGI/GIA" in one

    shop.incoming("I'd like to visit your showroom on Saturday, budget 2 lakh", sender="sim-priya")
    await shop.drain()
    assert "we're open 9 AM to 6 PM. What time suits you?" in shop.sender.sent[-1][1]
    lead = shop.store.one("SELECT next_step FROM leads WHERE contact_id=?", (cid,))
    assert lead["next_step"] == "Showroom visit requested"

    sent_before = len(shop.sender.sent)
    shop.incoming("HUMAN", sender="sim-priya")
    await shop.drain()
    state = shop.store.detail(cid)["contact"]["state"]
    assert state == "human" and len(shop.sender.sent) == sent_before
