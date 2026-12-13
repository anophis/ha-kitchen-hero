"""Setup, to-do lists, calendar, the plan_meal action and incremental refresh."""

from datetime import date, datetime, timedelta

from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kitchen_hero.api import KitchenHeroAuthError
from custom_components.kitchen_hero.const import DOMAIN


async def setup(hass: HomeAssistant, config_entry) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()


def todo_entity(hass: HomeAssistant, list_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"Hh7kQ2mZpX4rT9sLwV1c_{list_id}")
    assert entity_id
    return entity_id


async def test_setup_creates_entities(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    einkauf = hass.states.get(todo_entity(hass, "L1"))
    assert einkauf.name == "Einkauf"
    assert einkauf.state == "1"  # open items
    assert hass.states.get(todo_entity(hass, "L2")).state == "0"
    cal = [s for s in hass.states.async_all("calendar")]
    assert len(cal) == 1


async def test_auth_failure_starts_reauth(hass: HomeAssistant, fake_api, config_entry) -> None:
    async def denied(hid):
        raise KitchenHeroAuthError("revoked", 401)

    fake_api.household = denied
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())


async def test_todo_items(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    entity_id = todo_entity(hass, "L1")
    items = await hass.services.async_call(
        TODO_DOMAIN, "get_items", {}, target={"entity_id": entity_id}, blocking=True, return_response=True
    )
    summaries = {i["summary"]: i["status"] for i in items[entity_id]["items"]}
    assert summaries == {"2 l Milch": "needs_action", "Brot": "completed"}

    await hass.services.async_call(
        TODO_DOMAIN, "add_item", {"item": "3 Eier"}, target={"entity_id": entity_id}, blocking=True
    )
    assert ("add_item", ("L1", "3 Eier")) in fake_api.calls
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "2"

    await hass.services.async_call(
        TODO_DOMAIN,
        "update_item",
        {"item": "2 l Milch", "status": "completed"},
        target={"entity_id": entity_id},
        blocking=True,
    )
    assert ("update_item", ("L1", "I1", {"checked": True})) in fake_api.calls

    await hass.services.async_call(
        TODO_DOMAIN,
        "update_item",
        {"item": "Brot", "rename": "Vollkornbrot"},
        target={"entity_id": entity_id},
        blocking=True,
    )
    assert (
        "update_item",
        ("L1", "I2", {"checked": True, "name": "Vollkornbrot", "quantity": None, "unit": None}),
    ) in fake_api.calls

    await hass.services.async_call(
        TODO_DOMAIN, "remove_completed_items", {}, target={"entity_id": entity_id}, blocking=True
    )
    assert ("delete_item", ("L1", "I1")) in fake_api.calls
    assert ("delete_item", ("L1", "I2")) in fake_api.calls
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "1"


async def test_push_refresh_picks_up_other_changes(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    entity_id = todo_entity(hass, "L2")
    await fake_api.add_item("h", "L2", "Zahnpasta")  # someone else, in the app
    await config_entry.runtime_data.async_refresh_changes()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "1"


async def test_new_and_removed_lists(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    del fake_api.lists_["L2"]
    fake_api.lists_["L3"] = {"id": "L3", "name": "Baumarkt"}
    fake_api.items_["L3"] = []
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("todo", DOMAIN, "Hh7kQ2mZpX4rT9sLwV1c_L2") is None
    assert hass.states.get(todo_entity(hass, "L3")).name == "Baumarkt"


async def test_calendar(hass: HomeAssistant, fake_api, config_entry) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    await setup(hass, config_entry)
    cal = hass.states.async_all("calendar")[0].entity_id
    today = date.today()
    events = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "start_date_time": datetime.combine(today, datetime.min.time()).isoformat(),
            "end_date_time": datetime.combine(today + timedelta(days=1), datetime.min.time()).isoformat(),
        },
        target={"entity_id": cal},
        blocking=True,
        return_response=True,
    )
    assert [e["summary"] for e in events[cal]["events"]] == ["Lasagne"]
    assert events[cal]["events"][0]["start"].endswith("18:00:00+01:00")

    tomorrow = today + timedelta(days=1)
    await hass.services.async_call(
        "calendar",
        "create_event",
        {
            "summary": "Pizza",
            "start_date_time": f"{tomorrow.isoformat()} 12:00:00",
            "end_date_time": f"{tomorrow.isoformat()} 13:00:00",
        },
        target={"entity_id": cal},
        blocking=True,
    )
    assert ("plan_meal", (tomorrow.isoformat(), "lunch", "Pizza", None)) in fake_api.calls


async def test_plan_meal_action(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    result = await hass.services.async_call(
        DOMAIN,
        "plan_meal",
        {"date": "2026-12-24", "slot": "dinner", "meal": "Gans", "add_ingredients_to": todo_entity(hass, "L1")},
        blocking=True,
        return_response=True,
    )
    assert result == {
        "title": "Gans",
        "date": "2026-12-24",
        "slot": "dinner",
        "recipe_matched": False,
        "ingredients_added": 0,
    }
    assert ("plan_meal", ("2026-12-24", "dinner", "Gans", "L1")) in fake_api.calls


async def test_options_ingredients_list(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"shopping": {"bridge_shopping_target": "L1"}, "meals": {"ingredients_list": "L2"}}
    )
    await hass.async_block_till_done()
    assert config_entry.options == {"ingredients_list": "L2", "bridge_shopping_target": "L1"}
    assert config_entry.runtime_data.ingredients_list() == "L2"


async def test_options_bridge(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    registry = er.async_get(hass)
    registry.async_get_or_create("todo", "alexa_devices", "shop", suggested_object_id="alexa_shopping")
    registry.async_get_or_create(
        "todo", "alexa_devices", "meals", suggested_object_id="alexa_meals", original_name="Essensplan"
    )
    hass.states.async_set("todo.alexa_shopping", "0", {"friendly_name": "Shopping list"})
    fake_api.lists_["L3"] = {"id": "L3", "name": "Neu"}  # created after setup: offered at once
    fake_api.items_["L3"] = []

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    shopping_schema = result["data_schema"].schema["shopping"].schema.schema
    [source_key] = [k for k in shopping_schema if k == "bridge_shopping_source"]
    labels = {o["value"]: o["label"] for o in shopping_schema[source_key].config["options"]}
    assert labels == {"none": "—", "todo.alexa_meals": "Essensplan", "todo.alexa_shopping": "Shopping list"}
    [target_key] = [k for k in shopping_schema if k == "bridge_shopping_target"]
    assert "L3" in [o["value"] for o in shopping_schema[target_key].config["options"]]
    assert not [e for e in labels if e.startswith("todo.einkauf")]  # own lists are no source
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "shopping": {"bridge_shopping_source": "todo.alexa_shopping", "bridge_shopping_target": "L2"},
            "meals": {"bridge_meal_source": "todo.alexa_shopping", "ingredients_list": "none"},
        },
    )
    assert result["errors"] == {"base": "same_source"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "shopping": {"bridge_shopping_source": "todo.alexa_shopping", "bridge_shopping_target": "L2"},
            "meals": {"bridge_meal_source": "todo.alexa_meals", "ingredients_list": "none"},
        },
    )
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    assert config_entry.options == {
        "ingredients_list": None,
        "bridge_shopping_target": "L2",
        "bridge_shopping_source": "todo.alexa_shopping",
        "bridge_meal_source": "todo.alexa_meals",
    }


async def test_unload(hass: HomeAssistant, fake_api, config_entry) -> None:
    await setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED
