"""Client for the Weelist data API.

It acts as the person who connected Weelist: the server only shows and changes what that person
could see and change in the Weelist app.
"""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from itertools import batched
import logging
from typing import Any, Self, TypedDict

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout

from .const import Server

_LOGGER = logging.getLogger(__name__)

TIMEOUT = ClientTimeout(total=20)
PAGE = 1000
LISTS_PER_REQUEST = 50
ITEM_FIELDS = (
    "id,list_id,content,quantity,is_done,orden,created_by,created_at,updated_at,deleted_at"
)


class WeelistError(Exception):
    """Weelist answered something we did not expect."""


class WeelistConnectionError(WeelistError):
    """Weelist could not be reached, or is busy."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        """Keep how long the server asked us to wait."""
        super().__init__(message)
        self.retry_after = retry_after


class WeelistAuthError(WeelistError):
    """The connection was removed from the Weelist app, or is no longer valid."""


class WeelistNotAllowedError(WeelistError):
    """This person may not do that, for example on a list they left."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WeelistList:
    """A list, owned by the person or shared with them."""

    id: str
    name: str
    owner_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class WeelistItem:
    """Something on a list."""

    id: str
    list_id: str
    text: str
    quantity: str | None
    done: bool
    position: float
    created_by: str | None
    created_at: str
    updated_at: str
    deleted: bool

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> Self:
        """Build an item from a row of the data API."""
        return cls(
            id=row["id"],
            list_id=row["list_id"],
            text=row["content"],
            quantity=row.get("quantity") or None,
            done=bool(row["is_done"]),
            position=float(row.get("orden") or 0),
            created_by=row.get("created_by"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            deleted=row.get("deleted_at") is not None,
        )


class ItemChanges(TypedDict, total=False):
    """What to change in an item. What is missing stays as it is."""

    text: str
    quantity: str | None
    done: bool
    position: float


class WeelistClient:
    """Read and change the lists of one person."""

    def __init__(
        self,
        session: ClientSession,
        server: Server,
        user_id: str,
        get_token: Callable[[], Awaitable[str]],
        user_agent: str,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._server = server
        self._user_id = user_id
        self._get_token = get_token
        self._user_agent = user_agent

    async def get_lists(self) -> dict[str, WeelistList]:
        """Return the lists this person owns or was invited to."""
        fields = "id,name,owner_id"
        own = await self._request(
            "GET", "lists", {"select": fields, "owner_id": f"eq.{self._user_id}"}
        )
        shared = await self._request(
            "GET",
            "list_members",
            {"select": f"lists({fields})", "user_id": f"eq.{self._user_id}"},
        )
        return {
            row["id"]: WeelistList(id=row["id"], name=row["name"], owner_id=row["owner_id"])
            for row in (*own, *(member["lists"] for member in shared))
            # The list of a membership is empty if it was deleted a moment ago.
            if row
        }

    async def get_blocked_people(self) -> set[str]:
        """Return the people this person blocked: the app hides what they wrote."""
        rows = await self._request("POST", "rpc/get_blocked_user_ids", json={})
        return {row if isinstance(row, str) else row["get_blocked_user_ids"] for row in rows or []}

    async def get_items(self, list_ids: Iterable[str]) -> list[WeelistItem]:
        """Return everything on these lists, except what is in the bin."""
        return await self._items(list_ids, {"deleted_at": "is.null", "order": "id"})

    async def get_changes(self, list_ids: Iterable[str], since: str) -> list[WeelistItem]:
        """Return what changed on these lists after `since`, deleted items included."""
        return await self._items(list_ids, {"updated_at": f"gt.{since}", "order": "updated_at,id"})

    async def add_item(
        self, list_id: str, text: str, quantity: str | None, position: float
    ) -> WeelistItem:
        """Add an item and return it."""
        rows = await self._request(
            "POST",
            "list_items",
            {"select": ITEM_FIELDS},
            json={
                "list_id": list_id,
                "content": text,
                "quantity": quantity,
                "orden": position,
                "created_by": self._user_id,
            },
            returning=True,
        )
        return WeelistItem.from_row(rows[0])

    async def update_item(self, item_id: str, changes: ItemChanges) -> WeelistItem | None:
        """Change an item and return it, or None if it is not there any more."""
        row: dict[str, Any] = {}
        if "text" in changes:
            row["content"] = changes["text"]
        if "quantity" in changes:
            row["quantity"] = changes["quantity"]
        if "done" in changes:
            row["is_done"] = changes["done"]
            row["completed_by"] = self._user_id if changes["done"] else None
        if "position" in changes:
            row["orden"] = changes["position"]
        rows = await self._request(
            "PATCH",
            "list_items",
            {"select": ITEM_FIELDS, "id": f"eq.{item_id}", "deleted_at": "is.null"},
            json=row,
            returning=True,
        )
        return WeelistItem.from_row(rows[0]) if rows else None

    async def delete_item(self, item_id: str) -> None:
        """Move an item to the bin, where Weelist keeps it for 30 days."""
        await self._request("POST", "rpc/borrar_item", json={"p_item_id": item_id})

    async def is_shared(self, info: WeelistList) -> bool:
        """Return whether somebody else is on this list."""
        if info.owner_id != self._user_id:
            return True
        rows = await self._request(
            "GET",
            "list_members",
            {"select": "user_id", "list_id": f"eq.{info.id}", "limit": "2"},
        )
        return any(row["user_id"] != self._user_id for row in rows)

    async def announce(self, info: WeelistList, count: int) -> None:
        """Tell the others that something was added, as the app does.

        Weelist writes it in the language of each person and respects who turned these off.
        """
        await self._send(
            "POST",
            self._server.notify_url,
            json={
                "listId": info.id,
                "type": "item_activity",
                "excludeUserId": self._user_id,
                "clave": "itemActivityOne" if count == 1 else "itemActivityMany",
                "datos": {"count": count},
                "title": info.name,
                "body": f"{count} new on {info.name}",
            },
        )

    async def close_session(self) -> None:
        """Sign this connection out, so it leaves the list of connections in the app."""
        await self._request("POST", "rpc/reloj_cerrar_sesion", json={})

    async def _items(self, list_ids: Iterable[str], filters: dict[str, str]) -> list[WeelistItem]:
        items: list[WeelistItem] = []
        for ids in batched(sorted(list_ids), LISTS_PER_REQUEST, strict=False):
            offset = 0
            while True:
                rows = await self._request(
                    "GET",
                    "list_items",
                    {
                        "select": ITEM_FIELDS,
                        "list_id": f"in.({','.join(ids)})",
                        **filters,
                        "limit": str(PAGE),
                        "offset": str(offset),
                    },
                )
                items += [WeelistItem.from_row(row) for row in rows]
                if len(rows) < PAGE:
                    break
                offset += PAGE
        return items

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
        *,
        json: dict[str, Any] | None = None,
        returning: bool = False,
    ) -> Any:
        """Ask the data API."""
        return await self._send(
            method,
            f"{self._server.data_url}/{path}",
            params,
            json=json,
            returning=returning,
        )

    async def _send(
        self,
        method: str,
        url: str,
        params: dict[str, str] | None = None,
        *,
        json: dict[str, Any] | None = None,
        returning: bool = False,
    ) -> Any:
        headers = {
            "apikey": self._server.key,
            "Authorization": f"Bearer {await self._get_token()}",
            "User-Agent": self._user_agent,
        }
        if returning:
            headers["Prefer"] = "return=representation"
        try:
            async with self._session.request(
                method,
                url,
                params=params,
                json=json,
                headers=headers,
                timeout=TIMEOUT,
            ) as response:
                if response.status >= 400:
                    await self._raise(response)
                if response.status == 204:
                    return None
                return await response.json(content_type=None)
        except (ClientError, TimeoutError) as err:
            raise WeelistConnectionError(f"Could not reach Weelist: {err!r}") from err
        except ValueError as err:
            raise WeelistError("Weelist answered something that is not JSON") from err

    @staticmethod
    async def _raise(response: ClientResponse) -> None:
        """Turn an error answer into one of our exceptions, without logging its content."""
        try:
            body = await response.json(content_type=None)
            reason = str(body.get("message", "")) if isinstance(body, dict) else ""
        except ValueError:
            reason = ""
        status = response.status
        _LOGGER.debug("Weelist answered %s (%s)", status, reason)
        # The person removed the connection in the app: their token stops working at once.
        if status == 401 or reason in ("sesion_cerrada", "cliente_no_permitido"):
            raise WeelistAuthError("The connection with Weelist is no longer valid")
        if status == 403:
            raise WeelistNotAllowedError("Weelist did not allow this")
        if status in (402, 408, 429) or status >= 500:
            after = response.headers.get("Retry-After", "")
            raise WeelistConnectionError(
                f"Weelist is busy ({status})", int(after) if after.isdigit() else None
            )
        raise WeelistError(f"Weelist answered {status}")
