"""Enquiry records per customer and business domain: requirement, items shown, handover
summary, missed sales and the activity report. Reads and writes the local database only."""

import json
import time
from collections import Counter
from datetime import date

from app import policy


def record(
    con, cid: int, pack: str, now: float, requirements=(), offered=(), handoff=None, forget=()
):
    """Create or update this customer's enquiry in the active domain (inside a transaction)."""
    con.execute(
        "INSERT OR IGNORE INTO enquiries(contact_id,pack,created_at,updated_at) VALUES (?,?,?,?)",
        (cid, pack, now, now),
    )
    row = con.execute(
        "SELECT requirement,offered FROM enquiries WHERE contact_id=? AND pack=?", (cid, pack)
    ).fetchone()
    requirement, shown = json.loads(row["requirement"]), json.loads(row["offered"])
    for key in forget:
        requirement.pop(key, None)
    for item in requirements:
        requirement[item.key] = {
            "value": item.value,
            "message_id": item.message_id,
            "excerpt": item.evidence,
        }
    shown = [i for i in shown if i not in offered] + list(offered)
    con.execute(
        "UPDATE enquiries SET requirement=?,offered=?,updated_at=? WHERE contact_id=? AND pack=?",
        (json.dumps(requirement, ensure_ascii=False), json.dumps(shown[-30:]), now, cid, pack),
    )
    if handoff:
        con.execute(
            "UPDATE enquiries SET handoff_reason=?,handoff_text=?,handoff_at=? WHERE contact_id=? AND pack=?",
            (handoff[0], handoff[1][:500], now, cid, pack),
        )


def item_names(knowledge, ids: list[str]) -> list[str]:
    known = {i.id: i.name for i in knowledge.items}
    return [f"{known[i]} ({i})" if i in known else i for i in ids]


def present(row: dict, knowledge) -> dict:
    """An enquiry as the dashboard shows it, with a short handover summary."""
    requirement = json.loads(row["requirement"])
    labels = {f.key: f.label for f in knowledge.domain.fields}
    wants = [
        {"key": k, "label": labels.get(k, k), "value": v["value"]} for k, v in requirement.items()
    ]
    shown = item_names(knowledge, json.loads(row["offered"]))
    summary = ""
    if row["handoff_reason"]:
        summary = "\n".join(
            [
                f"Why: {row['handoff_reason']}",
                "Wants: "
                + (", ".join(f"{w['label']}: {w['value']}" for w in wants) or "not stated yet"),
                "Shown: " + (", ".join(shown[-5:]) or "nothing yet"),
                f"Last message: {row['handoff_text']}",
            ]
        )
    return {
        "wants": wants,
        "shown": shown,
        "summary": summary,
        "handoff_reason": row["handoff_reason"],
        "lost_reason": row["lost_reason"],
        "follow_up_on": row["follow_up_on"],
    }


def one(store, cid: int, knowledge) -> dict | None:
    row = store.one(
        "SELECT * FROM enquiries WHERE contact_id=? AND pack=?", (cid, knowledge.directory.name)
    )
    return present(row, knowledge) if row else None


def update(store, cid: int, pack: str, lost_reason=None, follow_up_on=None):
    now = time.time()
    with store.transaction() as con:
        if not con.execute("SELECT 1 FROM contacts WHERE id=?", (cid,)).fetchone():
            raise LookupError("Contact not found.")
        record(con, cid, pack, now)
        for column, value in (("lost_reason", lost_reason), ("follow_up_on", follow_up_on)):
            if value is not None:
                con.execute(
                    f"UPDATE enquiries SET {column}=? WHERE contact_id=? AND pack=?",
                    (value, cid, pack),
                )


def _rows(store, pack: str) -> list[dict]:
    return store.rows(
        """SELECT e.*,c.whatsapp_id,c.language,c.last_inbound,l.name,
        COALESCE(k.status,'new') AS status,COALESCE(k.booking_state,'') AS booking_state,
        b.visit_date,
        (SELECT COUNT(DISTINCT date(created_at,'unixepoch','localtime')) FROM messages
         WHERE contact_id=c.id AND direction='incoming') AS active_days
        FROM enquiries e JOIN contacts c ON c.id=e.contact_id
        LEFT JOIN leads l ON l.contact_id=c.id LEFT JOIN crm k ON k.contact_id=c.id
        LEFT JOIN booking_slots b ON b.contact_id=c.id
        WHERE e.pack=? ORDER BY c.last_inbound DESC LIMIT 2000""",
        (pack,),
    )


