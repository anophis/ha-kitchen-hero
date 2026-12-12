"""Voice sentences for the meal plan (Assist).

Adding items needs nothing here: the to-do entities work with Assist's built-in "add X to <list>".
Planning and asking about meals are registered as sentence triggers of the default conversation agent, so they
also work with an LLM agent that prefers local intents.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback

from .api import KitchenHeroError
from .coordinator import KitchenHeroCoordinator
from .meals import SLOT_LABELS_DE, describe_day, parse_when

if TYPE_CHECKING:
    from homeassistant.components.conversation import ConversationInput

_LOGGER = logging.getLogger(__name__)

# {meal} and {when} are wildcards.
PLAN_SENTENCES = [
    "plane {meal} (für|am) {when}",
    "plan {meal} (für|am) {when}",
    "(setz|setze|trag|trage) {meal} (für|am) {when} [auf den|in den] [Essensplan|Wochenplan] [ein]",
    "plan {meal} for {when}",
    "add {meal} to [the] meal plan (for|on) {when}",
]
ASK_SENTENCES = [
    "was gibt (es|s) {when} [zu essen]",
    "was (essen wir|kochen wir|steht) {when} [auf dem Essensplan|auf dem Wochenplan]",
    "what's for {when}",
    "what is for {when}",
    "what are we (eating|having) {when}",
]


def _slot_value(result: Any, name: str) -> str:
    entity = result.entities.get(name)
    if entity is None:
        return ""
    return str(getattr(entity, "text", None) or getattr(entity, "value", "") or "").strip()


@callback
def async_register_voice(hass: HomeAssistant, coordinator: KitchenHeroCoordinator) -> list:
    """Register the sentence triggers; returns the unregister callbacks."""
    if "conversation" not in hass.config.components:
        return []
    try:
        from homeassistant.components.conversation.agent_manager import get_agent_manager  # noqa: PLC0415
    except ImportError:  # conversation internals moved: voice planning is optional
        _LOGGER.warning("Kitchen Hero: voice sentences unavailable in this Home Assistant version")
        return []

    async def plan(user_input: ConversationInput, result: Any) -> str | None:
        meal = _slot_value(result, "meal")
        when = _slot_value(result, "when")
        today = coordinator.today()
        day, slot = parse_when(when, today)
        if not meal or day is None:
            return "Für welchen Tag soll ich das planen?"
        slot = slot or "dinner"
        try:
            response = await coordinator.client.plan_meal(
                coordinator.household_id, day.isoformat(), slot, meal, coordinator.ingredients_list()
            )
        except KitchenHeroError as err:
            _LOGGER.warning("Kitchen Hero: planning by voice failed: %s", err)
            return "Das hat leider nicht geklappt."
        await coordinator.async_refresh_changes()
        entry = response.get("entry") or {}
        title = entry.get("title") or meal
        answer = f"{title} ist {describe_day(day, today)} zum {SLOT_LABELS_DE[slot]} eingeplant."
        added = response.get("ingredientsAdded") or 0
        if added:
            answer += f" {added} Zutaten stehen auf der Einkaufsliste."
        return answer

    async def ask(user_input: ConversationInput, result: Any) -> str | None:
        when = _slot_value(result, "when")
        today = coordinator.today()
        day, slot = parse_when(when, today)
        if day is None:
            if slot is None:
                return "Für welchen Tag? Zum Beispiel: Was gibt es morgen?"
            day = today
        try:
            if coordinator.data and coordinator.data.meals_from <= day.isoformat() <= coordinator.data.meals_to:
                entries = coordinator.data.meals
            else:
                entries = await coordinator.client.meal_plan(coordinator.household_id, day.isoformat(), day.isoformat())
        except KitchenHeroError:
            return "Den Essensplan kann ich gerade nicht abrufen."
        meals = [e for e in entries if e.get("date") == day.isoformat() and (slot is None or e.get("slot") == slot)]
        phrase = describe_day(day, today)
        if not meals:
            what = f"zum {SLOT_LABELS_DE[slot]} " if slot else ""
            return f"Für {phrase} {what}ist noch nichts geplant.".replace("Für am", "Für")
        order = {"breakfast": 0, "lunch": 1, "dinner": 2}
        meals.sort(key=lambda e: order.get(e.get("slot") or "", 3))
        parts = [f"zum {SLOT_LABELS_DE.get(e.get('slot') or '', 'Essen')} {e.get('title')}" for e in meals]
        return f"{phrase[0].upper()}{phrase[1:]} gibt es " + ", ".join(parts) + "."

    manager = get_agent_manager(hass)
    return [
        manager.register_trigger(PLAN_SENTENCES, plan),
        manager.register_trigger(ASK_SENTENCES, ask),
    ]
