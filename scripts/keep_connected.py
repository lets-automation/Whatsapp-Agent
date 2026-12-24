"""Docker: keep Meta's webhook pointed at the current tunnel address.

A free tunnel gets a new address each time it starts, for example after a reboot.
/tmp/connected exists while WhatsApp is connected; the container's health check reads it.
"""

import argparse
import time
from pathlib import Path

import httpx

from app.config import Settings
from app.logs import logger, setup, where
from app.whatsapp import refused
from scripts.connect_meta import SetupError, connect

FLAG = Path("/tmp/connected")


def step(client, metrics, connected, number, apply, flag=FLAG):
    """One check. Returns (address Meta now uses or "", seconds until the next check)."""
    try:
        name = client.get(metrics + "/quicktunnel").raise_for_status().json().get("hostname")
    except (httpx.HTTPError, ValueError, AttributeError):
        name = ""
    if not name:
        # The tunnel is restarting. Its next address may be new, so look again soon.
        return connected, 3
    base = "https://" + name
    if base == connected:
        return connected, 15
    flag.unlink(missing_ok=True)
    try:
        connect(Settings(), client, base, number, apply)
    except httpx.HTTPStatusError as exc:
        logger.error("WhatsApp is not connected: {}", refused(exc.response))
        return "", 60
    except httpx.HTTPError as exc:
        # Usual for the first seconds of a new address; may also be a blocked network.
        host = exc.request.url.host
        logger.warning("Cannot reach {} yet ({}), trying again", host, type(exc).__name__)
        return "", 5
    except SetupError as exc:
        logger.error("WhatsApp is not connected: {}", exc)
        return "", 15
    except Exception as exc:
        logger.error("WhatsApp is not connected: {}", where(exc))
        return "", 60
    logger.info("WhatsApp connected through {}", base)
    flag.touch()
    return base, 15


def token_expired(client, settings) -> bool:
    """True only when Meta says so; a network problem is not an expired token."""
    url = f"https://graph.facebook.com/{settings.whatsapp_api_version}/{settings.whatsapp_phone_number_id}"
    bearer = "Bearer " + settings.whatsapp_access_token.get_secret_value()
    try:
        reply = client.get(url, params={"fields": "id"}, headers={"Authorization": bearer})
    except httpx.HTTPError:
        return False
    return reply.status_code == 401


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-number")
    parser.add_argument("--check-token", action="store_true", help="Exit 1 if it has expired")
    parser.add_argument("--metrics", default="http://tunnel:2000")
    parser.add_argument("--check-only", action="store_true", help="Verify without changing Meta")
    args = parser.parse_args()
    if args.check_token:
        with httpx.Client(timeout=15) as client:
            raise SystemExit(token_expired(client, Settings()))
    if not args.expected_number:
        parser.error("--expected-number is required")
    # Console only: the log file belongs to the agent.
    setup(Settings().model_copy(update={"log_to_file": False}))
    FLAG.unlink(missing_ok=True)
    connected = ""
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        while True:
            connected, wait = step(
                client, args.metrics, connected, args.expected_number, not args.check_only
            )
            time.sleep(wait)


if __name__ == "__main__":
    main()
