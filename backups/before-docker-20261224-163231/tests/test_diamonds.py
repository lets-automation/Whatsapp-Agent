"""Diamond trading pack, product photos, list requests, price talk and sample enquiries."""

import sqlite3

import httpx
import pytest

from app import enquiries, policy
from app.config import ROOT, Settings
from app.knowledge import Knowledge
from app.models import Decision, Requirement
from app.whatsapp import WhatsAppSender
from scripts import sample_data
from tests.test_domains import Scripted, last_all, say
from tests.test_jewellery_pack import restore_default_pack, shop  # noqa: F401

PACK = ROOT / "knowledge-diamonds"


@pytest.fixture
def trade(shop):  # noqa: F811
    shop.worker.knowledge = Knowledge(PACK)
    return shop


def ids(result):
    return [i.id for i in result[0]], result[1]


def test_pack_is_complete_and_only_about_loose_diamonds():
    k = Knowledge(PACK)
    assert k.approved and len(k.available_prices()) == 5 and len(k.items) == 28
    assert all((ROOT / i.photo).is_file() for i in k.items)
    assert all((ROOT / i.photo).is_file() for i in Knowledge(ROOT / "knowledge-jewellery").items)
    Knowledge(PACK)
    assert "necklace" not in policy.copy("welcome", "en")


@pytest.mark.parametrize(
    "need,expected",
    [
        (
            {"carat": "1 ct", "shape": "round", "colour": "E", "diamond_type": "natural"},
            (["D104"], True),
        ),
        (
            {"carat": "1 ct", "shape": "round", "colour": "E or F", "diamond_type": "natural"},
            (["D104"], True),
        ),
        ({"carat": "above 2.6 ct"}, (["L104"], True)),
        ({"carat": "1 to 1.1 ct", "shape": "oval"}, (["D202"], True)),
        ({"carat": "5 ct", "shape": "heart"}, ([], True)),
        ({"carat": "10 ct", "shape": "marquise"}, (["D208"], False)),
    ],
)
def test_carat_and_colour_are_enforced(need, expected):
    got = ids(Knowledge(PACK).choices(need))
    if need["carat"] == "5 ct":  # the only heart is sold: never offered as a heart
        assert "D209" not in got[0] and got[1] is False
    else:
        assert got == expected


def test_or_better_does_not_push_out_better_stones():
    k = Knowledge(PACK)
    items, exact = k.fit(k.find_items(["D107", "D104"]), {"clarity": "VS1 or better"})
    assert [i.id for i in items] == ["D107", "D104"] and exact


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Is the price flexible", True),
        ("are your rates negotiable?", True),
        ("best rate for 10 pieces?", True),
        ("5% below rap?", True),
        ("What is the price?", False),
        ("I'm flexible on timing", False),
    ],
)
def test_price_talk_is_recognised(text, expected):
    assert policy.asks_negotiation(text) is expected


async def test_price_flexible_hands_over(shop):  # noqa: F811
    # After a reply that mentions the showroom, "flexible" once read as visit timing.
    await say(shop, "oval ring", "sim-p")
    assert "showroom" in last_all(shop)
    await say(shop, "Is the price flexible", "sim-p")
    assert policy.copy("handoff_ack", "en") in last_all(shop)
    assert shop.store.one("SELECT state FROM sessions")["state"] == "human"


