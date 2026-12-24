import json

import httpx
import pytest

from scripts.connect_meta import connect


@pytest.mark.parametrize("host", ["test-connection", "test-connection.z1"])
@pytest.mark.parametrize("apply", [False, True])
def test_callback_checks_phone_and_keeps_auth_off_tunnel(settings, apply, host):
    settings.whatsapp_mode = "meta_cloud"
    settings.whatsapp_phone_number_id = "12345"
    settings.whatsapp_waba_id = "67890"
    settings.whatsapp_api_version = "v25.0"
    base = f"https://{host}.trycloudflare.com"
    mutations = []

    def handler(request):
        if request.url.host.endswith("trycloudflare.com"):
            assert "authorization" not in request.headers
            return httpx.Response(200, text="lets-automation-connection-check")
        if request.url.path.endswith("/phone_numbers"):
            return httpx.Response(200, json={"data": [{"id": "12345"}]})
        if request.url.path.endswith("/subscribed_apps"):
            if request.method == "POST":
                mutations.append(json.loads(request.content))
                return httpx.Response(200, json={"success": True})
            return httpx.Response(
                200, json={"data": [{"override_callback_uri": base + "/webhooks/whatsapp"}]}
            )
        return httpx.Response(200, json={"id": "12345", "display_phone_number": "+1 555 662 0444"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        connect(settings, client, base, "15556620444", apply)
    assert len(mutations) == int(apply)
    if apply:
        assert mutations[0]["override_callback_uri"] == base + "/webhooks/whatsapp"


def test_wrong_sending_number_prevents_subscription(settings):
    settings.whatsapp_mode = "meta_cloud"
    settings.whatsapp_phone_number_id = "12345"
    settings.whatsapp_api_version = "v25.0"

    def handler(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"display_phone_number": "+1 555 662 0444"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="does not match"):
            connect(settings, client, "https://test.trycloudflare.com", "917600240065", True)
