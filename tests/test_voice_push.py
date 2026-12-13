"""Assist sentences and the push webhook."""

import base64
from datetime import timedelta
import hashlib
import hmac
import json
import time

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.kitchen_hero.const import CONF_WEBHOOK_SECRET


async def setup(hass: HomeAssistant, config_entry) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.language = "de"
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()


async def say(hass: HomeAssistant, text: str) -> str:
    result = await hass.services.async_call(
        "conversation", "process", {"text": text, "language": "de"}, blocking=True, return_response=True
    )
    return result["response"]["speech"]["plain"]["speech"]


async def test_plan_and_ask_by_voice(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    tomorrow = coordinator.today() + timedelta(days=1)

    answer = await say(hass, "Plane Spaghetti Carbonara für morgen Abend")
    assert ("plan_meal", (tomorrow.isoformat(), "dinner", "Spaghetti Carbonara", None)) in fake_api.calls
    assert answer == "Spaghetti Carbonara ist morgen zum Abendessen eingeplant."

    await coordinator.async_refresh_changes()
    await hass.async_block_till_done()
    assert await say(hass, "Was gibt es morgen") == "Morgen gibt es zum Abendessen Spaghetti Carbonara."
    assert await say(hass, "Was gibt es heute zu essen") == "Heute gibt es zum Abendessen Lasagne."
    assert await say(hass, "was gibt es übermorgen") == "Für übermorgen ist noch nichts geplant."


async def test_webhook_triggers_refresh(hass: HomeAssistant, fake_api, config_entry, hass_client_no_auth) -> None:
    await setup(hass, config_entry)
    secret = "whsec_" + base64.b64encode(b"s" * 32).decode()
    hass.config_entries.async_update_entry(config_entry, data={**config_entry.data, CONF_WEBHOOK_SECRET: secret})
    webhook_id = config_entry.data["webhook_id"]
    client = await hass_client_no_auth()

    await fake_api.add_item("h", "L2", "Seife")
    body = json.dumps({"type": "changes.available", "data": {"cursor": "1"}}).encode()
    resp = await client.post(f"/api/webhook/{webhook_id}", data=body)
    assert resp.status == 401  # unsigned
    await hass.async_block_till_done()
    todo = [s for s in hass.states.async_all("todo") if s.name == "Drogerie"][0]
    assert todo.state == "0"

    ts = str(int(time.time()))
    sig = base64.b64encode(hmac.new(b"s" * 32, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    resp = await client.post(
        f"/api/webhook/{webhook_id}",
        data=body,
        headers={"webhook-id": "msg_1", "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"},
    )
    assert resp.status == 204
    await hass.async_block_till_done()
    assert hass.states.get(todo.entity_id).state == "1"


async def test_builtin_add_to_list(hass: HomeAssistant, fake_api, config_entry) -> None:
    """Assist's own sentence adds to the list by its name, no device prefix needed."""
    await setup(hass, config_entry)
    assert await async_setup_component(hass, "todo", {})
    await say(hass, "Füge Eier zu Einkauf hinzu")
    assert ("add_item", ("L1", "Eier")) in fake_api.calls


async def test_cloud_push_mock_request(hass: HomeAssistant, fake_api, config_entry) -> None:
    """Home Assistant Cloud hands the webhook a MockRequest (text(), no read())."""
    from homeassistant.components import webhook
    from homeassistant.util.aiohttp import MockRequest

    await setup(hass, config_entry)
    secret = "whsec_" + base64.b64encode(b"s" * 32).decode()
    hass.config_entries.async_update_entry(config_entry, data={**config_entry.data, CONF_WEBHOOK_SECRET: secret})
    await fake_api.add_item("h", "L2", "Seife")
    body = json.dumps({"type": "changes.available", "data": {"cursor": "1"}}).encode()
    ts = str(int(time.time()))
    sig = base64.b64encode(hmac.new(b"s" * 32, f"msg_2.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    request = MockRequest(
        content=body,
        mock_source="cloud",
        method="POST",
        headers={"webhook-id": "msg_2", "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"},
    )
    resp = await webhook.async_handle_webhook(hass, config_entry.data["webhook_id"], request)
    assert resp.status == 204
    await hass.async_block_till_done()
    todo = [s for s in hass.states.async_all("todo") if s.name == "Drogerie"][0]
    assert todo.state == "1"