def _reason(row: dict) -> tuple[str, bool]:
    """(reason, known): the team's own note first, then what the chat shows."""
    if row["lost_reason"]:
        return row["lost_reason"], True
    if row["handoff_reason"]:
        return f"{row['handoff_reason']}, then no sale", False
    if json.loads(row["offered"]):
        return "Went quiet after seeing options", False
    return "Went quiet before choosing", False


def follow_up_text(row: dict, knowledge) -> str:
    shown = json.loads(row["offered"])
    names = {i.id: i.name for i in knowledge.items}
    what = next((names[i] for i in reversed(shown) if i in names), None)
    key = "follow_up_item" if what else "follow_up"
    text = policy.copy(key, row["language"]).replace("{item}", what or "")
    name = f" {row['name']}" if row["name"] else ""
    return text.replace("{name}", name)


def missed(store, knowledge, quiet_hours: int = 24) -> list[dict]:
    """Customers who asked but have not bought: marked lost, or quiet with no upcoming visit."""
    now, today, out = time.time(), date.today().isoformat(), []
    for row in _rows(store, knowledge.directory.name):
        if row["status"] == "won":
            continue
        upcoming = row["booking_state"] == "confirmed" and (row["visit_date"] or "") >= today
        quiet = now - row["last_inbound"] >= quiet_hours * 3600
        if row["status"] != "lost" and (upcoming or not quiet):
            continue
        reason, known = _reason(row)
        shown = present(row, knowledge)
        out.append(
            {
                "contact_id": row["contact_id"],
                "whatsapp_id": row["whatsapp_id"],
                "name": row["name"],
                "status": row["status"],
                "last_inbound": row["last_inbound"],
                "wants": shown["wants"],
                "shown": shown["shown"],
                "reason": reason,
                "reason_known": known,
                "follow_up_on": row["follow_up_on"],
                "due": bool(row["follow_up_on"]) and row["follow_up_on"] <= today,
                "message": follow_up_text(row, knowledge),
            }
        )
    return sorted(out, key=lambda r: (not r["due"], -r["last_inbound"]))


def report(store, knowledge, days: int, reply_time: dict, quiet_hours: int = 24) -> dict:
    start = time.time() - days * 86400
    rows = [r for r in _rows(store, knowledge.directory.name) if r["last_inbound"] >= start]
    asked = []
    for f in knowledge.domain.fields:
        if f.report:
            values = [json.loads(r["requirement"]).get(f.key, {}).get("value") for r in rows]
            counts = Counter(v.strip().casefold() for v in values if v)
            asked.append(
                {
                    "label": f.label,
                    "values": [{"value": v, "count": n} for v, n in counts.most_common(5)],
                }
            )
    offered = Counter(i for r in rows for i in json.loads(r["offered"]))
    top = offered.most_common(5)
    lost = missed(store, knowledge, quiet_hours)
    totals = {
        "enquiries": len(rows),
        "new": sum(r["created_at"] >= start for r in rows),
        "repeat": sum(r["active_days"] >= 2 for r in rows),
        "handovers": sum((r["handoff_at"] or 0) >= start for r in rows),
        "won": sum(r["status"] == "won" for r in rows),
        "missed": len(lost),
        "follow_ups_due": sum(m["due"] for m in lost),
    }
    period = "today (last 24 hours)" if days == 1 else f"last {days} days"
    average = reply_time.get("average_seconds")
    lines = [
        f"Enquiry report: {period}",
        f"Enquiries: {totals['enquiries']} ({totals['new']} new, {totals['repeat']} repeat)",
        "Average reply time: "
        + (f"{average:.0f} seconds" if average is not None else "no replies yet"),
        f"Handed to the team: {totals['handovers']}",
        f"Won: {totals['won']} | Missed so far: {totals['missed']}",
    ]
    for a in asked:
        if a["values"]:
            lines.append(
                f"Most asked {a['label'].lower()}: "
                + ", ".join(f"{v['value']} ({v['count']})" for v in a["values"][:3])
            )
    return {
        "days": days,
        "totals": totals,
        "reply_time": reply_time,
        "asked": asked,
        "top_items": [
            {"name": n, "count": c}
            for n, (_, c) in zip(item_names(knowledge, [i for i, _ in top]), top, strict=True)
        ],
        "missed": lost,
        "text": "\n".join(lines),
    }
