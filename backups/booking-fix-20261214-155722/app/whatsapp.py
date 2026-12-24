import uuid
from dataclasses import dataclass

import httpx

from app.config import Settings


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

    async def close(self):
        pass


class WhatsAppSender:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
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
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
            "type": "text",
            "text": {"preview_url": False, "body": text},
            "biz_opaque_callback_data": operation_id,
        }
        try:
            response = await self.client.post(self.url, json=payload)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            return SendResult("retry", error="connection_not_established", retry_after=2)
        except httpx.HTTPError:
            # A read/write timeout can happen AFTER the provider accepted a message.
            return SendResult("unknown", error="ambiguous_transport_failure")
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
