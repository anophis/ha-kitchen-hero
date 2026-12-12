"""The meal plan as a calendar: one event per planned meal."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from homeassistant.components.calendar import (
    CalendarEntity,
    CalendarEntityFeature,
    CalendarEvent,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import KitchenHeroError
from .coordinator import KitchenHeroConfigEntry, KitchenHeroCoordinator
from .entity import KitchenHeroEntity
from .meals import SLOT_LABELS_DE, meal_window, slot_for_time

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KitchenHeroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the meal plan calendar."""
    async_add_entities([KitchenHeroMealPlanCalendar(entry.runtime_data)])


class KitchenHeroMealPlanCalendar(KitchenHeroEntity, CalendarEntity):
    """Planned meals at fixed slot times (breakfast 8:00, lunch 12:00, dinner 18:00)."""

    _attr_translation_key = "meal_plan"
    _attr_supported_features = CalendarEntityFeature.CREATE_EVENT | CalendarEntityFeature.DELETE_EVENT

    def __init__(self, coordinator: KitchenHeroCoordinator) -> None:
        """One calendar per household."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.household_id}_meal_plan"

    def _event(self, entry: dict[str, Any]) -> CalendarEvent:
        start, end = meal_window(entry, self.coordinator.data.time_zone)
        return CalendarEvent(
            start=start,
            end=end,
            summary=entry.get("title") or "",
            description=SLOT_LABELS_DE.get(entry.get("slot") or "", None),
            uid=entry["id"],
        )

    @property
    def event(self) -> CalendarEvent | None:
        """The meal now or the next one."""
        if self.coordinator.data is None:
            return None
        now = dt_util.now()
        events = sorted((self._event(e) for e in self.coordinator.data.meals), key=lambda ev: ev.start_datetime_local)
        for ev in events:
            if ev.end_datetime_local > now:
                return ev
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Events in a range; ranges outside the cached window are read from the API."""
        data = self.coordinator.data
        tz = data.time_zone
        first = start_date.astimezone(tz).date()
        last = end_date.astimezone(tz).date()
        if data.meals_from and first.isoformat() >= data.meals_from and last.isoformat() <= data.meals_to:
            entries = data.meals
        else:
            try:
                entries = await self.coordinator.client.meal_plan(
                    self.coordinator.household_id, first.isoformat(), last.isoformat()
                )
            except KitchenHeroError as err:
                raise HomeAssistantError(f"Kitchen Hero: {err}") from err
        events = [self._event(e) for e in entries]
        return [ev for ev in events if ev.end_datetime_local > start_date and ev.start_datetime_local < end_date]

    async def async_create_event(self, **kwargs: Any) -> None:
        """Plan a meal: the summary is matched against recipe titles; the start picks day and slot."""
        summary = str(kwargs.get("summary") or "").strip()
        start = kwargs.get("dtstart")
        if not summary or start is None:
            raise HomeAssistantError("A meal needs a name and a day")
        tz = self.coordinator.data.time_zone
        if isinstance(start, datetime):
            local = start.astimezone(tz) if start.tzinfo else start.replace(tzinfo=tz)
            day, slot = local.date(), slot_for_time(local.time())
        elif isinstance(start, date):
            day, slot = start, "dinner"
        else:
            raise HomeAssistantError("Unsupported start")
        try:
            await self.coordinator.client.plan_meal(
                self.coordinator.household_id, day.isoformat(), slot, summary, self.coordinator.ingredients_list()
            )
        except KitchenHeroError as err:
            raise HomeAssistantError(f"Kitchen Hero: {err}") from err
        await self.coordinator.async_refresh_changes()

    async def async_delete_event(
        self, uid: str, recurrence_id: str | None = None, recurrence_range: str | None = None
    ) -> None:
        """Remove a planned meal."""
        try:
            await self.coordinator.client.delete_meal(self.coordinator.household_id, uid)
        except KitchenHeroError as err:
            raise HomeAssistantError(f"Kitchen Hero: {err}") from err
        await self.coordinator.async_refresh_changes()
