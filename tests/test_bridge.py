"""Bridge from other to-do lists (e.g. Alexa's) into the household."""

from collections.abc import Iterator
from datetime import date, timedelta

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.config_entries import ConfigFlow
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    MockPlatform,
    mock_config_flow,
    mock_integration,
    mock_platform,
)

from custom_components.kitchen_hero.bridge import capitalize_words, default_meal_time
from custom_components.kitchen_hero.const import (
    CONF_BRIDGE_MEAL_SOURCE,
    CONF_BRIDGE_SHOPPING_SOURCE,
    CONF_BRIDGE_SHOPPING_TARGET,
)
from custom_components.kitchen_hero.meals import split_meal

TODAY = date(2026, 12, 13)  # a Sunday


def test_split_meal() -> None:
    assert split_meal("lasagne für morgen abend", TODAY) == ("Lasagne", TODAY + timedelta(days=1), "dinner")
    assert split_meal("Spaghetti Carbonara am Freitag zum Mittagessen", TODAY) == (
        "Spaghetti Carbonara",
        date(2026, 12, 18),
        "lunch",
    )
    assert split_meal("pizza am stiel", TODAY) == ("Pizza am stiel", None, None)
    assert split_meal("Gans am 24.12.", TODAY) == ("Gans", date(2026, 12, 24), None)
    assert split_meal("Chili", TODAY) == ("Chili", None, None)
    assert split_meal("Rührei morgen früh", TODAY) == ("Rührei", TODAY + timedelta(days=1), "breakfast")


def test_capitalize_words() -> None:
    assert capitalize_words("zwei liter milch") == "Zwei Liter Milch"
    assert capitalize_words("Persil 4in1  bio") == "Persil 4in1 Bio"


def test_default_meal_time() -> None:
    assert default_meal_time(TODAY, 12, None, None) == (TODAY, "dinner")
    assert default_meal_time(TODAY, 19, None, None) == (TODAY + timedelta(days=1), "dinner")
    assert default_meal_time(TODAY, 19, None, "breakfast") == (TODAY + timedelta(days=1), "breakfast")
    assert default_meal_time(TODAY, 19, TODAY, None) == (TODAY, "dinner")


class InboxList(TodoListEntity):
    """In-memory to-do list standing in for Alexa's lists."""

    _attr_supported_features = TodoListEntityFeature.CREATE_TODO_ITEM | TodoListEntityFeature.DELETE_TODO_ITEM

    def __init__(self, name: str) -> None:
        self._attr_name = name
        self._attr_unique_id = name
        self._attr_todo_items = []
        self._n = 0

    async def async_create_todo_item(self, item: TodoItem) -> None:
        self._n += 1
        self._attr_todo_items = [
            *self._attr_todo_items,
            TodoItem(uid=f"u{self._n}", summary=item.summary, status=TodoItemStatus.NEEDS_ACTION),
        ]
        self.async_write_ha_state()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        self._attr_todo_items = [i for i in self._attr_todo_items if i.uid not in uids]
        self.async_write_ha_state()


class InboxFlow(ConfigFlow):
    VERSION = 1


@pytest.fixture
def inbox_flow() -> Iterator[None]:
    with mock_config_flow("inbox", InboxFlow):
        yield


async def _setup_sources(hass: HomeAssistant) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    assert await async_setup_component(hass, "homeassistant", {})

    async def setup_entry(hass, entry):
        await hass.config_entries.async_forward_entry_setups(entry, [Platform.TODO])
        return True

    async def setup_todo(hass, entry, async_add_entities):
        async_add_entities([InboxList("Alexa Einkauf"), InboxList("Alexa Essen")])

    mock_integration(hass, MockModule("inbox", async_setup_entry=setup_entry))
    mock_platform(hass, "inbox.todo", MockPlatform(async_setup_entry=setup_todo))
    mock_platform(hass, "inbox.config_flow", None)
    entry = MockConfigEntry(domain="inbox")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _add(hass: HomeAssistant, entity_id: str, text: str) -> None:
    await hass.services.async_call("todo", "add_item", {"entity_id": entity_id, "item": text}, blocking=True)


async def _open(hass: HomeAssistant, entity_id: str) -> list[str]:
    result = await hass.services.async_call(
        "todo", "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    return [i["summary"] for i in result[entity_id]["items"]]


async def test_bridge_moves_items(hass: HomeAssistant, fake_api, config_entry, inbox_flow) -> None:
    await _setup_sources(hass)
    shopping, meals = "todo.alexa_einkauf", "todo.alexa_essen"
    assert hass.states.get(shopping) is not None
    await _add(hass, shopping, "Butter")  # already there before setup: taken over at start

    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry,
        options={
            CONF_BRIDGE_SHOPPING_SOURCE: shopping,
            CONF_BRIDGE_SHOPPING_TARGET: "L2",
            CONF_BRIDGE_MEAL_SOURCE: meals,
        },
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert ("add_item", ("L2", "Butter")) in fake_api.calls
    assert await _open(hass, shopping) == []

    await _add(hass, shopping, "2 liter milch")
    await hass.async_block_till_done()
    assert ("add_item", ("L2", "2 Liter Milch")) in fake_api.calls
    assert await _open(hass, shopping) == []
    assert [i["name"] for i in fake_api.items_["L2"]] == ["Butter", "2 Liter Milch"]

    await _add(hass, meals, "lasagne für morgen abend")
    await hass.async_block_till_done()
    tomorrow = config_entry.runtime_data.today() + timedelta(days=1)
    assert ("plan_meal", (tomorrow.isoformat(), "dinner", "Lasagne", None)) in fake_api.calls
    assert await _open(hass, meals) == []


async def test_bridge_keeps_item_when_api_fails(hass: HomeAssistant, fake_api, config_entry, inbox_flow) -> None:
    from custom_components.kitchen_hero.api import KitchenHeroError

    await _setup_sources(hass)
    shopping = "todo.alexa_einkauf"
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, options={CONF_BRIDGE_SHOPPING_SOURCE: shopping})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    original = fake_api.add_item

    async def broken(*args, **kwargs):
        raise KitchenHeroError("down")

    fake_api.add_item = broken
    await _add(hass, shopping, "Eier")
    await hass.async_block_till_done()
    assert await _open(hass, shopping) == ["Eier"]  # stays until the API works again

    fake_api.add_item = original
    bridge_moved = await _sync(hass, config_entry, shopping)
    assert bridge_moved == 1
    assert ("add_item", ("L1", "Eier")) in fake_api.calls  # no target option: first list
    assert await _open(hass, shopping) == []


async def _sync(hass: HomeAssistant, config_entry, source: str) -> int:
    from custom_components.kitchen_hero.bridge import TodoBridge

    bridge = TodoBridge(hass, config_entry, config_entry.runtime_data)
    moved = await bridge.async_sync(source)
    await hass.async_block_till_done()
    return moved
