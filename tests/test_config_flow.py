"""Config and reauth flow."""

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.kitchen_hero.api import KitchenHeroAuthError, KitchenHeroError, Me
from custom_components.kitchen_hero.const import DOMAIN

from .conftest import BASE_URL, HID, TOKEN, UID


async def test_user_flow(hass: HomeAssistant, fake_api) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"base_url": BASE_URL + "/", "token": f"  {TOKEN} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Familie"
    assert result["data"]["token"] == TOKEN
    assert result["data"]["household_id"] == HID
    assert result["result"].unique_id == f"{UID}_{HID}"


async def test_user_flow_errors(hass: HomeAssistant, fake_api) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"base_url": "http://plain.example", "token": TOKEN}
    )
    assert result["errors"] == {"base_url": "https_required"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": BASE_URL, "token": "abc"})
    assert result["errors"] == {"base": "invalid_token"}

    async def bad_auth():
        raise KitchenHeroAuthError("nope", 401)

    fake_api.me = bad_auth
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": BASE_URL, "token": TOKEN})
    assert result["errors"] == {"base": "invalid_auth"}

    async def down():
        raise KitchenHeroError("down")

    fake_api.me = down
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": BASE_URL, "token": TOKEN})
    assert result["errors"] == {"base": "cannot_connect"}

    async def narrow():
        return Me(UID, "Anna", HID, "Familie", ["lists:read"])

    fake_api.me = narrow
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": BASE_URL, "token": TOKEN})
    assert result["errors"] == {"base": "missing_scopes"}
    assert "lists:write" in result["description_placeholders"]["missing"]


async def test_already_configured(hass: HomeAssistant, fake_api, config_entry) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": BASE_URL, "token": TOKEN})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant, fake_api, config_entry) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"token": "kh_pat_new"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data["token"] == "kh_pat_new"


async def test_reauth_other_account(hass: HomeAssistant, fake_api, config_entry) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    async def other():
        return Me(
            "someone-else", "Bob", HID, "Familie", ["household:read", "lists:read", "lists:write", "mealplan:read"]
        )

    fake_api.me = other
    result = await config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"token": "kh_pat_new"})
    assert result["reason"] == "wrong_account"
