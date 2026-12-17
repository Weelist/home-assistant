"""A small Weelist in memory. It answers like the real data API, only for what we use."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import re
from typing import Any
import uuid

from homeassistant.util.json import json_loads
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.weelist.const import SERVER

ANA = "11111111-1111-4111-8111-111111111111"
BRUNO = "22222222-2222-4222-8222-222222222222"
EVA = "33333333-3333-4333-8333-333333333333"


@dataclass
class FakeWeelist:
    """Lists, members and items, plus a clock that moves with every change."""

    lists: dict[str, dict[str, Any]] = field(default_factory=dict)
    members: set[tuple[str, str]] = field(default_factory=set)
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    blocked: set[str] = field(default_factory=set)
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    announced: list[dict[str, Any]] = field(default_factory=list)
    signed_out: bool = False
    fail: tuple[int, dict[str, Any], dict[str, str]] | None = None
    clock: datetime = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)

    def tick(self) -> str:
        """Return a new date, later than any other. Like the server, without trailing zeros."""
        self.clock += timedelta(seconds=1, microseconds=100)
        return self.clock.isoformat()

    def add_list(self, name: str, owner: str = ANA, shared_with: str | None = None) -> str:
        """Create a list."""
        list_id = str(uuid.uuid4())
        self.lists[list_id] = {"id": list_id, "name": name, "owner_id": owner}
        if shared_with:
            self.members.add((list_id, shared_with))
        return list_id

    def add_item(self, list_id: str, text: str, **values: Any) -> str:
        """Create an item, as if somebody did it in the app."""
        item_id = str(uuid.uuid4())
        now = self.tick()
        self.items[item_id] = {
            "id": item_id,
            "list_id": list_id,
            "content": text,
            "quantity": None,
            "is_done": False,
            "completed_by": None,
            "orden": 1024.0 * (1 + sum(i["list_id"] == list_id for i in self.items.values())),
            "created_by": ANA,
            "created_at": now,
            "updated_at": now,
            "deleted_at": None,
            **values,
        }
        return item_id

    def change(self, item_id: str, **values: Any) -> None:
        """Change an item, as if somebody did it in the app."""
        self.items[item_id] |= {**values, "updated_at": self.tick()}

    def named(self, text: str) -> dict[str, Any]:
        """Return an item by its text."""
        return next(i for i in self.items.values() if i["content"] == text)

    def count(self, method: str, path: str) -> int:
        """Return how many times something was asked."""
        return sum((m, p) == (method, path) for m, p, _ in self.requests)

    def install(self, aioclient_mock: AiohttpClientMocker) -> None:
        """Answer everything that goes to the data API."""
        url = re.compile(re.escape(SERVER.data_url) + "/.*")
        for method in ("get", "post", "patch"):
            getattr(aioclient_mock, method)(url, side_effect=self._answer)
        aioclient_mock.post(SERVER.notify_url, side_effect=self._announce)

    async def _announce(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        self.announced.append(_body(data))
        return AiohttpClientMockResponse(method, url, json={"sent": 1})

    async def _answer(self, method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        path = url.path.removeprefix("/rest/v1/")
        query = dict(url.query)
        self.requests.append((method.upper(), path, query))
        if self.fail:
            status, body, headers = self.fail
            return AiohttpClientMockResponse(method, url, status=status, json=body, headers=headers)
        result = self._run(method.upper(), path, query, _body(data))
        if result is None:
            return AiohttpClientMockResponse(method, url, status=204)
        return AiohttpClientMockResponse(method, url, json=result)

    def _run(self, method: str, path: str, query: dict[str, str], body: dict[str, Any]) -> Any:
        mine = {
            list_id
            for list_id, row in self.lists.items()
            if row["owner_id"] == ANA or (list_id, ANA) in self.members
        }
        match method, path:
            case "GET", "lists":
                rows = [self.lists[list_id] for list_id in self.lists if list_id in mine]
                return _filter(rows, query)
            case "GET", "list_members":
                rows = [
                    {"list_id": lst, "user_id": who, "lists": self.lists.get(lst)}
                    for lst, who in self.members
                ]
                return _filter(rows, query)
            case "GET", "list_items":
                rows = [i for i in self.items.values() if i["list_id"] in mine]
                return _filter(rows, query)
            case "POST", "list_items":
                assert body["list_id"] in mine
                values = {k: v for k, v in body.items() if k not in ("list_id", "content")}
                return [self.items[self.add_item(body["list_id"], body["content"], **values)]]
            case "PATCH", "list_items":
                rows = [i for i in self.items.values() if i["list_id"] in mine]
                found = _filter(rows, query)
                for row in found:
                    self.change(row["id"], **body)
                return found
            case "POST", "rpc/borrar_item":
                self.change(body["p_item_id"], deleted_at=self.clock.isoformat())
                return None
            case "POST", "rpc/reloj_cerrar_sesion":
                self.signed_out = True
                return None
            case "POST", "rpc/get_blocked_user_ids":
                return [{"get_blocked_user_ids": who} for who in self.blocked]
        raise AssertionError(f"Weelist does not allow {method} {path}")


def _body(data: Any) -> dict[str, Any]:
    if isinstance(data, Mapping):
        return dict(data)
    return json_loads(data) if data else {}  # type: ignore[return-value]


def _filter(rows: list[dict[str, Any]], query: dict[str, str]) -> list[dict[str, Any]]:
    """Apply the filters of PostgREST that the integration uses."""
    for key, condition in query.items():
        if key in ("select", "order", "limit", "offset"):
            continue
        operator, _, value = condition.partition(".")
        match operator:
            case "eq":
                rows = [r for r in rows if r[key] == value]
            case "in":
                wanted = value.strip("()").split(",")
                rows = [r for r in rows if r[key] in wanted]
            case "is":
                rows = [r for r in rows if r[key] is None]
            case "gt":
                since = datetime.fromisoformat(value)
                rows = [r for r in rows if datetime.fromisoformat(r[key]) > since]
            case _:
                raise AssertionError(f"Unknown filter {condition}")
    if "order" in query:
        rows = sorted(rows, key=lambda r: [r[key] for key in query["order"].split(",")])
    start = int(query.get("offset", 0))
    return rows[start : start + int(query.get("limit", 1000))]