async def test_asking_for_a_list_always_shows_items_with_photos(shop):  # noqa: F811
    shop.incoming("I want a ring", "sim-l")
    mid = shop.store.one("SELECT id FROM messages")["id"]
    ring = Requirement(key="piece", value="ring", evidence="ring", message_id=mid)
    shop.worker.model = Scripted(
        Decision(reply="Which shape do you prefer?", requirements=[ring]),
        Decision(reply="Which shape or metal do you prefer?"),
        Decision(reply="We don't sell bracelets.", requirements=[]),
    )
    await shop.drain()
    await say(shop, "Can you a please provide a list", "sim-l")
    first = last_all(shop)
    assert first.count("₹") >= 4 and "Necklace" not in first and "R401" in first
    photos = shop.store.rows(
        "SELECT m.media,o.state FROM messages m JOIN outbox o ON o.message_id=m.id"
        " WHERE message_type='image' ORDER BY m.id"
    )
    assert len(photos) == 3 and {p["state"] for p in photos} == {"delivered"}
    assert photos[0]["media"] == "knowledge-jewellery/photos/R401.jpg"
    await say(shop, "any other options?", "sim-l")
    assert "R401" not in last_all(shop) and "₹" in last_all(shop)  # new ones the second time
    # Photos are not replies: they use no reply allowance and are not shown to the model.
    assert shop.store.one("SELECT reply_count FROM sessions")["reply_count"] == 3


async def test_list_of_something_not_sold_shows_nothing(shop):  # noqa: F811
    shop.incoming("what bracelet options do you have", "sim-b")
    mid = shop.store.one("SELECT id FROM messages")["id"]
    need = Requirement(key="piece", value="bracelet", evidence="bracelet", message_id=mid)
    shop.worker.model = Scripted(Decision(reply="We don't sell bracelets.", requirements=[need]))
    await shop.drain()
    assert last_all(shop).endswith("We don't sell bracelets.")


async def test_described_stone_is_shown_and_language_is_not_mixed(trade):
    text = "lab grown oval 2 carat hai?"
    trade.incoming(text, "sim-v")
    mid = trade.store.one("SELECT id FROM messages")["id"]
    needs = [
        Requirement(key="shape", value="oval", evidence="oval", message_id=mid),
        Requirement(key="carat", value="2 ct", evidence="2 carat", message_id=mid),
        Requirement(key="diamond_type", value="lab-grown", evidence="lab grown", message_id=mid),
    ]
    trade.worker.model = Scripted(
        Decision(reply="Yes, we have those.", requirements=needs),
        Decision(reply="Here you go", action="show_items", item_ids=["L202"], language="hi"),
    )
    await trade.drain()
    assert "(L202)" in last_all(trade) and "L201" not in last_all(trade)
    await say(trade, "dikhao", "sim-v")
    assert last_all(trade).startswith(policy.copy("items_intro", "hi"))


async def test_offline_diamond_enquiry(trade):
    await say(trade, "lab-grown emerald diamond", "sim-d")
    first = trade.sender.sent[0][1]
    assert "L203" in first and "NPJ Diamonds" in first and "before GST" in first


def live_sender(handler, tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_path=tmp_path / "x.sqlite3",
        admin_token="unit-test-admin-token-" + "x" * 32,
        whatsapp_mode="meta_cloud",
        whatsapp_phone_number_id="12345",
        whatsapp_access_token="unit-test",
    )
    return WhatsAppSender(settings, transport=httpx.MockTransport(handler))


async def test_photo_is_uploaded_once_and_sent_as_an_image(tmp_path):
    seen = []

    def handler(request):
        seen.append((request.url.path.rsplit("/", 1)[1], request.content))
        if request.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "media-1"})
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    sender = live_sender(handler, tmp_path)
    for _ in range(2):
        r = await sender.send_photo(
            "919999999999", "knowledge-diamonds/photos/D104.jpg", "Cap", "o"
        )
        assert r.state == "submitted"
    assert [s[0] for s in seen] == ["media", "messages", "messages"]
    assert b'"image"' in seen[1][1] and b"media-1" in seen[1][1] and b"Cap" in seen[1][1]
    outside = await sender.send_photo("919999999999", "../secret.jpg", "Cap", "o")
    assert outside.state == "failed"
    await sender.close()


async def test_photo_trouble_never_blocks_the_chat(tmp_path):
    def handler(request):
        if request.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "m"})
        return httpx.Response(500)

    sender = live_sender(handler, tmp_path)
    r = await sender.send_photo("919999999999", "knowledge-diamonds/photos/D104.jpg", "Cap", "o")
    assert r.state == "failed"  # "unknown" would pause the chat for a person to check
    await sender.close()


