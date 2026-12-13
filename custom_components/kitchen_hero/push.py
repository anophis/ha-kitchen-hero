"""Push updates: a Home Assistant webhook, reachable through Nabu Casa, registered with the API.

The API signs every delivery with Standard Webhooks (HMAC-SHA256 over "<id>.<timestamp>.<body>"). The body only
says that changes are available; the integration then reads the change feed with its token, so a forged
delivery can at worst trigger an extra refresh. Signatures are still checked to drop those cheaply.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from typing import Any

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.core import HomeAssistant, callback

from .api import KitchenHeroError
from .const import (
    CONF_REMOTE_WEBHOOK_ID,
    CONF_REMOTE_WEBHOOK_URL,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_SECRET,
    WEBHOOK_TOLERANCE_SECONDS,
)
from .coordinator import KitchenHeroConfigEntry

_LOGGER = logging.getLogger(__name__)


def verify_signature(secret: str, msg_id: str, timestamp: str, body: bytes, signature_header: str) -> bool:
    """Standard Webhooks check, including the timestamp tolerance."""
    if not (secret.startswith("whsec_") and msg_id and timestamp and signature_header):
        return False
    try:
        ts = int(timestamp)
        key = base64.b64decode(secret.removeprefix("whsec_"))
    except ValueError:
        return False
    if abs(time.time() - ts) > WEBHOOK_TOLERANCE_SECONDS:
        return False
    signed = msg_id.encode() + b"." + timestamp.encode() + b"." + body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    for candidate in signature_header.split():
        version, _, value = candidate.partition(",")
        if version == "v1" and hmac.compare_digest(value, expected):
            return True
    return False


async def async_setup_push(hass: HomeAssistant, entry: KitchenHeroConfigEntry) -> None:
    """Register the local webhook and, with Nabu Casa, make sure the API pushes to its cloudhook."""
    coordinator = entry.runtime_data
    webhook_id = entry.data.get(CONF_WEBHOOK_ID)
    if not webhook_id:
        webhook_id = webhook.async_generate_id()
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_WEBHOOK_ID: webhook_id})

    async def handle(hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        # Pushes through Home Assistant Cloud arrive as a MockRequest, which has text() but no read().
        body = (await request.text()).encode()
        secret = entry.data.get(CONF_WEBHOOK_SECRET) or ""
        if not verify_signature(
            secret,
            request.headers.get("webhook-id", ""),
            request.headers.get("webhook-timestamp", ""),
            body,
            request.headers.get("webhook-signature", ""),
        ):
            _LOGGER.debug("Dropped a push with a missing or invalid signature")
            return web.Response(status=401)
        hass.async_create_task(coordinator.async_refresh_changes())
        return web.Response(status=204)

    webhook.async_register(hass, "kitchen_hero", "Kitchen Hero", webhook_id, handle, allowed_methods=["POST"])
    entry.async_on_unload(lambda: webhook.async_unregister(hass, webhook_id))

    if "cloud" not in hass.config.components:
        _LOGGER.info("Kitchen Hero: Home Assistant Cloud is not set up, using polling only")
        return
    # Imported lazily: the cloud component pulls in many dependencies and is optional.
    from homeassistant.components import cloud  # noqa: PLC0415

    @callback
    def cloud_changed(state: Any) -> None:
        if state is cloud.CloudConnectionState.CLOUD_CONNECTED:
            hass.async_create_task(_async_ensure_remote(hass, entry, webhook_id))

    entry.async_on_unload(cloud.async_listen_connection_change(hass, cloud_changed))
    if cloud.async_active_subscription(hass) and cloud.async_is_connected(hass):
        await _async_ensure_remote(hass, entry, webhook_id)


async def _async_ensure_remote(hass: HomeAssistant, entry: KitchenHeroConfigEntry, webhook_id: str) -> None:
    """Create the cloudhook and the API webhook once; repair them when one side lost its half."""
    from homeassistant.components import cloud  # noqa: PLC0415

    coordinator = entry.runtime_data
    client, hid = coordinator.client, coordinator.household_id
    try:
        url = await cloud.async_get_or_create_cloudhook(hass, webhook_id)
    except Exception as err:  # noqa: BLE001 - cloud raises several types; polling still works
        _LOGGER.warning("Kitchen Hero: could not create a Nabu Casa webhook, using polling only: %s", err)
        return
    try:
        existing = {w["id"]: w for w in await client.webhooks(hid)}
        remote_id = entry.data.get(CONF_REMOTE_WEBHOOK_ID)
        current = existing.get(remote_id) if remote_id else None
        healthy = (
            current is not None
            and current.get("enabled", True)
            and entry.data.get(CONF_REMOTE_WEBHOOK_URL) == url
            and entry.data.get(CONF_WEBHOOK_SECRET)
        )
        if healthy:
            return
        if current is not None:
            await client.delete_webhook(hid, current["id"])
        created, secret = await client.create_webhook(hid, url)
    except KitchenHeroError as err:
        _LOGGER.warning("Kitchen Hero: could not register push updates, using polling only: %s", err)
        return
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_REMOTE_WEBHOOK_ID: created["id"],
            CONF_REMOTE_WEBHOOK_URL: url,
            CONF_WEBHOOK_SECRET: secret,
        },
    )
    _LOGGER.info("Kitchen Hero: push updates enabled")


async def async_remove_push(hass: HomeAssistant, entry: KitchenHeroConfigEntry) -> None:
    """On removing the entry: delete the API webhook and the cloudhook (best effort)."""
    webhook_id = entry.data.get(CONF_WEBHOOK_ID)
    if webhook_id and "cloud" in hass.config.components:
        from homeassistant.components import cloud  # noqa: PLC0415

        try:
            await cloud.async_delete_cloudhook(hass, webhook_id)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Cloudhook already gone")
