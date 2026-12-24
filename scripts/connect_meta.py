"""Verify or reconnect this project's Meta callback after a tunnel restart."""

import argparse
import re
from pathlib import Path

import httpx

from app.config import Settings


class SetupError(ValueError):
    """A problem whose message is safe to show (no secrets or response content)."""


def connect(settings, client, base, expected_number, apply=False):
    if settings.whatsapp_mode != "meta_cloud":
        raise SetupError("Select meta_cloud in .env first.")
    if not re.fullmatch(r"https://(?:[a-z0-9-]+\.)+trycloudflare\.com", base):
        raise SetupError("Expected the HTTPS address saved by Start-Tunnel.ps1.")
    graph = f"https://graph.facebook.com/{settings.whatsapp_api_version}"
    auth = {"Authorization": "Bearer " + settings.whatsapp_access_token.get_secret_value()}
    phone = client.get(
        graph + "/" + settings.whatsapp_phone_number_id,
        params={"fields": "id,display_phone_number"},
        headers=auth,
    )
    phone.raise_for_status()
    number = re.sub(r"\D", "", phone.json().get("display_phone_number", ""))
    if not number or number != expected_number:
        raise SetupError(
            f"The .env phone ID belongs to +{number}, but +{expected_number} was expected. "
            "If the new number is right, change WHATSAPP_NUMBER in compose.yaml."
        )
    phones = client.get(graph + "/" + settings.whatsapp_waba_id + "/phone_numbers", headers=auth)
    phones.raise_for_status()
    if not any(
        x.get("id") == settings.whatsapp_phone_number_id for x in phones.json().get("data", [])
    ):
        raise SetupError("The configured phone was not found in this WABA.")
    callback = base + "/webhooks/whatsapp"
    check = client.get(
        callback,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": settings.webhook_verify_token.get_secret_value(),
            "hub.challenge": "lets-automation-connection-check",
        },
    )
    if check.status_code != 200 or check.text != "lets-automation-connection-check":
        raise SetupError("Webhook verification failed. Start the agent and tunnel first.")
    print("Phone, account and public webhook verified: +" + number)
    if not apply:
        print("No changes made. Add --apply to reconnect this account's callback.")
        return
    result = client.post(
        graph + "/" + settings.whatsapp_waba_id + "/subscribed_apps",
        headers=auth,
        json={
            "override_callback_uri": callback,
            "verify_token": settings.webhook_verify_token.get_secret_value(),
        },
    )
    result.raise_for_status()
    if result.json().get("success") is not True:
        raise SetupError("Meta did not confirm the subscription.")
    readback = client.get(
        graph + "/" + settings.whatsapp_waba_id + "/subscribed_apps", headers=auth
    )
    readback.raise_for_status()
    if not any(
        x.get("override_callback_uri", x.get("override_uri")) == callback
        for x in readback.json().get("data", [])
    ):
        raise SetupError("Callback readback did not match; inspect Meta subscriptions.")
    print("Account callback connected and verified. No WhatsApp message was sent.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--expected-number", required=True, help="API sending number, digits with country code"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Subscribe this account to the running tunnel"
    )
    args = parser.parse_args()
    try:
        base = Path("data/tunnel-url.txt").read_text().strip()
        # DNS often fails on and off for a new tunnel address; retry connecting for a while.
        again = httpx.HTTPTransport(retries=6)
        with httpx.Client(timeout=30, follow_redirects=False, transport=again) as client:
            connect(Settings(), client, base, args.expected_number, args.apply)
    except httpx.HTTPStatusError as exc:
        # Provider errors and request URLs can contain secrets: print only status.
        print(f"HTTP {exc.response.status_code}: check the saved Meta token and account access.")
        raise SystemExit(1) from None
    except httpx.TransportError as exc:
        # The host name is safe to show; the full URL and headers are not.
        host = exc.request.url.host if exc.request else "the server"
        print(f"Cannot reach {host} from this internet connection. It may be blocked by the")
        print("network, firewall or DNS: try a mobile hotspot, then run this again.")
        raise SystemExit(1) from None
    except SetupError as exc:
        print(exc)
        raise SystemExit(1) from None
    except ValueError:
        # JSON parsing errors can include response content; keep errors generic.
        print(
            "Validation failed. Confirm the expected API number, account IDs and tunnel verification."
        )
        raise SystemExit(1) from None
    except Exception:
        print("Connection check failed. Check the running terminals and your internet connection.")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
