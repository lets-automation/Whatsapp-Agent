"""Docker: private files stay out, the dashboard rule holds, chats are carried over."""

import sqlite3
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import ROOT
from app.llm import MockModel
from app.whatsapp import SimulatorSender
from scripts import keep_connected
from scripts.connect_meta import SetupError
from scripts.import_chats import copy


def test_gateway_is_read_from_the_route_table(tmp_path):
    routes = tmp_path / "route"
    head = "Iface\tDestination\tGateway\tFlags\n"
    routes.write_text(head + "eth0\t000012AC\t00000000\t1\neth0\t00000000\t010012AC\t3\n")
    assert main.docker_gateway(routes) == "172.18.0.1"
    routes.write_text(head)
    assert main.docker_gateway(routes) == ""
    assert main.docker_gateway(tmp_path / "missing") == ""


def test_dashboard_in_docker_opens_for_the_host_only(settings, monkeypatch):
    monkeypatch.setattr(main, "docker_gateway", lambda: "172.18.0.1")

    def status(ip, docker=True, **headers):
        settings.dashboard_docker_host = docker
        app = main.create_app(
            settings, model=MockModel(), sender=SimulatorSender(), start_worker=False
        )
        with TestClient(app, base_url="http://127.0.0.1:8000", client=(ip, 5)) as c:
            return c.get("/api/overview", headers=headers).status_code

    assert status("172.18.0.1") == 200
    assert status("172.18.0.1", docker=False) == 401
    assert status("172.18.0.3") == 401  # the tunnel container, even with a local Host name
    assert status("172.18.0.1", host="abc.trycloudflare.com") == 401


def test_image_and_ports_stay_private():
    ignore = (ROOT / ".dockerignore").read_text().split()
    assert "*" in ignore and "**/.env*" in ignore
    assert not {"!data", "!backups", "!.env"} & set(ignore)
    assert '"127.0.0.1:${AGENT_PORT:-8000}:8000"' in (ROOT / "compose.yaml").read_text()


def test_existing_chats_are_copied_once(tmp_path):
    source, target = tmp_path / "old.sqlite3", tmp_path / "new.sqlite3"
    with closing(sqlite3.connect(source)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t(x)")
        con.execute("INSERT INTO t VALUES (7)")
        con.commit()  # still only in the write-ahead file
        assert copy(source, target)
    with closing(sqlite3.connect(target)) as con:
        assert con.execute("SELECT x FROM t").fetchall() == [(7,)]
    assert not copy(source, target)
    assert not copy(tmp_path / "none.sqlite3", tmp_path / "other.sqlite3")


@pytest.fixture
def tunnel(tmp_path, monkeypatch):
    state = {"name": "one.trycloudflare.com", "calls": [], "error": None}

    def fake(settings, client, base, number, apply):
        state["calls"].append(base)
        if state["error"]:
            raise state["error"]

    monkeypatch.setattr(keep_connected, "connect", fake)
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"hostname": state["name"]})
        )
    )
    flag = tmp_path / "connected"
    state["step"] = lambda at: keep_connected.step(client, "http://t", at, "1", True, flag)[0]
    state["flag"] = flag
    return state


def test_connector_reconnects_only_when_the_address_changes(tunnel):
    at = tunnel["step"]("")
    assert at == "https://one.trycloudflare.com" and tunnel["flag"].exists()
    assert tunnel["step"](at) == at and len(tunnel["calls"]) == 1
    tunnel["name"] = ""  # restarting
    assert tunnel["step"](at) == at
    tunnel["name"] = "two.trycloudflare.com"
    assert tunnel["step"](at) == "https://two.trycloudflare.com"


def test_connector_is_not_healthy_after_a_failure(tunnel):
    request = httpx.Request("GET", "https://graph.facebook.com/x")
    refused = httpx.Response(401, json={"error": {"code": 190}}, request=request)
    for error in (
        httpx.HTTPStatusError("x", request=request, response=refused),
        httpx.ConnectError("x", request=request),
        SetupError("wrong number"),
        KeyError("x"),
    ):
        tunnel["flag"].touch()
        tunnel["error"] = error
        assert tunnel["step"]("https://old.trycloudflare.com") == ""
        assert not tunnel["flag"].exists()


def test_only_meta_can_say_that_the_token_expired(settings):
    def client(answer):
        return httpx.Client(transport=httpx.MockTransport(answer))

    def offline(request):
        raise httpx.ConnectError("x", request=request)

    assert keep_connected.token_expired(client(lambda r: httpx.Response(401)), settings)
    assert not keep_connected.token_expired(client(lambda r: httpx.Response(200)), settings)
    assert not keep_connected.token_expired(client(offline), settings)
