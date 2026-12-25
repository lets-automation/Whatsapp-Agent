"""A reset or a new day starts a new enquiry: an old budget must not limit it."""

import json

import pytest

from app import policy
from app.models import Decision, Requirement
from tests.test_domains import Scripted, last_all
from tests.test_jewellery_pack import restore_default_pack, shop  # noqa: F401

LOW = "Show me a diamond ring under 10,000"


def need(shop, key, value, evidence):  # noqa: F811
    mid = shop.store.one("SELECT MAX(id) id FROM messages WHERE direction='incoming'")["id"]
    return Requirement(key=key, value=value, evidence=evidence, message_id=mid)


async def ask(shop, text, budget=False):  # noqa: F811
    shop.incoming(text, "sim-f")
    needs = [need(shop, "piece", "ring", "ring")]
    if budget:
        needs.append(need(shop, "budget", "under 10000", "under 10,000"))
    shop.worker.model = Scripted(
        Decision(action="show_items", item_ids=["R101", "R102", "R201"], requirements=needs)
    )
    await shop.drain()
    return last_all(shop)


def saved(shop):  # noqa: F811
    return set(json.loads(shop.store.one("SELECT requirement FROM enquiries")["requirement"]))


@pytest.mark.parametrize("fresh", ["reset", "next day"])
async def test_old_budget_is_forgotten_in_a_new_chat(shop, fresh):  # noqa: F811
    await ask(shop, LOW, budget=True)
    assert saved(shop) == {"piece", "budget"}
    if fresh == "reset":
        shop.store.control(1, "reset")
    else:
        with shop.store.transaction() as con:
            con.execute("UPDATE sessions SET expires_at=1")
    reply = await ask(shop, "Show me the list of rings")
    assert reply.count("₹") == 5 and "budget" not in reply
    assert saved(shop) == {"piece"}


async def test_list_over_budget_shows_the_lowest_prices(shop):  # noqa: F811
    await ask(shop, LOW, budget=True)
    reply = await ask(shop, "Show me the list of rings")
    assert policy.copy("items_over_budget", "en") in reply
    assert all(i in reply for i in ("R401", "R201", "R403")) and reply.count("₹") == 3
    assert saved(shop) == {"piece", "budget"}


async def test_empty_ai_answer_is_asked_again(shop):  # noqa: F811
    shop.worker.model = model = Scripted(Decision(), Decision(reply="Ring or necklace today?"))
    shop.incoming("Hello", "sim-f")
    await shop.drain()
    assert last_all(shop).endswith("Ring or necklace today?")
    assert model.calls == 2


@pytest.mark.parametrize("text,key", [("Hello!", "greeting"), ("Do you sell watches", "unknown")])
async def test_empty_twice_uses_trusted_wording(shop, text, key):  # noqa: F811
    shop.worker.model = Scripted(Decision(), Decision())
    shop.incoming(text, "sim-f")
    await shop.drain()
    assert last_all(shop).endswith(policy.copy(key, "en"))


@pytest.mark.parametrize("text", ["Hi", "hiii", "Hello ji", "Good morning", "નમસ્તે", "kem cho?"])
def test_greetings(text):
    assert policy.is_greeting(text)
    assert not policy.is_greeting(text + " show rings")


@pytest.mark.parametrize("text", ["Ring", "rings", "show me necklace"])
async def test_empty_ai_answer_still_shows_what_was_named(shop, text):  # noqa: F811
    shop.worker.model = Scripted(Decision(), Decision())
    shop.incoming(text, "sim-f")
    await shop.drain()
    reply = last_all(shop)
    assert reply.count("₹") == 3 and policy.copy("unknown", "en") not in reply
    assert ("Necklace*" in reply) == ("necklace" in text)
