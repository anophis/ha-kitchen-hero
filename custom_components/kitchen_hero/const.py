"""Constants for the Kitchen Hero integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "kitchen_hero"

CONF_BASE_URL: Final = "base_url"
CONF_HOUSEHOLD_ID: Final = "household_id"
CONF_USER_ID: Final = "user_id"
CONF_WEBHOOK_ID: Final = "webhook_id"
CONF_REMOTE_WEBHOOK_ID: Final = "remote_webhook_id"
CONF_REMOTE_WEBHOOK_URL: Final = "remote_webhook_url"
CONF_WEBHOOK_SECRET: Final = "webhook_secret"
CONF_INGREDIENTS_LIST: Final = "ingredients_list"
# Bridge: another to-do list (e.g. Alexa's shopping list) whose new items move into a household list.
CONF_BRIDGE_SHOPPING_SOURCE: Final = "bridge_shopping_source"
CONF_BRIDGE_SHOPPING_TARGET: Final = "bridge_shopping_target"
# Bridge: a to-do list whose items ("Lasagne für morgen Abend") are planned as meals.
CONF_BRIDGE_MEAL_SOURCE: Final = "bridge_meal_source"
# Catch-up for missed state changes (e.g. after a restart or an API outage).
BRIDGE_RETRY_INTERVAL: Final = timedelta(minutes=5)

# Fallback when no push channel exists, or a push got lost.
POLL_INTERVAL: Final = timedelta(minutes=15)
# Meal plan window kept in memory for the calendar's current/next event and the voice answers.
MEAL_PLAN_PAST_DAYS: Final = 1
MEAL_PLAN_FUTURE_DAYS: Final = 14

SLOTS: Final = ("breakfast", "lunch", "dinner")
# Local start time and duration of a meal slot in the calendar.
SLOT_START_HOUR: Final = {"breakfast": 8, "lunch": 12, "dinner": 18}
SLOT_DURATION: Final = timedelta(hours=1)

# Standard Webhooks: reject deliveries with a timestamp further away than this.
WEBHOOK_TOLERANCE_SECONDS: Final = 300

SERVICE_PLAN_MEAL: Final = "plan_meal"
ATTR_DATE: Final = "date"
ATTR_SLOT: Final = "slot"
ATTR_MEAL: Final = "meal"
ATTR_ADD_INGREDIENTS_TO: Final = "add_ingredients_to"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
