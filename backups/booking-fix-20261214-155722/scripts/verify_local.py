"""Exercise the running simulator over HTTP, leaving clearly synthetic demo records."""

import argparse
import time
import uuid
from urllib.parse import urlparse

import httpx

from app.config import Settings


def run(base_url: str):
    parsed = urlparse(base_url)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.scheme != "http":
        raise ValueError(
            "This verification utility only sends synthetic data to a local HTTP server."
        )
    token = Settings().admin_token.get_secret_value()
    with httpx.Client(
        base_url=base_url, headers={"Authorization": "Bearer " + token}, timeout=10
    ) as client:
        overview = client.get("/api/overview")
        overview.raise_for_status()
        data = overview.json()
        if data["mode"] != "simulator" or data["ai"] != "mock":
            raise ValueError(
                "Use WHATSAPP_MODE=simulator and LLM_PROVIDER=mock for this offline check."
            )
        if not data["stats"]["automation_enabled"]:
            raise ValueError("Enable new demos before running this check.")
        suffix = uuid.uuid4().hex[:6]
        sender = "sim-rehearsal-asha-" + suffix

        def settle(cid, count):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                response = client.get(f"/api/conversations/{cid}")
                response.raise_for_status()
                detail = response.json()
                delivered = [m for m in detail["messages"] if m["delivery"] == "delivered"]
                if len(delivered) >= count:
                    return detail
                time.sleep(0.1)
            raise AssertionError("Expected reply did not finish within ten seconds.")

        def say(text, count):
            response = client.post("/api/simulate", json={"sender": sender, "text": text})
            response.raise_for_status()
            cid = response.json()["contact_id"]
            return cid, settle(cid, count)

        cid, detail = say("DEMO", 1)
        assert "AI assistant" in detail["messages"][-1]["text"]
        cid, detail = say("My name is Asha. My business is Lotus Retail.", 2)
        assert detail["lead"]["name"] == "Asha" and detail["lead"]["business"] == "Lotus Retail"
        cid, detail = say("Problem: manual enquiry follow ups", 3)
        assert "manual enquiry" in detail["lead"]["problem"]
        cid, detail = say("How much does it cost?", 4)
        assert "pricing is not currently available" in detail["messages"][-1]["text"]
        cid, detail = say("ગુજરાતીમાં વાત કરો", 5)
        assert detail["contact"]["language"] == "gu"
        cid, detail = say("Please speak English. Please schedule a discussion with your team", 6)
        assert detail["lead"]["next_step"] == "Discussion requested"
        assert "not been booked" in detail["messages"][-1]["text"]
        response = client.post("/api/simulate", json={"sender": sender, "text": "HUMAN"})
        response.raise_for_status()
        detail = client.get(f"/api/conversations/{cid}").json()
        assert detail["contact"]["state"] == "human"
        response = client.post(
            f"/api/conversations/{cid}/reply",
            json={"text": "Hello Asha, this is a synthetic team reply for the local rehearsal."},
        )
        response.raise_for_status()
        settle(cid, 7)
        response = client.get("/api/leads.csv")
        response.raise_for_status()
        assert "Lotus Retail" in response.text

        sender = "sim-rehearsal-samir-" + suffix
        cid2, detail = say("DEMO", 1)
        cid2, detail = say("My name is Samir. My business is Sunrise Services.", 2)
        assert "Lotus" not in str(detail)
        assert detail["lead"]["business"] == "Sunrise Services"
        print(
            "PASS: running-server enrollment, replies, saved leads, pricing boundary, Gujarati routing, discussion request, human takeover, manual reply, CSV export and separate conversations."
        )
        print(
            f"Synthetic rehearsal conversations: {cid} and {cid2}. No external WhatsApp or AI call was made."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    run(parser.parse_args().url)
