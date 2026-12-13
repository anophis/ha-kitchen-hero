"""Bridge: move new items of another to-do list (e.g. Alexa's shopping list) into the household.

Voice assistants without a Kitchen Hero skill can still add to their own lists ("Alexa, setz Milch auf die
Einkaufsliste"). The bridge watches such a list, copies each open item to Kitchen Hero and then deletes it there,
so that list stays an inbox. A second list can carry meals: "Lasagne für morgen Abend" is planned as a meal.

Each item is sent with an idempotency key derived from its id, so a retry after a failed delete does not add it
twice (the API keeps keys for 24 hours).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import hashlib
import logging
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .api import KitchenHeroError
from .const import (
    BRIDGE_RETRY_INTERVAL,
    CONF_BRIDGE_MEAL_SOURCE,
    CONF_BRIDGE_SHOPPING_SOURCE,
    CONF_BRIDGE_SHOPPING_TARGET,
    SLOT_START_HOUR,
)
from .coordinator import KitchenHeroConfigEntry, KitchenHeroCoordinator
from .meals import split_meal

_LOGGER = logging.getLogger(__name__)


def capitalize_words(text: str) -> str:
    """Alexa writes everything in lower case; German nouns start upper case ("zwei liter milch" -> "Zwei Liter Milch").

    The API matches number words and units case-insensitively, so the amount is still recognized.
    """
    return " ".join(w[:1].upper() + w[1:] if w[:1].islower() else w for w in text.split())


def default_meal_time(today: date, hour: int, day: date | None, slot: str | None) -> tuple[date, str]:
    """Fill a missing day or slot: dinner, today if it has not started yet, else tomorrow."""
    slot = slot or "dinner"
    if day is None:
        day = today if hour < SLOT_START_HOUR[slot] else today + timedelta(days=1)
    return day, slot


class TodoBridge:
    """Watches the source lists of one config entry."""

    def __init__(self, hass: HomeAssistant, entry: KitchenHeroConfigEntry, coordinator: KitchenHeroCoordinator) -> None:
        """Read the sources from the entry's options."""
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.shopping_source: str | None = entry.options.get(CONF_BRIDGE_SHOPPING_SOURCE)
        self.meal_source: str | None = entry.options.get(CONF_BRIDGE_MEAL_SOURCE)
        self._locks: dict[str, asyncio.Lock] = {}
        self._again: set[str] = set()

    @property
    def sources(self) -> list[str]:
        return [s for s in (self.shopping_source, self.meal_source) if s]

    def shopping_target(self) -> str | None:
        """The household list for bridged shopping items: the option, else the first list."""
        lists = self.coordinator.data.lists if self.coordinator.data else {}
        wanted = self.entry.options.get(CONF_BRIDGE_SHOPPING_TARGET)
        if wanted in lists:
            return wanted
        return next(iter(lists), None)

    @callback
    def async_start(self) -> None:
        """Sync now, on every change of a source list and every few minutes."""
        if not self.sources:
            return

        @callback
        def changed(event: Event[EventStateChangedData]) -> None:
            new = event.data["new_state"]
            if new is not None and new.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                self._schedule(event.data["entity_id"])

        self.entry.async_on_unload(async_track_state_change_event(self.hass, self.sources, changed))

        @callback
        def tick(_now: datetime) -> None:
            self._schedule_all()

        self.entry.async_on_unload(
            async_track_time_interval(self.hass, tick, BRIDGE_RETRY_INTERVAL, cancel_on_shutdown=True)
        )
        self._schedule_all()

    @callback
    def _schedule_all(self) -> None:
        for source in self.sources:
            self._schedule(source)

    @callback
    def _schedule(self, source: str) -> None:
        self.entry.async_create_background_task(self.hass, self.async_sync(source), f"kitchen_hero bridge {source}")

    async def async_sync(self, source: str) -> int:
        """Move the open items of one source list; returns how many moved."""
        lock = self._locks.setdefault(source, asyncio.Lock())
        if lock.locked():
            self._again.add(source)  # read the list once more when the running sync ends
            return 0
        moved = 0
        async with lock:
            while True:
                self._again.discard(source)
                for item in await self._open_items(source):
                    if await self._move(source, item):
                        moved += 1
                if source not in self._again:
                    break
        if moved:
            await self.coordinator.async_refresh_changes()
        return moved

    async def _open_items(self, source: str) -> list[dict[str, Any]]:
        state = self.hass.states.get(source)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return []
        try:
            response = await self.hass.services.async_call(
                "todo",
                "get_items",
                {"entity_id": source, "status": ["needs_action"]},
                blocking=True,
                return_response=True,
            )
        except HomeAssistantError as err:
            _LOGGER.debug("Bridge: cannot read %s: %s", source, err)
            return []
        return list((response or {}).get(source, {}).get("items", []))

    def _key(self, source: str, uid: str) -> str:
        digest = hashlib.sha256(f"{self.entry.entry_id}:{source}:{uid}".encode()).hexdigest()
        return f"bridge-{digest[:40]}"

    async def _move(self, source: str, item: dict[str, Any]) -> bool:
        uid = item.get("uid")
        text = (item.get("summary") or "").strip()
        if not uid:
            return False
        if text:
            try:
                if source == self.shopping_source:
                    if not await self._add_shopping(source, uid, text):
                        return False
                else:
                    await self._plan_meal(source, uid, text)
            except KitchenHeroError as err:
                _LOGGER.warning("Bridge: could not take over an item from %s: %s", source, err)
                return False
        try:
            await self.hass.services.async_call(
                "todo", "remove_item", {"entity_id": source, "item": uid}, blocking=True
            )
        except HomeAssistantError as err:
            # The next sync sends it again with the same idempotency key, so it is not added twice.
            _LOGGER.warning("Bridge: could not delete an item from %s: %s", source, err)
        return True

    async def _add_shopping(self, source: str, uid: str, text: str) -> bool:
        target = self.shopping_target()
        if target is None:
            return False
        created = await self.coordinator.client.add_item(
            self.coordinator.household_id, target, capitalize_words(text), idempotency_key=self._key(source, uid)
        )
        self.coordinator.apply_item(target, created)
        return True

    async def _plan_meal(self, source: str, uid: str, text: str) -> None:
        today = self.coordinator.today()
        meal, day, slot = split_meal(text, today)
        tz = self.coordinator.data.time_zone if self.coordinator.data else dt_util.get_default_time_zone()
        day, slot = default_meal_time(today, dt_util.now(tz).hour, day, slot)
        await self.coordinator.client.plan_meal(
            self.coordinator.household_id,
            day.isoformat(),
            slot,
            meal or text,
            self.coordinator.ingredients_list(),
            idempotency_key=self._key(source, uid),
        )