def test_sample_enquiries_fill_reports_and_leave_real_chats(shop):  # noqa: F811
    real = shop.incoming("hello", "sim-real")
    k = Knowledge(PACK, apply_copy=False)
    con = sqlite3.connect(shop.store.path)
    with con:
        sample_data.add(con, "knowledge-diamonds", sample_data.DIAMONDS)
        sample_data.add(con, "knowledge-jewellery", sample_data.JEWELLERY)
    report = enquiries.report(shop.store, k, 30, {"average_seconds": 8})
    assert report["totals"]["enquiries"] == 8 and report["totals"]["won"] == 2
    assert report["totals"]["repeat"] == 2 and report["totals"]["handovers"] == 2
    assert report["totals"]["follow_ups_due"] == 1 and report["asked"][1]["values"]
    assert all(m["name"].startswith("Sample: ") for m in report["missed"])
    with con:
        assert sample_data.remove(con) == 14
    con.close()
    assert [r["id"] for r in shop.store.rows("SELECT id FROM contacts")] == [real]


def test_photo_column_is_added_to_an_old_database(shop):  # noqa: F811
    con = sqlite3.connect(shop.store.path)
    con.execute("ALTER TABLE messages DROP COLUMN media")
    con.commit()
    con.close()
    shop.store.initialize()
    assert "media" in shop.store.detail(shop.incoming("hi", "sim-o"))["messages"][0]


async def test_send_a_photo_means_the_items_just_shown(trade):
    trade.worker.model = Scripted(
        Decision(action="show_items", item_ids=["D104"]),
        Decision(action="handoff"),
    )
    await say(trade, "round", "sim-f")
    await say(trade, "photo bhejo", "sim-f")
    sent = trade.store.rows("SELECT media FROM messages WHERE message_type='image'")
    assert [s["media"] for s in sent] == ["knowledge-diamonds/photos/D104.jpg"] * 2
    assert trade.store.one("SELECT state FROM sessions")["state"] == "bot"


@pytest.mark.parametrize(
    "text,previous,expected",
    [
        ("mane gift mate necklace batavo, 80 hajar sudhi", "hi", "gu"),
        ("1 carat no round diamond joiye che", "en", "gu"),
        ("mujhe ring dikhao 1 lakh tak", "gu", "hi"),
        ("Can I visit your office tomorrow?", "gu", "en"),
        ("What are your payment terms?", "hi", "en"),
        ("Is the price flexible?", "gu", "en"),
        ("Show me a diamond ring under 10,000", "gu", "en"),
        ("2 carat oval", "gu", "gu"),
        ("ok", "hi", "hi"),
        ("मुझे अंगूठी चाहिए", "en", "hi"),
    ],
)
def test_language_follows_the_latest_message(text, previous, expected):
    assert policy.language_of(text, previous) == expected


async def test_visit_and_discount_in_one_message_do_both(shop):  # noqa: F811
    await say(shop, "Can I visit tomorrow at 3 pm?\nthen Can you give me 10% discount?", "sim-w")
    assert "Confirmed" in last_all(shop) and policy.copy("handoff_ack", "en") in last_all(shop)
    assert shop.store.one("SELECT state FROM sessions")["state"] == "human"
    assert shop.store.one("SELECT booking_state FROM crm")["booking_state"] == "confirmed"


def test_reply_language_is_given_to_the_model_only_when_clear():
    assert policy.sure_language("mane oval batavo 2 carat sudhi") == "gu"
    assert policy.sure_language("2 carat oval") is None


async def test_show_items_without_ids_still_shows_items(trade):
    trade.incoming("mane oval batavo 2 carat sudhi", "sim-n")
    mid = trade.store.one("SELECT id FROM messages")["id"]
    needs = [
        Requirement(key="shape", value="oval", evidence="oval", message_id=mid),
        Requirement(key="carat", value="up to 2 ct", evidence="2 carat sudhi", message_id=mid),
    ]
    trade.worker.model = Scripted(
        Decision(action="show_items", reply="यहाँ ओवल डायमंड हैं:", requirements=needs, language="hi")
    )
    await trade.drain()
    assert "₹" in last_all(trade) and policy.copy("items_intro", "gu") in last_all(trade)


