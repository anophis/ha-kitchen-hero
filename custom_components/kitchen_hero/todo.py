"""Every Kitchen Hero shopping list as a to-do list.

Assist's built-in "add X to my <list> list" works on these entities without extra sentences.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import KitchenHeroError
from .const import DOMAIN
from .coordinator import KitchenHeroConfigEntry, KitchenHeroCoordinator
from .entity import KitchenHeroEntity

PARALLEL_UPDATES = 0


def format_quantity(quantity: float | None) -> str:
    """2.0 -> "2", 0.5 -> "0,5" style is left to the user; use a dot-free short form."""
    if quantity is None:
        return ""
    if float(quantity).is_integer():
        return str(int(quantity))
    return f"{quantity:g}"


def item_summary(item: dict[str, Any]) -> str:
    """'2 l Milch' from quantity, unit and name, like the app shows it."""
    parts = [format_quantity(item.get("quantity")), item.get("unit") or "", item.get("name") or ""]
    return " ".join(p for p in parts if p)


def to_todo_item(item: dict[str, Any]) -> TodoItem:
    checked = bool(item.get("checked"))
    completed = dt_util.parse_datetime(item["checkedAt"]) if checked and item.get("checkedAt") else None
    return TodoItem(
        uid=item["id"],
        summary=item_summary(item),
        status=TodoItemStatus.COMPLETED if checked else TodoItemStatus.NEEDS_ACTION,
        description=item.get("note"),
        completed=completed,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KitchenHeroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one entity per list and keep the set in step with the household's lists."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def sync_lists() -> None:
        current = set(coordinator.data.lists) if coordinator.data else set()
        new = current - known
        if new:
            known.update(new)
            async_add_entities(KitchenHeroTodoList(coordinator, list_id) for list_id in sorted(new))
        gone = known - current
        if gone:
            registry = er.async_get(hass)
            for list_id in gone:
                known.discard(list_id)
                entity_id = registry.async_get_entity_id("todo", DOMAIN, f"{coordinator.household_id}_{list_id}")
                if entity_id:
                    registry.async_remove(entity_id)

    sync_lists()
    entry.async_on_unload(coordinator.async_add_listener(sync_lists))


class KitchenHeroTodoList(KitchenHeroEntity, TodoListEntity):
    """One shopping list."""

    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: KitchenHeroCoordinator, list_id: str) -> None:
        """Bind to a list id."""
        super().__init__(coordinator)
        self._list_id = list_id
        self._attr_unique_id = f"{coordinator.household_id}_{list_id}"
        # No device: Assist matches the full name, and a device would prefix it ("Familie Einkauf"). With the list's
        # own name, "füge Milch zu Einkauf hinzu" works out of the box.
        self._attr_device_info = None

    @property
    def name(self) -> str:
        """The list's name in the app (Assist matches it in "add X to <name>")."""
        lst = (self.coordinator.data.lists if self.coordinator.data else {}).get(self._list_id)
        return (lst or {}).get("name") or self._list_id

    @property
    def available(self) -> bool:
        return super().available and self._list_id in self.coordinator.data.lists

    @property
    def todo_items(self) -> list[TodoItem] | None:
        if self.coordinator.data is None:
            return None
        return [to_todo_item(i) for i in self.coordinator.data.items.get(self._list_id, [])]

    def _apply(self, item: dict[str, Any] | None, removed: set[str] | None = None) -> None:
        """Show our own write at once; the change feed refresh confirms it shortly after."""
        data = self.coordinator.data
        items = [i for i in data.items.get(self._list_id, []) if i["id"] not in (removed or set())]
        if item is not None:
            items = [i for i in items if i["id"] != item["id"]] + [item]
        data.items = {**data.items, self._list_id: items}
        self.coordinator.async_update_listeners()

    def _raw(self, uid: str) -> dict[str, Any] | None:
        for item in self.coordinator.data.items.get(self._list_id, []):
            if item["id"] == uid:
                return item
        return None

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add an item; '2 l Milch' is parsed by the server like the app's add bar."""
        hid = self.coordinator.household_id
        try:
            created = await self.coordinator.client.add_item(hid, self._list_id, item.summary or "")
            changes: dict[str, Any] = {}
            if item.description:
                changes["note"] = item.description
            if item.status == TodoItemStatus.COMPLETED:
                changes["checked"] = True
            if changes:
                created = await self.coordinator.client.update_item(hid, self._list_id, created["id"], changes)
        except KitchenHeroError as err:
            raise HomeAssistantError(f"Kitchen Hero: {err}") from err
        self._apply(created)
        await self.coordinator.async_refresh_changes()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Check off, rename or change the note."""
        if item.uid is None:
            return
        current = self._raw(item.uid)
        changes: dict[str, Any] = {}
        if item.status is not None:
            changes["checked"] = item.status == TodoItemStatus.COMPLETED
        if item.summary is not None and (current is None or item.summary != item_summary(current)):
            # A renamed item keeps no stale quantity: the summary is the whole text now.
            changes.update({"name": item.summary, "quantity": None, "unit": None})
        if current is None or (item.description or None) != (current.get("note") or None):
            changes["note"] = item.description or None
        if not changes:
            return
        try:
            updated = await self.coordinator.client.update_item(
                self.coordinator.household_id, self._list_id, item.uid, changes
            )
        except KitchenHeroError as err:
            raise HomeAssistantError(f"Kitchen Hero: {err}") from err
        self._apply(updated)
        await self.coordinator.async_refresh_changes()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete items (also used by "remove completed")."""
        deleted: list[str] = []
        try:
            for uid in uids:
                await self.coordinator.client.delete_item(self.coordinator.household_id, self._list_id, uid)
                deleted.append(uid)
        except KitchenHeroError as err:
            raise HomeAssistantError(f"Kitchen Hero: {err}") from err
        finally:
            if deleted:
                self._apply(None, removed=set(deleted))
                await self.coordinator.async_refresh_changes()
