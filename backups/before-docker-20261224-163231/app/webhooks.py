import hashlib
import hmac
import math
import re

from app.config import Settings
from app.logs import logger
from app.models import IncomingEvent


def authenticated(raw: bytes, headers, settings: Settings) -> bool:
    if settings.whatsapp_mode == "meta_cloud":
        secret = settings.meta_app_secret.get_secret_value()
        expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return bool(secret) and hmac.compare_digest(
            expected.encode(), headers.get("x-hub-signature-256", "").encode()
        )
    if settings.whatsapp_mode == "360dialog":
        expected = settings.provider_webhook_auth.get_secret_value()
        return bool(expected) and hmac.compare_digest(
            expected.encode(), headers.get("authorization", "").encode()
        )
    return False


def error_code(status: dict) -> str:
    """Meta's numeric reason for a failed delivery, without its free text."""
    errors = status.get("errors")
    first = errors[0] if isinstance(errors, list) and errors else None
    code = str(first.get("code", "")) if isinstance(first, dict) else ""
    return code if re.fullmatch(r"\d{1,9}", code) else ""


def parse_payload(payload: dict, settings: Settings) -> list[IncomingEvent]:
    """Strictly route the selected WABA/number; handle every item, never history imports."""
    events, elsewhere = [], 0
    if payload.get("object") != "whatsapp_business_account":
        logger.warning("Webhook ignored: not a WhatsApp Business notification")
        return events

    def objects(value):
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    for entry in objects(payload.get("entry")):
        if str(entry.get("id")) != settings.whatsapp_waba_id:
            elsewhere += 1
            continue
        for change in objects(entry.get("changes")):
            value = change.get("value", {})
            if not isinstance(value, dict) or not isinstance(value.get("metadata"), dict):
                continue
            if (
                str(value.get("metadata", {}).get("phone_number_id"))
                != settings.whatsapp_phone_number_id
            ):
                elsewhere += 1
                continue
            field = change.get("field")
            if field not in {"messages", "smb_message_echoes"}:
                continue
            items = (
                value.get("message_echoes", [])
                if field == "smb_message_echoes"
                else value.get("messages", [])
            )
            for message in objects(items):
                try:
                    mid = message["id"]
                    echo = field == "smb_message_echoes"
                    sender = str(message["to" if echo else "from"])
                    stamp = float(message["timestamp"])
                    if (
                        not re.fullmatch(r"[1-9][0-9]{6,19}", sender)
                        or not isinstance(mid, str)
                        or not mid
                        or len(mid) > 512
                        or not math.isfinite(stamp)
                    ):
                        continue
                    kind = str(message.get("type", "unsupported"))
                    if kind in {"system", "reaction"}:
                        continue
                    body = message.get("text", {}).get("body", "") if kind == "text" else ""
                    events.append(
                        IncomingEvent(
                            key=f"{'echo' if echo else 'in'}:{mid}",
                            kind="echo" if echo else "incoming",
                            sender=sender,
                            timestamp=stamp,
                            text=str(body)[: settings.max_input_characters],
                            message_type=kind,
                            provider_id=mid,
                        )
                    )
                except (KeyError, ValueError, TypeError, AttributeError):
                    continue
            if field == "messages":
                for status in objects(value.get("statuses")):
                    try:
                        mid, state = str(status["id"]), str(status["status"])
                        stamp = float(status["timestamp"])
                        if state not in {
                            "sent",
                            "delivered",
                            "read",
                            "failed",
                        } or not math.isfinite(stamp):
                            continue
                        events.append(
                            IncomingEvent(
                                key=f"status:{mid}:{state}:{stamp}",
                                kind="status",
                                sender=str(status.get("recipient_id", "")),
                                timestamp=stamp,
                                provider_id=mid,
                                status=state,
                                callback_id=str(status.get("biz_opaque_callback_data", "")),
                                error_code=error_code(status),
                            )
                        )
                    except (KeyError, TypeError, ValueError):
                        continue
    if elsewhere:
        logger.warning(
            "Webhook had {} item(s) for another WhatsApp number or account: check "
            "WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_WABA_ID in .env",
            elsewhere,
        )
    return events
