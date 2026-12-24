import os
import time
import uuid

import pytest

os.environ["LOG_TO_FILE"] = "false"  # importing app.main must not write to the real log

from app.config import ROOT, Settings
from app.knowledge import Knowledge
from app.llm import MockModel
from app.models import IncomingEvent
from app.store import Store
from app.whatsapp import SimulatorSender
from app.worker import Worker


class RecordingModel(MockModel):
    def __init__(self):
        self.calls = []

    async def generate(self, history, lead, language, knowledge):
        self.calls.append({"history": history, "lead": lead})
        return await super().generate(history, lead, language, knowledge)


class RecordingSender(SimulatorSender):
    def __init__(self):
        self.sent = []

    async def send_text(self, recipient, text, operation_id):
        self.sent.append((recipient, text, operation_id))
        return await super().send_text(recipient, text, operation_id)


class Harness:
    def __init__(self, settings):
        self.settings = settings
        self.store = Store(settings)
        self.store.initialize()
        self.model, self.sender = RecordingModel(), RecordingSender()
        self.worker = Worker(
            settings, self.store, Knowledge(ROOT / "knowledge"), self.model, self.sender
        )

    def incoming(self, text, sender="sim-alice", event_id=None, kind="text", stamp=None):
        identifier = event_id or uuid.uuid4().hex
        event = IncomingEvent(
            key="in:" + identifier,
            kind="incoming",
            sender=sender,
            timestamp=time.time() if stamp is None else stamp,
            text=text,
            message_type=kind,
            provider_id=identifier,
        )
        self.store.ingest([event])
        return self.store.one("SELECT id FROM contacts WHERE whatsapp_id=?", (sender,))["id"]

    async def drain(self):
        for _ in range(100):
            if not await self.worker.tick():
                return
        raise AssertionError("Queue did not settle.")

    async def enroll(self, sender="sim-alice"):
        cid = self.incoming("DEMO", sender)
        await self.drain()
        return cid


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        app_env="test",
        database_path=tmp_path / "test.sqlite3",
        admin_token="unit-test-admin-token-" + "x" * 32,
        whatsapp_mode="simulator",
        llm_provider="mock",
        knowledge_dir=ROOT / "knowledge",
        system_prompt_path=ROOT / "prompts/system.txt",
    )


@pytest.fixture
def harness(settings):
    return Harness(settings)
