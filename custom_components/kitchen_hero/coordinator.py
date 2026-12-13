"""Keeps the household's lists, items and meal plan in memory.

A full refresh runs every POLL_INTERVAL. Pushes (webhook) and the integration's own writes call
async_refresh_changes(), which reads the change feed and re-fetches only what changed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import logging
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    KitchenHeroAuthError,
    KitchenHeroClient,
    KitchenHeroCursorExpired,
    KitchenHeroError,
)
from .const import DOMAIN, MEAL_PLAN_FUTURE_DAYS, MEAL_PLAN_PAST_DAYS, POLL_INTERVAL

_LOGGER = logging.getLogger(__name__)

type KitchenHeroConfigEntry = ConfigEntry[KitchenHeroCoordinator]


@dataclass(slots=True)
class KitchenHeroData:
    """Snapshot of the household."""

    household: dict[str, Any]
    lists: dict[str, dict[str, Any]] = field(default_factory=dict)
    items: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    meals: list[dict[str, Any]] = field(default_factory=list)
    meals_from: str = ""
    meals_to: str = ""
    cursor: str | None = None

    @property
    def time_zone(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.household.get("timeZone") or "Europe/Berlin")
        except (KeyError, ValueError):
            return ZoneInfo("Europe/Berlin")


class KitchenHeroCoordinator(DataUpdateCoordinator[KitchenHeroData]):
    """Fetches and caches one household."""

    config_entry: KitchenHeroConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: KitchenHeroConfigEntry, client: KitchenHeroClient, household_id: str
    ) -> None:
        """Poll every POLL_INTERVAL; pushes trigger incremental refreshes in between."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=POLL_INTERVAL,
        )
        self.client = client
        self.household_id = household_id
        # Bursts of pushes (e.g. a recipe's ingredients landing on a list) collapse into one refresh.
        self._changes_debouncer = Debouncer(hass, _LOGGER, cooldown=2.0, immediate=True, function=self._refresh_changes)

    # Full refresh ----------------------------------------------------------------------------

    async def _async_update_data(self) -> KitchenHeroData:
        try:
            return await self._fetch_all()
        except KitchenHeroAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KitchenHeroError as err:
            raise UpdateFailed(str(err)) from err

    async def _fetch_all(self) -> KitchenHeroData:
        hid = self.household_id
        # Read the cursor first: changes after it are picked up by the next incremental refresh.
        cursor = (await self.client.changes(hid, None)).get("cursor")
        household = await self.client.household(hid)
        lists = {lst["id"]: lst for lst in await self.client.lists(hid)}
        items = {list_id: await self.client.items(hid, list_id) for list_id in lists}
        data = KitchenHeroData(household=household, lists=lists, items=items, cursor=cursor)
        await self._fetch_meals(data)
        return data

    async def _fetch_meals(self, data: KitchenHeroData) -> None:
        today = dt_util.now(data.time_zone).date()
        start = today - timedelta(days=MEAL_PLAN_PAST_DAYS)
        end = today + timedelta(days=MEAL_PLAN_FUTURE_DAYS)
        data.meals = await self.client.meal_plan(self.household_id, start.isoformat(), end.isoformat())
        data.meals_from, data.meals_to = start.isoformat(), end.isoformat()

    # Incremental refresh ---------------------------------------------------------------------

    async def async_refresh_changes(self) -> None:
        """Read the change feed soon (debounced) and update what changed."""
        await self._changes_debouncer.async_call()

    async def _refresh_changes(self) -> None:
        if self.data is None:
            await self.async_request_refresh()
            return
        data = self.data
        hid = self.household_id
        try:
            lists_changed: set[str] = set()
            meals_changed = False
            cursor = data.cursor
            while True:
                page = await self.client.changes(hid, cursor)
                for change in page.get("changes", []):
                    if change.get("resource") == "item" and change.get("listId"):
                        lists_changed.add(change["listId"])
                    elif change.get("resource") == "meal":
                        meals_changed = True
                    else:
                        # Lists themselves (or anything new) changed: start over.
                        await self.async_refresh()
                        return
                cursor = page.get("cursor", cursor)
                if not page.get("more"):
                    break
            if not lists_changed and not meals_changed:
                data.cursor = cursor
                return
            new = KitchenHeroData(
                household=data.household,
                lists=dict(data.lists),
                items=dict(data.items),
                meals=data.meals,
                meals_from=data.meals_from,
                meals_to=data.meals_to,
                cursor=cursor,
            )
            for list_id in lists_changed:
                if list_id not in new.lists:
                    await self.async_refresh()  # a list we do not know yet
                    return
                new.items[list_id] = await self.client.items(hid, list_id)
            if meals_changed:
                await self._fetch_meals(new)
            self.async_set_updated_data(new)
        except KitchenHeroCursorExpired:
            await self.async_refresh()
        except KitchenHeroAuthError:
            self.config_entry.async_start_reauth(self.hass)
        except KitchenHeroError as err:
            _LOGGER.debug("Incremental refresh failed, waiting for the next poll: %s", err)

    async def async_shutdown(self) -> None:
        """Cancel a pending debounced refresh too."""
        self._changes_debouncer.async_shutdown()
        await super().async_shutdown()

    # Helpers ---------------------------------------------------------------------------------

    @callback
    def apply_item(self, list_id: str, item: dict[str, Any] | None, removed: set[str] | None = None) -> None:
        """Show our own write at once; the change feed (pushed or polled) confirms it shortly after."""
        if self.data is None:
            return
        items = [i for i in self.data.items.get(list_id, []) if i["id"] not in (removed or set())]
        if item is not None:
            items = [i for i in items if i["id"] != item["id"]] + [item]
        self.data.items = {**self.data.items, list_id: items}
        self.async_update_listeners()

    def today(self) -> date:
        """Today in the household's time zone."""
        tz = self.data.time_zone if self.data else dt_util.get_default_time_zone()
        return dt_util.now(tz).date()

    def ingredients_list(self) -> str | None:
        """List id that receives a planned recipe's ingredients (option), if it still exists."""
        list_id = self.config_entry.options.get("ingredients_list")
        if list_id and self.data and list_id in self.data.lists:
            return list_id
        return None
