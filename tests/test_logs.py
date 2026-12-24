"""Backend logs: useful for finding faults, and free of customer data and secrets."""

import logging

import httpx
import pytest

from app import logs
from app.logs import logger, where
from app.whatsapp import WhatsAppSender
from tests.test_diamonds import live_sender
from tests.test_domains import say
from tests.test_jewellery_pack import restore_default_pack, shop  # noqa: F401


@pytest.fixture
def lines():
    out = []
    sink = logger.add(out.append, format=logs.FORMAT, level="DEBUG", diagnose=False)
    yield out
    logger.remove(sink)


async def test_a_chat_can_be_followed_without_its_content(shop, lines):  # noqa: F811
    await say(shop, "My name is Meera, oval ring under 2 lakh", "sim-9876543210")
    await say(shop, "Is the price flexible", "sim-9876543210")
    await say(shop, "hello?", "sim-9876543210")
    text = "".join(lines)
    for step in (
        "Message received: text, 40 characters",
        "Reply queued",
        "AI answered in",
        "Reply ready",
        "Reply sent in",
        "Photo sent in",
        "Price talk: handed to the team",
        "No automatic reply: the team has this chat",
    ):
        assert step in text, step
    assert "chat 1 " in text
    for private in ("Meera", "oval ring", "flexible", "9876543210"):
        assert private not in text, private


def test_numbers_and_secrets_are_removed_even_by_mistake(lines, monkeypatch):
    monkeypatch.setattr(logs, "_secrets", ["very-secret-token"])
    logger.error("to {} with {}", "919876543210", "very-secret-token")
    assert "[number]" in lines[0] and "[secret]" in lines[0]
    assert "919876543210" not in lines[0] and "very-secret-token" not in lines[0]


def test_errors_give_the_place_but_not_the_text():
    try:
        httpx.URL(123)  # raised inside a library, called from here
    except TypeError as exc:
        assert where(exc).startswith("TypeError at ")
    try:
        raise ValueError("customer said: call 919876543210")
    except ValueError as exc:
        assert "test_logs.py" in where(exc) and "customer" not in where(exc)


def test_library_logs_are_forwarded(lines):
    handler = logs._Forward()
    record = logging.LogRecord("uvicorn.error", logging.INFO, "x", 1, "Up {on} %s", ("8000",), None)
    handler.emit(record)
    assert "Up {on} 8000 (uvicorn.error)" in lines[0]


async def test_refused_message_explains_what_to_do(tmp_path, lines):
    def expired(request):
        return httpx.Response(401, json={"error": {"code": 190, "message": "private detail"}})

    sender: WhatsAppSender = live_sender(expired, tmp_path)
    result = await sender.send_text("919876543210", "secret words", "o")
    await sender.close()
    text = "".join(lines)
    assert result.error == "provider_http_401"
    assert "token expired" in text and "private detail" not in text and "secret words" not in text


async def test_crash_in_a_job_is_logged_with_its_place(shop, lines):  # noqa: F811
    def broken(job):
        raise KeyError("Meera")

    shop.store.context = broken
    await say(shop, "hi", "sim-x")
    text = "".join(lines)
    assert "failed, the customer got no reply: KeyError at" in text and "Meera" not in text


def test_server_setup_forwards_uvicorn_but_not_its_access_log(settings, capsys):
    root, access = logging.getLogger(), logging.getLogger("uvicorn.access")
    before = root.handlers[:], root.level
    try:
        assert logs.setup(settings.model_copy(update={"log_to_file": False})) is None
        logging.getLogger("uvicorn.error").info("server up")
        access.info("GET /webhook?hub.verify_token=abc")
        shown = capsys.readouterr().err
        assert "server up" in shown and "verify_token" not in shown
    finally:
        root.handlers[:], access.disabled = before[0], False
        root.setLevel(before[1])
        logs._secrets.clear()
        logger.remove()
        logs._console("WARNING")
