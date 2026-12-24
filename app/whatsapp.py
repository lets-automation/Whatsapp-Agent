import time
import uuid
from dataclasses import dataclass

import httpx

from app.config import ROOT, Settings
from app.logs import logger, where

# What to do about the refusals seen most often in demos.
HINTS = {
    "190": "the access token expired or is wrong: put a new WHATSAPP_ACCESS_TOKEN in .env",
    "10": "the access token lacks permission for this number",
    "131030": "this customer is not in the test number's recipient list in Meta",
    "131047": "more than 24 hours since the customer's last message",
    "131026": "the customer's WhatsApp cannot receive this message",
    "131053": "WhatsApp could not use the photo file",
    "130429": "too many messages in a short time",
}


def reason(code: str) -> str:
    return f"code {code or 'unknown'}" + (f", {HINTS[code]}" if code in HINTS else "")


def refused(response: httpx.Response) -> str:
    """Meta's numeric error code, explained. Its free text can quote private data."""
    try:
        code = str(int(response.json()["error"]["code"]))
    except (KeyError, TypeError, ValueError):
        code = "190" if response.status_code == 401 else ""
    return f"HTTP {response.status_code}, {reason(code)}"


@dataclass
class SendResult:
    state: str
    provider_id: str | None = None
    error: str | None = None
    retry_after: float = 0


class SimulatorSender:
    async def send_text(self, recipient: str, text: str, operation_id: str):
        if not recipient.startswith("sim-"):
            return SendResult("failed", error="simulator_recipient_required")
        return SendResult("delivered", "sim-out-" + uuid.uuid4().hex)

    async def send_photo(self, recipient: str, photo: str, caption: str, operation_id: str):
        return await SimulatorSender.send_text(self, recipient, caption, operation_id)

    async def close(self):
        pass


class WhatsAppSender:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.uploads: dict[tuple[str, float], tuple[str, float]] = {}
        if settings.whatsapp_mode == "meta_cloud":
            self.url = f"https://graph.facebook.com/{settings.whatsapp_api_version}/{settings.whatsapp_phone_number_id}/messages"
            headers = {
                "Authorization": "Bearer " + settings.whatsapp_access_token.get_secret_value()
            }
        elif settings.whatsapp_mode == "360dialog":
            self.url = "https://waba-v2.360dialog.io/messages"
            headers = {"D360-API-KEY": settings.whatsapp_access_token.get_secret_value()}
        else:
            raise ValueError("Unknown WhatsApp adapter.")
        self.client = httpx.AsyncClient(
            headers=headers,
            timeout=settings.send_timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )

    async def send_text(self, recipient: str, text: str, operation_id: str):
        if not recipient.isdigit() or not 7 <= len(recipient) <= 20:
            return SendResult("failed", error="invalid_recipient")
        content = {"type": "text", "text": {"preview_url": False, "body": text}}
        return await self._send(recipient, content, operation_id)

    async def send_photo(self, recipient: str, photo: str, caption: str, operation_id: str):
        """Send a catalogue photo: an https link, or a file from a knowledge pack."""
        if not recipient.isdigit() or not 7 <= len(recipient) <= 20:
            return SendResult("failed", error="invalid_recipient")
        try:
            image = {"link": photo} if photo.startswith("https://") else await self._upload(photo)
        except httpx.HTTPStatusError as exc:
            logger.error("Photo upload refused by WhatsApp: {}", refused(exc.response))
            return SendResult("failed", error="photo_upload_failed")
        except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError) as exc:
            logger.error("Photo upload failed: {}", where(exc))
            return SendResult("failed", error="photo_upload_failed")
        content = {"type": "image", "image": image | {"caption": caption[:1000]}}
        result = await self._send(recipient, content, operation_id)
        if result.state == "unknown":
            # The reply text is already sent, so a doubtful photo must not stop the chat.
            result.state = "failed"
        return result

    async def _upload(self, photo: str) -> dict:
        """Upload a local photo to WhatsApp once; its id stays valid for 30 days."""
        path = (ROOT / photo).resolve()
        if not path.is_relative_to(ROOT):
            raise ValueError("Photo outside the project.")
        key = (photo, path.stat().st_mtime)
        known = self.uploads.get(key)
        if not known or time.time() - known[1] > 25 * 86400:
            kind = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
            response = await self.client.post(
                self.url.removesuffix("/messages") + "/media",
                data={"messaging_product": "whatsapp", "type": kind},
                files={"file": (path.name, path.read_bytes(), kind)},
            )
            response.raise_for_status()
            known = self.uploads[key] = (str(response.json()["id"]), time.time())
            logger.info("Photo {} uploaded to WhatsApp", path.name)
        return {"id": known[0]}

    async def _send(self, recipient: str, content: dict, operation_id: str):
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
            **content,
            "biz_opaque_callback_data": operation_id,
        }
        try:
            response = await self.client.post(self.url, json=payload)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            logger.warning(
                "Cannot reach WhatsApp ({}): this internet connection may block Meta",
                type(exc).__name__,
            )
            return SendResult("retry", error="connection_not_established", retry_after=2)
        except httpx.HTTPError as exc:
            logger.error("Connection to WhatsApp broke while sending ({})", type(exc).__name__)
            # A read/write timeout can happen AFTER the provider accepted a message.
            return SendResult("unknown", error="ambiguous_transport_failure")
        if not 200 <= response.status_code < 300:
            logger.error("WhatsApp refused the message: {}", refused(response))
        if response.status_code == 429:
            try:
                delay = min(max(float(response.headers.get("retry-after", "2")), 2), 60)
            except ValueError:
                delay = 2
            return SendResult("retry", error="provider_rate_limit", retry_after=delay)
        if response.status_code >= 500 or response.status_code == 408:
            return SendResult("unknown", error=f"provider_http_{response.status_code}")
        if not 200 <= response.status_code < 300:
            return SendResult("failed", error=f"provider_http_{response.status_code}")
        try:
            provider_id = response.json()["messages"][0]["id"]
            if not isinstance(provider_id, str) or not provider_id:
                raise ValueError()
            return SendResult("submitted", provider_id)
        except (KeyError, IndexError, TypeError, ValueError):
            return SendResult("unknown", error="accepted_without_message_id")

    async def close(self):
        await self.client.aclose()


def make_sender(settings: Settings):
    return WhatsAppSender(settings) if settings.live else SimulatorSender()
