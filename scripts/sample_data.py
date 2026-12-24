"""Add or remove clearly marked SAMPLE enquiries, so Reports is not empty in a demo.

Sample customers are named "Sample: ..." and have ids like sample-diamonds-01, which can
never receive a WhatsApp message. Removing them leaves every real chat untouched.
"""

import argparse
import json
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

from app.config import ROOT
from app.knowledge import Knowledge

DAY = 86400
# name, language, days ago of each message day, requirement, items shown, status, extras
DIAMONDS = [
    (
        "Rakesh",
        "en",
        [9, 2],
        {
            "shape": "round",
            "carat": "1 ct",
            "colour": "E",
            "clarity": "VS1",
            "diamond_type": "natural",
            "certificate": "GIA",
        },
        ["D104", "D105"],
        "won",
        {},
    ),
    (
        "Meena",
        "gu",
        [6],
        {"shape": "oval", "carat": "1.5 ct", "diamond_type": "lab-grown", "certificate": "IGI"},
        ["L201"],
        "lost",
        {"lost_reason": "Price was higher than another supplier", "follow_up": 0},
    ),
    (
        "Imran",
        "hi",
        [5, 4],
        {"shape": "round", "carat": "2 ct", "diamond_type": "lab-grown", "quantity": "10 pieces"},
        ["L103"],
        "contacted",
        {"handoff": "10 piece ka best rate kya hoga?"},
    ),
    (
        "Kavita",
        "en",
        [4],
        {"shape": "emerald", "carat": "1.5 ct", "clarity": "VVS2", "diamond_type": "natural"},
        ["D207"],
        "new",
        {"follow_up": 1},
    ),
    (
        "Suresh",
        "gu",
        [3],
        {"shape": "round", "carat": "0.50 ct", "colour": "G", "diamond_type": "natural"},
        ["D102"],
        "lost",
        {"lost_reason": "Needed credit terms"},
    ),
    (
        "Anjali",
        "en",
        [2],
        {"shape": "pear", "carat": "1 ct", "certificate": "GIA", "diamond_type": "natural"},
        ["D206"],
        "new",
        {},
    ),
    (
        "Farhan",
        "hi",
        [1.2],
        {"shape": "round", "carat": "1 ct", "diamond_type": "lab-grown", "certificate": "IGI"},
        ["L101"],
        "won",
        {},
    ),
    (
        "Nisha",
        "en",
        [0.3],
        {"shape": "oval", "carat": "1 ct", "colour": "F", "diamond_type": "natural"},
        ["D202"],
        "contacted",
        {"handoff": "Is the price flexible?"},
    ),
]
JEWELLERY = [
    (
        "Pooja",
        "en",
        [8, 1.5],
        {"piece": "ring", "shape": "oval", "occasion": "engagement", "budget": "2 lakh"},
        ["R102", "R201"],
        "won",
        {},
    ),
    (
        "Hetal",
        "gu",
        [6],
        {"piece": "necklace", "occasion": "gift", "budget": "80000"},
        ["N101", "N201"],
        "lost",
        {"lost_reason": "Wanted 22K gold only", "follow_up": 0},
    ),
    (
        "Arjun",
        "en",
        [4],
        {"piece": "ring", "shape": "round", "carat": "1 ct", "occasion": "engagement"},
        ["R104"],
        "contacted",
        {"handoff": "Can you do 10% less?"},
    ),
    (
        "Sunita",
        "hi",
        [3],
        {"piece": "necklace", "occasion": "wedding", "budget": "5 lakh"},
        ["N403"],
        "new",
        {"follow_up": 1},
    ),
    ("Dev", "en", [2], {"piece": "ring", "metal": "platinum"}, ["R103"], "new", {}),
    (
        "Riya",
        "en",
        [0.4],
        {"piece": "ring", "shape": "pear", "metal": "rose gold"},
        ["R301"],
        "new",
        {},
    ),
]


