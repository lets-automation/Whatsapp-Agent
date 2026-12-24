"""Rehearse the four jewellery demo flows against a running OFFLINE server (simulator + mock).

Start it first:  .\\Start-Jewellery-Demo.ps1 -Offline -Port 8001
Then run:        uv run python -m scripts.verify_jewellery --url http://127.0.0.1:8001
"""

import argparse
import time
import uuid
from urllib.parse import urlparse

import httpx

from app.config import Settings


def run(base_url: str):
    parsed = urlparse(base_url)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.scheme != "http":
        raise ValueError("This rehearsal only talks to a local HTTP server.")
    token = Settings().admin_token.get_secret_value()
    with httpx.Client(
        base_url=base_url, headers={"Authorization": "Bearer " + token}, timeout=10
    ) as client:
        info = client.get("/api/overview").raise_for_status().json()
        if info["mode"] != "simulator" or info["ai"] != "mock":
            raise ValueError("Start the server with -Offline for this rehearsal.")
        sender = "sim-jewellery-" + uuid.uuid4().hex[:6]

        def say(text, expect_replies):
            r = client.post("/api/simulate", json={"sender": sender, "text": text})
            cid = r.raise_for_status().json()["contact_id"]
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                detail = client.get(f"/api/conversations/{cid}").raise_for_status().json()
                out = [m for m in detail["messages"] if m["direction"] == "outgoing"]
                if len(out) >= expect_replies or detail["contact"]["state"] == "human":
                    return cid, detail, (out[-1]["text"] if out else "")
                time.sleep(0.1)
            raise AssertionError(f"No reply to: {text}")

        steps = []
        cid, d, reply = say("Hi, I'm looking for an engagement ring", 1)
        # The dashboard hides business names by default.
        assert (info["company"] in reply or "[Business]" in reply) and "HUMAN" in reply
        steps.append(("Greeting + browse", reply))
        cid, d, reply = say("What are your prices?", 2)
        assert "₹" in reply and "gold rate" in reply
        steps.append(("Prices", reply))
        cid, d, reply = say("I'd like to visit your showroom on Saturday", 3)
        assert "we're open" in reply and "What time suits you?" in reply
        assert d["lead"]["next_step"] == "Showroom visit requested"
        steps.append(("Store visit request", reply))
        cid, d, reply = say("2 pm", 4)
        assert reply.startswith("Confirmed: your store visit is booked for")
        steps.append(("Visit time booked", reply))
        cid, d, _ = say("HUMAN", 99)
        assert d["contact"]["state"] == "human"
        client.post(
            f"/api/conversations/{cid}/reply",
            json={"text": "Hi, this is Riya from the store. Saturday 5 pm works — see you then!"},
        ).raise_for_status()
        steps.append(
            ("Handover", "Chat paused for the team; consultant reply queued from console.")
        )
        for name, text in steps:
            print(f"--- {name}\n{text}\n")
        print(f"PASS: all four flows. Synthetic conversation #{cid}; no WhatsApp or AI call made.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    run(parser.parse_args().url)
