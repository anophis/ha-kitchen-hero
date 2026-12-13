"""Small async client for the Kitchen Hero public API (v1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import uuid

import aiohttp

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)


class KitchenHeroError(Exception):
    """Any failure talking to the API."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None) -> None:
        """Keep the HTTP status and the problem code next to the message."""
        super().__init__(message)
        self.status = status
        self.code = code


class KitchenHeroAuthError(KitchenHeroError):
    """The token is missing, revoked, expired or lacks a scope."""


class KitchenHeroNotFound(KitchenHeroError):
    """The resource does not exist (or is not visible to the token)."""


class KitchenHeroCursorExpired(KitchenHeroError):
    """The change feed cursor is older than the feed's retention."""


class KitchenHeroRateLimited(KitchenHeroError):
    """Too many requests; retry_after is in seconds."""

    def __init__(self, message: str, retry_after: int) -> None:
        """Remember when to retry."""
        super().__init__(message, 429, "rate-limited")
        self.retry_after = retry_after


@dataclass(slots=True)
class Me:
    """The token's user and household."""

    uid: str
    display_name: str
    household_id: str
    household_name: str
    scopes: list[str]


class KitchenHeroClient:
    """Thin wrapper over the REST endpoints the integration uses."""

    def __init__(self, session: aiohttp.ClientSession, token: str, base_url: str) -> None:
        """Bind to a session and a personal access token."""
        self._session = session
        self._token = token
        self._base = base_url.rstrip("/")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, str] | None = None,
        idempotent: bool | str = False,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if idempotent:
            # A caller-chosen key makes retries of the same logical request safe across restarts.
            headers["Idempotency-Key"] = idempotent if isinstance(idempotent, str) else str(uuid.uuid4())
        try:
            async with self._session.request(
                method, f"{self._base}{path}", headers=headers, json=json, params=params, timeout=REQUEST_TIMEOUT
            ) as resp:
                if resp.status == 204:
                    return None
                try:
                    body = await resp.json(content_type=None)
                except ValueError:
                    body = None
                if resp.status < 400:
                    return body
                problem = body if isinstance(body, dict) else {}
                detail = str(problem.get("detail") or problem.get("title") or resp.reason)
                code = problem.get("code")
                if resp.status in (401, 403):
                    raise KitchenHeroAuthError(detail, resp.status, code)
                if resp.status == 404:
                    raise KitchenHeroNotFound(detail, resp.status, code)
                if resp.status == 410:
                    raise KitchenHeroCursorExpired(detail, resp.status, code)
                if resp.status == 429:
                    raise KitchenHeroRateLimited(detail, int(resp.headers.get("Retry-After", "60")))
                raise KitchenHeroError(detail, resp.status, code)
        except (TimeoutError, aiohttp.ClientError) as err:
            raise KitchenHeroError(f"Cannot reach Kitchen Hero: {err}") from err

    def _h(self, hid: str) -> str:
        return f"/households/{hid}"

    async def me(self) -> Me:
        """Who the token belongs to; the first (only) household is used."""
        data = await self._request("GET", "/me")
        households = data.get("households") or []
        if not households:
            raise KitchenHeroAuthError("The token's user is not in a household")
        household = households[0]
        return Me(
            uid=data["uid"],
            display_name=data.get("displayName") or "",
            household_id=household["id"],
            household_name=household.get("name") or "Kitchen Hero",
            scopes=list((data.get("token") or {}).get("scopes") or []),
        )

    async def household(self, hid: str) -> dict[str, Any]:
        return await self._request("GET", self._h(hid))

    async def lists(self, hid: str) -> list[dict[str, Any]]:
        return (await self._request("GET", f"{self._h(hid)}/lists"))["lists"]

    async def items(self, hid: str, list_id: str) -> list[dict[str, Any]]:
        return (await self._request("GET", f"{self._h(hid)}/lists/{list_id}/items"))["items"]

    async def add_item(self, hid: str, list_id: str, text: str, idempotency_key: str | None = None) -> dict[str, Any]:
        """Add one item; the server parses quantity, unit and category from the text."""
        data = await self._request(
            "POST", f"{self._h(hid)}/lists/{list_id}/items", json={"text": text}, idempotent=idempotency_key or True
        )
        return data["item"]

    async def update_item(self, hid: str, list_id: str, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        data = await self._request("PATCH", f"{self._h(hid)}/lists/{list_id}/items/{item_id}", json=changes)
        return data["item"]

    async def delete_item(self, hid: str, list_id: str, item_id: str) -> None:
        try:
            await self._request("DELETE", f"{self._h(hid)}/lists/{list_id}/items/{item_id}")
        except KitchenHeroNotFound:
            return  # already gone

    async def meal_plan(self, hid: str, start: str, end: str) -> list[dict[str, Any]]:
        """Entries from start to end (YYYY-MM-DD, inclusive)."""
        data = await self._request("GET", f"{self._h(hid)}/meal-plan", params={"from": start, "to": end})
        return data["entries"]

    async def plan_meal(
        self,
        hid: str,
        date: str,
        slot: str,
        query: str,
        add_ingredients_to: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Plan a meal; the query is matched against recipe titles, else stored as free text."""
        body: dict[str, Any] = {"date": date, "slot": slot, "query": query}
        if add_ingredients_to:
            body["addIngredientsTo"] = add_ingredients_to
        return await self._request("POST", f"{self._h(hid)}/meal-plan", json=body, idempotent=idempotency_key or True)

    async def delete_meal(self, hid: str, entry_id: str) -> None:
        try:
            await self._request("DELETE", f"{self._h(hid)}/meal-plan/{entry_id}")
        except KitchenHeroNotFound:
            return

    async def changes(self, hid: str, since: str | None) -> dict[str, Any]:
        params = {"limit": "500"}
        if since is not None:
            params["since"] = since
        return await self._request("GET", f"{self._h(hid)}/changes", params=params)

    async def webhooks(self, hid: str) -> list[dict[str, Any]]:
        return (await self._request("GET", f"{self._h(hid)}/webhooks"))["webhooks"]

    async def create_webhook(self, hid: str, url: str) -> tuple[dict[str, Any], str]:
        """Register a push URL; returns the webhook and its signing secret (shown once)."""
        data = await self._request("POST", f"{self._h(hid)}/webhooks", json={"url": url}, idempotent=True)
        return data["webhook"], data["secret"]

    async def delete_webhook(self, hid: str, webhook_id: str) -> None:
        try:
            await self._request("DELETE", f"{self._h(hid)}/webhooks/{webhook_id}")
        except KitchenHeroNotFound:
            return