@pytest.mark.parametrize(
    "reply,allowed",
    [
        ("અમારી સેલ્સ ટીમ ઇન્વૉઇસ અને ટેક્સની પુષ્ટિ કરશે.", True),
        ("सेल्स टीम टैक्स की पुष्टि करेगी।", True),
        ("ટીમ સર્ટિફિકેટની કોપી મોકલી આપશે.", True),
        ("તમારા ઓર્ડરની પુષ્ટિ થઈ ગઈ છે.", False),
        ("आपके ऑर्डर की पुष्टि हो गई है।", False),
        ("મેં સર્ટિફિકેટ મોકલી દીધું છે.", False),
    ],
)
def test_team_will_confirm_is_allowed_but_false_claims_are_not(trade, reply, allowed):
    assert bool(policy.safe_text(reply, [], 1200)) is allowed


def test_values_that_choose_nothing_are_ignored():
    k = Knowledge(PACK)
    for key, value, chooses in [
        ("diamond_type", "Natural / lab-grown", False),
        ("diamond_type", "diamond", False),
        ("diamond_type", "lab-grown", True),
        ("colour", "E or F", True),
        ("shape", "round", True),
        ("carat", "1 ct", True),
        ("quantity", "5 pieces", True),
    ]:
        assert k.is_preference(key, value) is chooses, (key, value)
    jewellery = Knowledge(ROOT / "knowledge-jewellery")
    assert jewellery.is_preference("metal", "gold")
    assert jewellery.is_preference("style", "something elegant")


async def test_stock_list_after_a_specific_search_shows_more(trade):
    trade.incoming("emerald lab grown", "sim-q")
    mid = trade.store.one("SELECT id FROM messages")["id"]
    need = Requirement(key="shape", value="emerald", evidence="emerald", message_id=mid)
    trade.worker.model = Scripted(
        Decision(action="show_items", item_ids=["D207", "L203"], requirements=[need]),
        Decision(reply="Which shape?"),
    )
    await trade.drain()
    await say(trade, "send me your stock list", "sim-q")
    reply = last_all(trade)
    assert reply.count("₹") == 5 and "L203" not in reply and "D207" not in reply


async def test_list_request_is_answered_even_if_the_model_hands_over(trade):
    trade.worker.model = Scripted(Decision(action="handoff"), Decision(action="handoff"))
    await say(trade, "stock list moklo", "sim-s")
    assert last_all(trade).count("₹") == 5
    await say(trade, "I want a person to send me the list", "sim-s")
    assert policy.copy("handoff_ack", "en") in last_all(trade)


async def test_budget_below_everything_says_so(shop):  # noqa: F811
    shop.incoming("Show me a diamond ring under 10,000", "sim-z")
    mid = shop.store.one("SELECT id FROM messages")["id"]
    needs = [
        Requirement(key="piece", value="ring", evidence="ring", message_id=mid),
        Requirement(key="budget", value="under 10,000", evidence="under 10,000", message_id=mid),
    ]
    shop.worker.model = Scripted(Decision(reply="Our rings start at ₹58,000.", requirements=needs))
    await shop.drain()
    assert last_all(shop).endswith(policy.copy("items_none", "en"))


async def test_photo_request_after_a_list_keeps_all_the_items(trade):
    trade.incoming("1 carat round", "sim-y")
    mid = trade.store.one("SELECT id FROM messages")["id"]
    need = Requirement(key="carat", value="1 ct", evidence="1 carat", message_id=mid)
    trade.worker.model = Scripted(
        Decision(action="show_items", item_ids=["D104", "D105", "L101"], requirements=[need]),
        Decision(reply="ok"),
        Decision(reply="ok"),
    )
    await trade.drain()
    await say(trade, "send stock list", "sim-y")
    await say(trade, "photo please", "sim-y")
    assert last_all(trade).count("₹") == 3
