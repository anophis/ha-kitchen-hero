"""Config flow: API base URL and a personal access token."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_TOKEN
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import KitchenHeroAuthError, KitchenHeroClient, KitchenHeroError, Me
from .const import (
    CONF_BASE_URL,
    CONF_BRIDGE_MEAL_SOURCE,
    CONF_BRIDGE_SHOPPING_SOURCE,
    CONF_BRIDGE_SHOPPING_TARGET,
    CONF_HOUSEHOLD_ID,
    CONF_INGREDIENTS_LIST,
    CONF_USER_ID,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

REQUIRED_SCOPES = {"household:read", "lists:read", "lists:write", "mealplan:read"}
NO_LIST = "none"
SECTION_SHOPPING = "shopping"
SECTION_MEALS = "meals"
# Lists offered as sources: the to-do lists of the Alexa Devices integration.
ALEXA_PLATFORM = "alexa_devices"

TOKEN_SCHEMA = vol.Schema({vol.Required(CONF_TOKEN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))})
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_BASE_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
        vol.Required(CONF_TOKEN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    }
)


class KitchenHeroConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry per user and household."""

    VERSION = 1

    async def _check(self, token: str, base_url: str) -> tuple[Me | None, dict[str, str]]:
        token = token.strip()
        if not token.startswith("kh_pat_"):
            return None, {"base": "invalid_token"}
        client = KitchenHeroClient(async_get_clientsession(self.hass), token, base_url)
        try:
            me = await client.me()
        except KitchenHeroAuthError:
            return None, {"base": "invalid_auth"}
        except KitchenHeroError:
            _LOGGER.debug("Cannot reach the API", exc_info=True)
            return None, {"base": "cannot_connect"}
        missing = REQUIRED_SCOPES - set(me.scopes)
        if missing:
            self._missing = ", ".join(sorted(missing))
            return None, {"base": "missing_scopes"}
        return me, {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the token."""
        errors: dict[str, str] = {}
        self._missing = ""
        if user_input is not None:
            base_url = user_input[CONF_BASE_URL].strip().rstrip("/")
            if not base_url.startswith("https://"):
                return self.async_show_form(
                    step_id="user",
                    data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
                    errors={CONF_BASE_URL: "https_required"},
                    description_placeholders={"missing": ""},
                )
            me, errors = await self._check(user_input[CONF_TOKEN], base_url)
            if me is not None:
                await self.async_set_unique_id(f"{me.uid}_{me.household_id}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=me.household_name,
                    data={
                        CONF_TOKEN: user_input[CONF_TOKEN].strip(),
                        CONF_BASE_URL: base_url,
                        CONF_HOUSEHOLD_ID: me.household_id,
                        CONF_USER_ID: me.uid,
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input or {}),
            errors=errors,
            description_placeholders={"missing": self._missing},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The token stopped working (revoked, expired, unused for 90 days)."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for a new token of the same user and household."""
        errors: dict[str, str] = {}
        self._missing = ""
        entry = self._get_reauth_entry()
        if user_input is not None:
            me, errors = await self._check(user_input[CONF_TOKEN], entry.data[CONF_BASE_URL])
            if me is not None:
                await self.async_set_unique_id(f"{me.uid}_{me.household_id}")
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                # A new token has no webhooks yet: drop the old push registration so setup creates one.
                data = {
                    k: v
                    for k, v in entry.data.items()
                    if k not in ("remote_webhook_id", "remote_webhook_url", "webhook_secret")
                }
                data[CONF_TOKEN] = user_input[CONF_TOKEN].strip()
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=TOKEN_SCHEMA,
            errors=errors,
            description_placeholders={"household": entry.title, "missing": self._missing},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> KitchenHeroOptionsFlow:
        """Options: where a planned recipe's ingredients go."""
        return KitchenHeroOptionsFlow()


class KitchenHeroOptionsFlow(OptionsFlowWithReload):
    """Shopping: Alexa list -> Kitchen Hero list. Meals: Alexa list, and the list for a recipe's ingredients."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        coordinator = self.config_entry.runtime_data
        try:  # fresh, so a list created a moment ago is offered
            lists = {lst["id"]: lst for lst in await coordinator.client.lists(coordinator.household_id)}
        except KitchenHeroError:
            lists = dict(coordinator.data.lists) if coordinator.data else {}
        options = self.config_entry.options
        sources = self._source_lists(options)
        errors: dict[str, str] = {}
        if user_input is not None:
            shopping_in = user_input.get(SECTION_SHOPPING, {})
            meals_in = user_input.get(SECTION_MEALS, {})
            shopping = _value(shopping_in.get(CONF_BRIDGE_SHOPPING_SOURCE))
            meal = _value(meals_in.get(CONF_BRIDGE_MEAL_SOURCE))
            if shopping and meal and shopping == meal:
                errors["base"] = "same_source"
            else:
                data: dict[str, Any] = {
                    CONF_INGREDIENTS_LIST: _value(meals_in.get(CONF_INGREDIENTS_LIST)),
                    CONF_BRIDGE_SHOPPING_TARGET: _value(shopping_in.get(CONF_BRIDGE_SHOPPING_TARGET)),
                }
                if shopping:
                    data[CONF_BRIDGE_SHOPPING_SOURCE] = shopping
                if meal:
                    data[CONF_BRIDGE_MEAL_SOURCE] = meal
                return self.async_create_entry(data=data)

        off = SelectOptionDict(value=NO_LIST, label="—")
        kh_options = [SelectOptionDict(value=i, label=lst.get("name") or i) for i, lst in lists.items()]
        source_select = _dropdown([off, *[SelectOptionDict(value=e, label=n) for e, n in sources.items()]])
        target = options.get(CONF_BRIDGE_SHOPPING_TARGET)
        if target not in lists:
            target = next(iter(lists), NO_LIST)
        ingredients = options.get(CONF_INGREDIENTS_LIST)
        schema = vol.Schema(
            {
                vol.Required(SECTION_SHOPPING): section(
                    vol.Schema(
                        {
                            vol.Required(
                                CONF_BRIDGE_SHOPPING_SOURCE,
                                default=_in(options.get(CONF_BRIDGE_SHOPPING_SOURCE), sources),
                            ): source_select,
                            vol.Required(CONF_BRIDGE_SHOPPING_TARGET, default=target): _dropdown(kh_options),
                        }
                    )
                ),
                vol.Required(SECTION_MEALS): section(
                    vol.Schema(
                        {
                            vol.Required(
                                CONF_BRIDGE_MEAL_SOURCE, default=_in(options.get(CONF_BRIDGE_MEAL_SOURCE), sources)
                            ): source_select,
                            vol.Required(CONF_INGREDIENTS_LIST, default=_in(ingredients, lists)): _dropdown(
                                [off, *kh_options]
                            ),
                        }
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    def _source_lists(self, options: Mapping[str, Any]) -> dict[str, str]:
        """Alexa's lists by entity id, named as in the Alexa app; a source chosen earlier stays selectable."""
        registry = er.async_get(self.hass)
        devices = dr.async_get(self.hass)
        found: dict[str, str] = {}
        for entry in registry.entities.values():
            if entry.domain != "todo" or entry.platform != ALEXA_PLATFORM or entry.disabled_by:
                continue
            found[entry.entity_id] = self._list_name(entry, devices)
        for key in (CONF_BRIDGE_SHOPPING_SOURCE, CONF_BRIDGE_MEAL_SOURCE):
            if (entity_id := options.get(key)) and entity_id not in found:
                state = self.hass.states.get(entity_id)
                found[entity_id] = state.name if state else entity_id
        return dict(sorted(found.items(), key=lambda kv: kv[1].lower()))

    def _list_name(self, entry: er.RegistryEntry, devices: dr.DeviceRegistry) -> str:
        if entry.name or entry.original_name:
            return str(entry.name or entry.original_name)
        state = self.hass.states.get(entry.entity_id)
        name = state.name if state else entry.entity_id
        device = devices.async_get(entry.device_id) if entry.device_id else None
        prefix = (device.name_by_user or device.name or "") if device else ""
        if prefix and name.startswith(prefix):
            name = name[len(prefix) :].strip() or name
        return name


def _dropdown(options: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))


def _value(value: str | None) -> str | None:
    return None if not value or value == NO_LIST else value


def _in(value: str | None, allowed: Mapping[str, Any]) -> str:
    return value if value in allowed else NO_LIST
