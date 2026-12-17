"""Keeps the lists of one person up to date."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    WeelistAuthError,
    WeelistClient,
    WeelistConnectionError,
    WeelistError,
    WeelistItem,
    WeelistList,
)
from .const import (
    ACTIVE_FOR,
    ANNOUNCE_AFTER,
    DOMAIN,
    POLL_ACTIVE,
    POLL_ALWAYS_OPEN,
    POLL_IDLE,
    POLL_WATCHED,
    REFRESH_ALL_EVERY,
    REFRESH_LISTS_EVERY,
    WATCHED_FOR,
)

_LOGGER = logging.getLogger(__name__)

BEGINNING = "1970-01-01T00:00:00+00:00"

type WeelistConfigEntry = ConfigEntry[WeelistCoordinator]


@dataclass(slots=True)
class ListState:
    """A list and what is on it."""

    info: WeelistList
    items: dict[str, WeelistItem] = field(default_factory=dict)

    @property
    def pending(self) -> list[WeelistItem]:
        """Return what is left to do, in the order people see in the app."""
        return sorted(
            (item for item in self.items.values() if not item.done),
            key=lambda item: (item.position, item.created_at, item.id),
        )

    @property
    def completed(self) -> list[WeelistItem]:
        """Return what is ticked off, the latest first."""
        return sorted(
            (item for item in self.items.values() if item.done),
            key=lambda item: (item.updated_at, item.id),
            reverse=True,
        )


class WeelistCoordinator(DataUpdateCoordinator[dict[str, ListState]]):
    """Ask Weelist for changes and share them with the to-do lists.

    Asking for "what changed since last time" is a tiny request, and most of the time the answer
    is empty. The whole lists are only read when Home Assistant starts and every few hours.
    """

    config_entry: WeelistConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: WeelistConfigEntry, client: WeelistClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=POLL_IDLE,
        )
        self.client = client
        self._blocked: set[str] = set()
        self._since = BEGINNING
        self._last_change: datetime | None = None
        self._watchers = 0
        self._opened_at: datetime | None = None
        self._lists_read_at: datetime | None = None
        self._all_read_at: datetime | None = None
        self._added: Counter[str] = Counter()
        self._announcer = Debouncer(
            hass,
            _LOGGER,
            cooldown=ANNOUNCE_AFTER,
            immediate=False,
            function=self._async_announce,
            background=True,
        )
        entry.async_on_unload(self._announcer.async_shutdown)

    @override
    async def _async_update_data(self) -> dict[str, ListState]:
        """Bring the lists up to date."""
        now = dt_util.utcnow()
        try:
            if self._all_read_at is None or now - self._all_read_at >= REFRESH_ALL_EVERY:
                data = await self._read_all()
                self._all_read_at = self._lists_read_at = now
            else:
                data = self.data
                if self._lists_read_at is None or now - self._lists_read_at >= REFRESH_LISTS_EVERY:
                    data = await self._read_lists(data)
                    self._lists_read_at = now
                if await self._read_changes(data):
                    self._last_change = now
        except WeelistAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="connection_removed"
            ) from err
        except WeelistConnectionError as err:
            # Whoever is looking, do not insist: Weelist may be having a hard time.
            self.update_interval = max(self.update_interval or POLL_IDLE, POLL_ACTIVE)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_reach",
                retry_after=err.retry_after,
            ) from err
        except WeelistError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="unexpected_answer"
            ) from err
        self._set_pace(now)
        return data

    @callback
    def async_apply(self, *items: WeelistItem) -> None:
        """Show right away what we just changed, without asking Weelist again."""
        for item in items:
            self._merge(self.data, item)
        now = dt_util.utcnow()
        self._last_change = now
        self._set_pace(now)
        self.async_set_updated_data(self.data)

    async def async_added(self, item: WeelistItem) -> None:
        """Show what we just added and, in a moment, tell the others."""
        self.async_apply(item)
        self._added[item.list_id] += 1
        await self._announcer.async_call()

    async def _async_announce(self) -> None:
        added, self._added = self._added, Counter()
        for list_id, count in added.items():
            if (state := self.data.get(list_id)) is None:
                continue
            try:
                if await self.client.is_shared(state.info):
                    await self.client.announce(state.info, count)
            except WeelistError as err:
                # It is on the list, which is what matters.
                _LOGGER.debug("Could not tell the others about it: %s", err)

    @callback
    def async_forget(self, list_id: str, *item_ids: str) -> None:
        """Take away items that are not on the list any more."""
        if state := self.data.get(list_id):
            for item_id in item_ids:
                state.items.pop(item_id, None)
        self.async_set_updated_data(self.data)

    @callback
    def async_watch(self) -> CALLBACK_TYPE:
        """Somebody opened a list: catch up now and keep up while they look at it."""
        now = dt_util.utcnow()
        self._watchers += 1
        self._opened_at = now
        if self._lists_read_at is not None and now - self._lists_read_at >= POLL_ACTIVE:
            # There may be new lists too.
            self._lists_read_at = None
        self.config_entry.async_create_background_task(
            self.hass,
            self.async_request_refresh(),
            f"{DOMAIN} list opened",
            # The screen first gets what we already know.
            eager_start=False,
        )

        @callback
        def closed() -> None:
            self._watchers -= 1

        return closed

    def _set_pace(self, now: datetime) -> None:
        """Ask more often while somebody is using the lists."""

        def recent(moment: datetime | None, limit: timedelta) -> bool:
            return moment is not None and now - moment < limit

        if self._watchers and (
            recent(self._opened_at, WATCHED_FOR) or recent(self._last_change, WATCHED_FOR)
        ):
            self.update_interval = POLL_WATCHED
        elif recent(self._last_change, ACTIVE_FOR):
            self.update_interval = POLL_ACTIVE
        else:
            self.update_interval = POLL_ALWAYS_OPEN if self._watchers else POLL_IDLE

    async def _read_all(self) -> dict[str, ListState]:
        """Read everything again."""
        self._blocked = await self.client.get_blocked_people()
        data = {list_id: ListState(info) for list_id, info in (await self._visible_lists()).items()}
        for item in await self.client.get_items(data):
            self._see(item)
            self._merge(data, item)
        return data

    async def _read_lists(self, data: dict[str, ListState]) -> dict[str, ListState]:
        """Notice lists that are new, renamed or gone, and read the new ones."""
        lists = await self._visible_lists()
        new = lists.keys() - data.keys()
        updated = {
            list_id: ListState(info, data[list_id].items if list_id in data else {})
            for list_id, info in lists.items()
        }
        if new:
            # `_since` stays: these items may be older than it, and other lists may have
            # changes in between that we have not asked for yet.
            for item in await self.client.get_items(new):
                self._merge(updated, item)
        return updated

    async def _read_changes(self, data: dict[str, ListState]) -> bool:
        """Read what changed since last time. Return whether something did."""
        changes = await self.client.get_changes(data, self._since)
        for item in changes:
            self._see(item)
            self._merge(data, item)
        return bool(changes)

    async def _visible_lists(self) -> dict[str, WeelistList]:
        """Return the lists, without those of people this person blocked."""
        return {
            list_id: info
            for list_id, info in (await self.client.get_lists()).items()
            if info.owner_id not in self._blocked
        }

    def _see(self, item: WeelistItem) -> None:
        """Remember the latest change the server told us about, with its own clock."""
        if _when(item.updated_at) > _when(self._since):
            self._since = item.updated_at

    def _merge(self, data: dict[str, ListState], item: WeelistItem) -> None:
        """Put an item where it belongs: it may be new, changed, deleted or on another list."""
        for list_id, other in data.items():
            if list_id != item.list_id:
                other.items.pop(item.id, None)
        if (state := data.get(item.list_id)) is None:
            return
        if item.deleted or (item.created_by and item.created_by in self._blocked):
            state.items.pop(item.id, None)
            return
        known = state.items.get(item.id)
        if known is None or _when(item.updated_at) >= _when(known.updated_at):
            state.items[item.id] = item


def _when(value: str) -> datetime:
    """Parse a date of the server. Its decimals vary, so dates cannot be compared as text."""
    return datetime.fromisoformat(value)
