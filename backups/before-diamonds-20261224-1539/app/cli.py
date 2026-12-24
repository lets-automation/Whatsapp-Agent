import argparse
import json
import secrets
import sys
from pathlib import Path

from app.config import ROOT, Settings
from app.knowledge import Knowledge
from app.store import Store


def main():
    parser = argparse.ArgumentParser(description="Lets Automation demo operations")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create a private local .env without overwriting it")
    commands.add_parser(
        "doctor", help="Check configuration without exposing secrets or making API calls"
    )
    commands.add_parser("leads", help="Show locally saved enquiry records")
    export = commands.add_parser("export", help="Export leads as UTF-8 CSV")
    export.add_argument("path", type=Path)
    backup = commands.add_parser("backup", help="Create a consistent SQLite backup")
    backup.add_argument("path", type=Path)
    control = commands.add_parser("control", help="Pause/resume/reset/extend one conversation")
    control.add_argument("contact", type=int)
    control.add_argument("action", choices=["pause", "resume", "reset", "extend"])
    commands.add_parser("off", help="Pause all bots and disable new demo enrollment")
    commands.add_parser("on", help="Allow new demos; existing paused chats stay paused")
    qr = commands.add_parser("qr", help="Generate a PNG for your configured company number")
    qr.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.command == "init":
        target = ROOT / ".env"
        if target.exists():
            print(".env already exists; left unchanged.")
            return
        content = (ROOT / ".env.example").read_text(encoding="utf-8")
        content = content.replace(
            "ADMIN_TOKEN=\n", "ADMIN_TOKEN=" + secrets.token_urlsafe(36) + "\n"
        )
        content = content.replace(
            "WEBHOOK_VERIFY_TOKEN=\n", "WEBHOOK_VERIFY_TOKEN=" + secrets.token_urlsafe(36) + "\n"
        )
        with target.open("x", encoding="utf-8", newline="\n") as f:
            f.write(content)
        print(
            "Created private .env. Open it locally to copy ADMIN_TOKEN into the console. No real service is connected."
        )
        return
    settings = Settings()
    if args.command == "doctor":
        problems = settings.problems()
        try:
            knowledge = Knowledge(settings.knowledge_dir)
            print("Company content:", "approved" if knowledge.approved else "draft")
            if settings.live and not knowledge.approved:
                problems.append("Approve company content before live use.")
        except Exception as exc:
            problems.append("Company content could not be loaded: " + type(exc).__name__)
        print("WhatsApp adapter:", settings.whatsapp_mode)
        print("AI adapter:", settings.llm_provider)
        for problem in problems:
            print("Needs attention:", problem)
        if problems:
            sys.exit(1)
        print(
            "Configuration checks passed. External account connectivity and model quality are not verified by this check."
        )
        return
    store = Store(settings)
    store.initialize()
    if args.command == "leads":
        print(
            json.dumps(
                store.rows("SELECT * FROM leads ORDER BY updated_at DESC"),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "export":
        from app.main import csv_export

        args.path.parent.mkdir(parents=True, exist_ok=True)
        with args.path.open("x", encoding="utf-8-sig", newline="") as f:
            f.write(
                csv_export(
                    store.rows(
                        "SELECT l.*,c.whatsapp_id FROM leads l JOIN contacts c ON c.id=l.contact_id"
                    )
                )
            )
        print("Lead export created.")
    elif args.command == "backup":
        store.backup(args.path)
        print("Consistent database backup created.")
    elif args.command == "control":
        store.control(args.contact, args.action)
        print("Conversation updated.")
    elif args.command in {"off", "on"}:
        store.global_control(args.command == "on")
        print(
            "Demo enrollment enabled."
            if args.command == "on"
            else "All bots paused; new enrollment disabled."
        )
    elif args.command == "qr":
        import re

        import qrcode

        if not re.fullmatch(r"[1-9][0-9]{6,14}", settings.company_whatsapp_number):
            raise ValueError("Set your confirmed COMPANY_WHATSAPP_NUMBER first.")
        args.path.parent.mkdir(parents=True, exist_ok=True)
        with args.path.open("xb") as f:
            qrcode.make(f"https://wa.me/{settings.company_whatsapp_number}?text=DEMO").save(
                f, format="PNG"
            )
        print(
            "QR created. The company number still needs live onboarding and an external-phone test."
        )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileExistsError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