def remove(con) -> int:
    ids = [r[0] for r in con.execute("SELECT id FROM contacts WHERE whatsapp_id LIKE 'sample-%'")]
    for cid in ids:
        for table in ("enquiries", "crm", "leads", "messages", "sessions"):
            con.execute(f"DELETE FROM {table} WHERE contact_id=?", (cid,))
        con.execute("DELETE FROM contacts WHERE id=?", (cid,))
    return len(ids)


def add(con, pack: str, people) -> int:
    knowledge = Knowledge(ROOT / pack, apply_copy=False)
    names, now = {i.id: i.name for i in knowledge.items}, time.time()
    for n, (name, lang, days, need, shown, status, extra) in enumerate(people, start=1):
        first, last = now - days[0] * DAY, now - days[-1] * DAY
        cid = con.execute(
            "INSERT INTO contacts(whatsapp_id,language,last_inbound,created_at) VALUES (?,?,?,?)",
            (f"sample-{pack.removeprefix('knowledge-')}-{n:02d}", lang, last, first),
        ).lastrowid
        state = "human" if "handoff" in extra else "idle"
        con.execute("INSERT INTO sessions(contact_id,state) VALUES (?,?)", (cid, state))
        wants = "I need: " + ", ".join(need.values())
        mid = 0
        for d, ago in enumerate(days):
            at = now - ago * DAY
            asked = wants if d == 0 else "Hi, I'm back. Is it still available?"
            answer = "We have: " + ", ".join(f"{names[i]} ({i})" for i in shown)
            for direction, text, stamp in (
                ("incoming", asked, at),
                ("outgoing", answer, at + 7 + n % 4),
            ):
                row = con.execute(
                    "INSERT INTO messages(contact_id,direction,text,created_at) VALUES (?,?,?,?)",
                    (cid, direction, "[Sample] " + text, stamp),
                )
                mid = mid or row.lastrowid
        if "handoff" in extra:
            con.execute(
                "INSERT INTO messages(contact_id,direction,text,created_at) VALUES (?,'incoming',?,?)",
                (cid, "[Sample] " + extra["handoff"], last + 60),
            )
        requirement = {k: {"value": v, "message_id": mid, "excerpt": v} for k, v in need.items()}
        due = extra.get("follow_up")
        con.execute(
            """INSERT INTO enquiries(contact_id,pack,requirement,offered,handoff_reason,handoff_text,
            handoff_at,lost_reason,follow_up_on,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                cid,
                pack,
                json.dumps(requirement, ensure_ascii=False),
                json.dumps(shown),
                "Asked about a discount, final price or closing the deal"
                if "handoff" in extra
                else "",
                extra.get("handoff", ""),
                last + 60 if "handoff" in extra else None,
                extra.get("lost_reason", ""),
                "" if due is None else (date.today() + timedelta(days=due)).isoformat(),
                first,
                last,
            ),
        )
        con.execute(
            "INSERT INTO leads(contact_id,name,updated_at) VALUES (?,?,?)",
            (cid, "Sample: " + name, last),
        )
        con.execute(
            "INSERT INTO crm(contact_id,status,tags,updated_at) VALUES (?,?,?,?)",
            (cid, status, json.dumps(["sample"]), last),
        )
    return len(people)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="add", choices=["add", "remove"])
    parser.add_argument("--db", action="append", type=Path, help="database file (repeatable)")
    args = parser.parse_args()
    defaults = [ROOT / "data/jewellery-demo.sqlite3", ROOT / "data/simulator-demo.sqlite3"]
    for path in args.db or defaults:
        if not path.is_file():
            continue
        con = sqlite3.connect(path, timeout=15)
        try:
            with con:  # all or nothing
                gone = remove(con)
                if args.action == "add":
                    count = add(con, "knowledge-diamonds", DIAMONDS)
                    count += add(con, "knowledge-jewellery", JEWELLERY)
                    print(f"{path.name}: {count} sample enquiries ready.")
                else:
                    print(f"{path.name}: {gone} sample enquiries removed.")
        finally:
            con.close()


if __name__ == "__main__":
    main()
