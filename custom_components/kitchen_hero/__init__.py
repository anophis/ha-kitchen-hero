"""Kitchen Hero: shopping lists as to-do lists and the meal plan as a calendar, with Assist sentences."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_TOKEN, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .api import KitchenHeroClient, KitchenHeroError
from .bridge import TodoBridge
from .const import (
    ATTR_ADD_INGREDIENTS_TO,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DATE,
    ATTR_MEAL,
    ATTR_SLOT,
    CONF_BASE_URL,
    CONF_HOUSEHOLD_ID,
    CONF_REMOTE_WEBHOOK_ID,
    DOMAIN,
    SERVICE_PLAN_MEAL,
    SLOTS,
)
from .coordinator import KitchenHeroConfigEntry, KitchenHeroCoordinator
from .push import async_remove_push, async_setup_push
from .voice import async_register_voice

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.CALENDAR, Platform.TODO]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLAN_MEAL_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_DATE): cv.date,
        vol.Optional(ATTR_SLOT, default="dinner"): vol.In(SLOTS),
        vol.Required(ATTR_MEAL): vol.All(cv.string, vol.Length(min=1, max=100)),
        vol.Optional(ATTR_ADD_INGREDIENTS_TO): cv.entity_id,
    }
)


def _client(hass: HomeAssistant, entry: KitchenHeroConfigEntry) -> KitchenHeroClient:
    return KitchenHeroClient(async_get_clientsession(hass), entry.data[CONF_TOKEN], entry.data[CONF_BASE_URL])


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the plan_meal action once."""

    async def plan_meal(call: ServiceCall) -> ServiceResponse:
        entries: list[KitchenHeroConfigEntry] = [e for e in hass.config_entries.async_loaded_entries(DOMAIN)]
        wanted = call.data.get(ATTR_CONFIG_ENTRY_ID)
        if wanted:
            entries = [e for e in entries if e.entry_id == wanted]
        if not entries:
            raise ServiceValidationError("No loaded Kitchen Hero household")
        if len(entries) > 1 and not wanted:
            raise ServiceValidationError("Several Kitchen Hero households: pass config_entry_id")
        coordinator = entries[0].runtime_data
        list_id = coordinator.ingredients_list()
        if target := call.data.get(ATTR_ADD_INGREDIENTS_TO):
            reg = er.async_get(hass).async_get(target)
            prefix = f"{coordinator.household_id}_"
            if reg is None or reg.platform != DOMAIN or not (reg.unique_id or "").startswith(prefix):
                raise ServiceValidationError(f"{target} is not a list of this Kitchen Hero household")
            list_id = reg.unique_id.removeprefix(prefix)
        try:
            result = await coordinator.client.plan_meal(
                coordinator.household_id,
                call.data[ATTR_DATE].isoformat(),
                call.data[ATTR_SLOT],
                call.data[ATTR_MEAL],
                list_id,
            )
        except KitchenHeroError as err:
            raise ServiceValidationError(f"Kitchen Hero: {err}") from err
        await coordinator.async_refresh_changes()
        entry = result.get("entry") or {}
        return {
            "title": entry.get("title"),
            "date": entry.get("date"),
            "slot": entry.get("slot"),
            "recipe_matched": result.get("match") == "recipe",
            "ingredients_added": result.get("ingredientsAdded", 0),
        }

    hass.services.async_register(
        DOMAIN, SERVICE_PLAN_MEAL, plan_meal, schema=PLAN_MEAL_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KitchenHeroConfigEntry) -> bool:
    """Load the household, then the entities, push updates and voice sentences."""
    coordinator = KitchenHeroCoordinator(hass, entry, _client(hass, entry), entry.data[CONF_HOUSEHOLD_ID])
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_setup_push(hass, entry)
    for unregister in async_register_voice(hass, coordinator):
        entry.async_on_unload(unregister)
    TodoBridge(hass, entry, coordinator).async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KitchenHeroConfigEntry) -> bool:
    """Unload platforms; the webhook and sentence triggers go with async_on_unload."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: KitchenHeroConfigEntry) -> None:
    """Stop pushes for good: delete the API webhook and the Nabu Casa cloudhook."""
    if remote_id := entry.data.get(CONF_REMOTE_WEBHOOK_ID):
        try:
            await _client(hass, entry).delete_webhook(entry.data[CONF_HOUSEHOLD_ID], remote_id)
        except KitchenHeroError as err:
            _LOGGER.debug("Could not delete the push registration: %s", err)
    await async_remove_push(hass, entry)
