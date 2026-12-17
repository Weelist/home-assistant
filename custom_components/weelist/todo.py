"""Every Weelist list is a to-do list in Home Assistant."""

from collections.abc import Awaitable, Callable
from typing import override

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import (
    ItemChanges,
    WeelistAuthError,
    WeelistConnectionError,
    WeelistError,
    WeelistItem,
)
from .const import DOMAIN, MAX_QUANTITY, MAX_TEXT
from .coordinator import ListState, WeelistConfigEntry, WeelistCoordinator
from .order import moves, position_at_top

# Changes go one by one, so two items added at once keep their order.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WeelistConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a to-do list for every Weelist list, and follow the lists that come and go."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def follow_lists() -> None:
        current = set(coordinator.data)
        if new := current - known:
            async_add_entities(WeelistTodoList(coordinator, list_id) for list_id in new)
        if gone := known - current:
            registry = er.async_get(hass)
            for list_id in gone:
                if entity_id := registry.async_get_entity_id(
                    "todo", DOMAIN, unique_id(coordinator, list_id)
                ):
                    registry.async_remove(entity_id)
        known.clear()
        known.update(current)

    # Lists that disappeared while Home Assistant was not running. They go first, so a new list with
    # the same name gets the same entity ID.
    registry = er.async_get(hass)
    wanted = {unique_id(coordinator, list_id) for list_id in coordinator.data}
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id not in wanted:
            registry.async_remove(entity.entity_id)

    follow_lists()
    entry.async_on_unload(coordinator.async_add_listener(follow_lists))


def unique_id(coordinator: WeelistCoordinator, list_id: str) -> str:
    """Two people of the same home can connect the same shared list."""
    return f"{coordinator.config_entry.unique_id}_{list_id}"


class WeelistTodoList(CoordinatorEntity[WeelistCoordinator], TodoListEntity):
    """A Weelist list."""

    _attr_has_entity_name = True
    _attr_translation_key = "list"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.MOVE_TODO_ITEM
        # The quantity: "Milk", "2 L".
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: WeelistCoordinator, list_id: str) -> None:
        """Initialize the list."""
        super().__init__(coordinator)
        self._list_id = list_id
        self._attr_unique_id = unique_id(coordinator, list_id)
        self._last_info = coordinator.data[list_id].info

    @property
    def _state(self) -> ListState | None:
        return self.coordinator.data.get(self._list_id)

    @property
    @override
    def available(self) -> bool:
        """Return whether the list is still there."""
        return super().available and self._state is not None

    @property
    @override
    def name(self) -> str:
        """Return the name of the list, also when somebody renames it."""
        if state := self._state:
            self._last_info = state.info
        return self._last_info.name

    @property
    @override
    def todo_items(self) -> list[TodoItem] | None:
        """Return what is pending and then what is ticked off, as in the app."""
        if (state := self._state) is None:
            return None
        return [_todo_item(item) for item in (*state.pending, *state.completed)]

    # Home Assistant marks this as final, but there is no other way to know somebody is looking.
    # If it ever changes, only the speed is lost, and test_somebody_is_looking tells us.
    @callback  # type: ignore[misc]
    @override
    def async_subscribe_updates(
        self, listener: Callable[[list[TodoItem] | None], None]
    ) -> CALLBACK_TYPE:
        """Home Assistant calls this when somebody opens the list on a screen."""
        unsubscribe = super().async_subscribe_updates(listener)
        closed = self.coordinator.async_watch()

        @callback
        def stop() -> None:
            unsubscribe()
            closed()

        return stop

    @override
    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add an item at the top, like the app does."""
        state = self._require_state()
        added = await self._ask(
            self.coordinator.client.add_item(
                self._list_id,
                _text(item.summary),
                _quantity(item.description),
                position_at_top([pending.position for pending in state.pending]),
            )
        )
        await self.coordinator.async_added(added)

    @override
    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Change the text or quantity of an item, or tick it off."""
        known = self._require_item(item.uid)
        changes: ItemChanges = {}
        if item.summary is not None and item.summary.strip() != known.text:
            changes["text"] = _text(item.summary)
        if (quantity := _quantity(item.description)) != known.quantity:
            changes["quantity"] = quantity
        done = item.status == TodoItemStatus.COMPLETED
        if item.status is not None and done != known.done:
            changes["done"] = done
        if changes:
            await self._change(known.id, changes)

    @override
    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Move items to the Weelist bin, where they can be recovered for 30 days."""
        deleted: list[str] = []
        try:
            for uid in uids:
                await self._ask(self.coordinator.client.delete_item(uid))
                deleted.append(uid)
        finally:
            if deleted:
                self.coordinator.async_forget(self._list_id, *deleted)

    @override
    async def async_move_todo_item(self, uid: str, previous_uid: str | None = None) -> None:
        """Move an item right below another one, or to the top."""
        pending = [(item.id, item.position) for item in self._require_state().pending]
        for item_id, position in moves(pending, uid, previous_uid).items():
            await self._change(item_id, {"position": position})

    async def _change(self, item_id: str, changes: ItemChanges) -> None:
        changed = await self._ask(self.coordinator.client.update_item(item_id, changes))
        if changed is None:
            # Somebody deleted it in the meantime.
            self.coordinator.async_forget(self._list_id, item_id)
            raise _not_found()
        self.coordinator.async_apply(changed)

    async def _ask[T](self, request: Awaitable[T]) -> T:
        """Turn the errors of the client into messages people understand."""
        try:
            return await request
        except WeelistAuthError as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="connection_removed"
            ) from err
        except WeelistConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_reach"
            ) from err
        except WeelistError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_allowed"
            ) from err

    def _require_state(self) -> ListState:
        if (state := self._state) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="list_not_found"
            )
        return state

    def _require_item(self, uid: str | None) -> WeelistItem:
        if (known := self._require_state().items.get(uid or "")) is None:
            raise _not_found()
        return known


def _not_found() -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key="item_not_found")


def _todo_item(item: WeelistItem) -> TodoItem:
    return TodoItem(
        uid=item.id,
        summary=item.text,
        description=item.quantity,
        status=TodoItemStatus.COMPLETED if item.done else TodoItemStatus.NEEDS_ACTION,
    )


def _text(value: str | None) -> str:
    """Check the text of an item. Weelist has the same limit in its apps."""
    text = " ".join((value or "").split())
    if not text:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="empty_text")
    if len(text) > MAX_TEXT:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="text_too_long",
            translation_placeholders={"max": str(MAX_TEXT)},
        )
    return text


def _quantity(value: str | None) -> str | None:
    """Check the quantity. An empty one means there is none."""
    quantity = " ".join((value or "").split())
    if len(quantity) > MAX_QUANTITY:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="quantity_too_long",
            translation_placeholders={"max": str(MAX_QUANTITY)},
        )
    return quantity or None
