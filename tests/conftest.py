"""Shared fixtures: a fake API with one household, two lists and a meal plan."""

from __future__ import annotations

from collections.abc import Generator
import copy
from datetime import date
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kitchen_hero.api import KitchenHeroNotFound, Me
from custom_components.kitchen_hero.const import (
    CONF_BASE_URL,
    CONF_HOUSEHOLD_ID,
    CONF_USER_ID,
    DOMAIN,
)

HID = "Hh7kQ2mZpX4rT9sLwV1c"
UID = "u8Fq2LmN0pRsT4vWxY6z"
TOKEN = "kh_pat_test_token"
BASE_URL = "https://api.example.test/v1"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


def item(item_id: str, name: str, **kw: Any) -> dict[str, Any]:
    base = {
        "id": item_id,
        "name": name,
        "quantity": None,
        "unit": None,
        "note": None,
        "category": "sonstiges",
        "checked": False,
        "checkedAt": None,
        "checkedBy": None,
        "addedBy": UID,
        "createdAt": "2026-12-12T15:30:00.000Z",
        "recipeId": None,
        "recipeTitle": None,
    }
    base.update(kw)
    return base


class FakeApi:
    """In-memory stand-in for KitchenHeroClient."""

    def __init__(self) -> None:
        self.idem: dict[str, Any] = {}
        today = date.today()
        self.household_ = {
            "id": HID,
            "name": "Familie",
            "role": "owner",
            "plan": "premium",
            "modules": {"calendar": True},
            "timeZone": "Europe/Berlin",
        }
        self.lists_ = {"L1": {"id": "L1", "name": "Einkauf"}, "L2": {"id": "L2", "name": "Drogerie"}}
        self.items_ = {
            "L1": [
                item("I1", "Milch", quantity=2, unit="l"),
                item("I2", "Brot", checked=True, checkedAt="2026-12-12T16:00:00.000Z"),
            ],
            "L2": [],
        }
        self.meals = [
            {
                "id": "M1",
                "date": today.isoformat(),
                "slot": "dinner",
                "title": "Lasagne",
                "recipeId": "R1",
                "listedAt": None,
                "addedBy": UID,
                "createdAt": "2026-12-12T15:30:00.000Z",
            }
        ]
        self.seq = 0
        self.changelog: list[dict[str, Any]] = []
        self.webhooks_: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, tuple]] = []
        self._n = 0

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}{self._n}"

    def _log(self, resource: str, op: str, rid: str, list_id: str | None = None) -> None:
        self.seq += 1
        self.changelog.append({"seq": self.seq, "resource": resource, "op": op, "id": rid, "listId": list_id})

    async def me(self) -> Me:
        return Me(
            UID,
            "Anna",
            HID,
            "Familie",
            ["household:read", "lists:read", "lists:write", "mealplan:read", "mealplan:write"],
        )

    async def household(self, hid):
        return copy.deepcopy(self.household_)

    async def lists(self, hid):
        return copy.deepcopy(list(self.lists_.values()))

    async def items(self, hid, list_id):
        return copy.deepcopy(self.items_[list_id])

    async def add_item(self, hid, list_id, text, idempotency_key=None):
        if idempotency_key in self.idem:
            return copy.deepcopy(self.idem[idempotency_key])
        self.calls.append(("add_item", (list_id, text)))
        new = item(self._id("N"), text)
        self.items_[list_id].append(new)
        self._log("item", "upsert", new["id"], list_id)
        if idempotency_key:
            self.idem[idempotency_key] = copy.deepcopy(new)
        return copy.deepcopy(new)

    async def update_item(self, hid, list_id, item_id, changes):
        self.calls.append(("update_item", (list_id, item_id, changes)))
        for it in self.items_[list_id]:
            if it["id"] == item_id:
                it.update(changes)
                self._log("item", "upsert", item_id, list_id)
                return copy.deepcopy(it)
        raise KitchenHeroNotFound("Item not found", 404, "not-found")

    async def delete_item(self, hid, list_id, item_id):
        self.calls.append(("delete_item", (list_id, item_id)))
        self.items_[list_id] = [i for i in self.items_[list_id] if i["id"] != item_id]
        self._log("item", "delete", item_id, list_id)

    async def meal_plan(self, hid, start, end):
        return [copy.deepcopy(m) for m in self.meals if start <= m["date"] <= end]

    async def plan_meal(self, hid, day, slot, query, add_ingredients_to=None, idempotency_key=None):
        self.calls.append(("plan_meal", (day, slot, query, add_ingredients_to)))
        entry = {
            "id": self._id("M"),
            "date": day,
            "slot": slot,
            "title": query,
            "recipeId": None,
            "listedAt": None,
            "addedBy": UID,
            "createdAt": "2026-12-12T15:30:00.000Z",
        }
        self.meals.append(entry)
        self._log("meal", "upsert", entry["id"])
        return {"entry": copy.deepcopy(entry), "match": "none", "ingredientsAdded": 0}

    async def delete_meal(self, hid, entry_id):
        self.calls.append(("delete_meal", (entry_id,)))
        self.meals = [m for m in self.meals if m["id"] != entry_id]
        self._log("meal", "delete", entry_id)

    async def changes(self, hid, since):
        after = int(since) if since is not None else self.seq
        page = [c for c in self.changelog if c["seq"] > after]
        return {"changes": page, "cursor": str(self.seq), "more": False}

    async def webhooks(self, hid):
        return list(self.webhooks_.values())

    async def create_webhook(self, hid, url):
        hook = {"id": self._id("W"), "url": url, "enabled": True}
        self.webhooks_[hook["id"]] = hook
        return hook, "whsec_c2VjcmV0c2VjcmV0c2VjcmV0c2VjcmV0"

    async def delete_webhook(self, hid, webhook_id):
        self.webhooks_.pop(webhook_id, None)


@pytest.fixture
def fake_api() -> Generator[FakeApi]:
    api = FakeApi()
    with (
        patch("custom_components.kitchen_hero._client", return_value=api),
        patch("custom_components.kitchen_hero.config_flow.KitchenHeroClient", return_value=api),
    ):
        yield api


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Familie",
        unique_id=f"{UID}_{HID}",
        data={"token": TOKEN, CONF_BASE_URL: BASE_URL, CONF_HOUSEHOLD_ID: HID, CONF_USER_ID: UID},
    )
