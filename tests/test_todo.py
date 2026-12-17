"""The lists in Home Assistant."""

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.todo.const import DATA_COMPONENT
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.weelist.const import DOMAIN

from .conftest import connect
from .fake_weelist import ANA, BRUNO, EVA, FakeWeelist


async def items(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]]:
    """Return what Home Assistant shows on a list."""
    answer = await hass.services.async_call(
        "todo",
        "get_items",
        {"status": ["needs_action", "completed"]},
        target={"entity_id": entity_id},
        blocking=True,
        return_response=True,
    )
    return answer[entity_id]["items"]


async def call(hass: HomeAssistant, action: str, **data: Any) -> None:
    """Do something with the shopping list."""
    await hass.services.async_call(
        "todo", action, data, target={"entity_id": "todo.compra"}, blocking=True
    )


async def wait(hass: HomeAssistant, freezer: FrozenDateTimeFactory, **time: int) -> None:
    """Let time pass."""
    freezer.tick(timedelta(**time))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def shopping(weelist: FakeWeelist) -> str:
    """Return a list with a few things."""
    list_id = weelist.add_list("Compra", shared_with=BRUNO)
    weelist.add_item(list_id, "Pan")
    weelist.add_item(list_id, "Leche", quantity="2 L")
    weelist.add_item(list_id, "Huevos", is_done=True)
    return list_id


async def test_lists_and_items(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """Own and shared lists are there, in the same order as in the app."""
    weelist.add_list("Viaje", owner=BRUNO, shared_with=ANA)
    weelist.add_list("De otra gente", owner=BRUNO)
    await connect(hass, entry)

    assert hass.states.get("todo.compra").state == "2"
    assert hass.states.get("todo.viaje").state == "0"
    assert hass.states.get("todo.de_otra_gente") is None
    assert [
        (i["summary"], i.get("description"), i["status"]) for i in await items(hass, "todo.compra")
    ] == [
        ("Pan", None, "needs_action"),
        ("Leche", "2 L", "needs_action"),
        ("Huevos", None, "completed"),
    ]


async def test_blocked_people_stay_out(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """Like in the app: neither their lists nor what they write."""
    weelist.blocked.add(EVA)
    weelist.add_list("De Eva", owner=EVA, shared_with=ANA)
    weelist.add_item(shopping, "Cosa de Eva", created_by=EVA)
    await connect(hass, entry)

    assert hass.states.get("todo.de_eva") is None
    assert hass.states.get("todo.compra").state == "2"


async def test_add(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """New things go to the top, with their quantity."""
    await connect(hass, entry)
    await call(hass, "add_item", item="  Yogures ", description="6")

    assert [i["summary"] for i in await items(hass, "todo.compra")][:2] == [
        "Yogures",
        "Pan",
    ]
    row = weelist.named("Yogures")
    assert (row["quantity"], row["orden"], row["created_by"]) == ("6", 0.0, ANA)


async def test_tell_the_others(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """Like the app: one notice for everything added in a row, and none if nobody else is there."""
    weelist.add_list("Solo yo")
    await connect(hass, entry)
    await call(hass, "add_item", item="Arroz")
    await call(hass, "add_item", item="Sal")
    await hass.services.async_call(
        "todo",
        "add_item",
        {"item": "Secreto"},
        target={"entity_id": "todo.solo_yo"},
        blocking=True,
    )
    assert weelist.announced == []
    await wait(hass, freezer, seconds=11)

    assert [(n["listId"], n["clave"], n["datos"]) for n in weelist.announced] == [
        (shopping, "itemActivityMany", {"count": 2})
    ]


async def test_remove_the_integration(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """It also leaves the list of connections of the Weelist app."""
    await connect(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    assert weelist.signed_out


async def test_tick_rename_and_quantity(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """Every change sends only what changed."""
    await connect(hass, entry)
    await call(hass, "update_item", item="Pan", status="completed")
    assert weelist.named("Pan")["completed_by"] == ANA
    assert hass.states.get("todo.compra").state == "1"

    await call(hass, "update_item", item="Pan", status="needs_action")
    assert weelist.named("Pan")["completed_by"] is None

    await call(hass, "update_item", item="Leche", rename="Leche entera")
    assert weelist.named("Leche entera")["quantity"] == "2 L"

    await call(hass, "update_item", item="Leche entera", description="3 L")
    assert weelist.named("Leche entera")["quantity"] == "3 L"


async def test_delete(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """Things go to the bin of Weelist, they are not destroyed."""
    await connect(hass, entry)
    await call(hass, "remove_item", item="Pan")
    await call(hass, "remove_completed_items")

    assert [i["summary"] for i in await items(hass, "todo.compra")] == ["Leche"]
    assert weelist.named("Pan")["deleted_at"]
    assert weelist.named("Huevos")["deleted_at"]


async def test_move(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """Dragging an item in the Home Assistant card moves it in Weelist."""
    weelist.add_item(shopping, "Queso")
    await connect(hass, entry)
    client = await hass_ws_client(hass)
    uids = {i["summary"]: i["uid"] for i in await items(hass, "todo.compra")}

    async def drag(what: str, below: str | None) -> list[str]:
        message = {"entity_id": "todo.compra", "uid": uids[what]}
        if below:
            message["previous_uid"] = uids[below]
        await client.send_json_auto_id({"type": "todo/item/move", **message})
        assert (await client.receive_json())["success"]
        return [i["summary"] for i in await items(hass, "todo.compra")][:3]

    assert await drag("Queso", None) == ["Queso", "Pan", "Leche"]
    assert await drag("Queso", "Pan") == ["Pan", "Queso", "Leche"]


async def test_changes_made_in_the_app(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """What other people do shows up, and quiet times cost one tiny request."""
    await connect(hass, entry)
    whole = weelist.count("GET", "list_items")

    weelist.add_item(shopping, "Arroz", created_by=BRUNO)
    weelist.change(weelist.named("Pan")["id"], is_done=True)
    weelist.change(weelist.named("Leche")["id"], deleted_at=weelist.tick())
    await wait(hass, freezer, minutes=5, seconds=1)
    assert [(i["summary"], i["status"]) for i in await items(hass, "todo.compra")] == [
        ("Arroz", "needs_action"),
        ("Pan", "completed"),
        ("Huevos", "completed"),
    ]

    # Somebody is using the list: for a while we ask every minute.
    weelist.add_item(shopping, "Sal")
    await wait(hass, freezer, minutes=1, seconds=1)
    assert hass.states.get("todo.compra").state == "2"
    assert weelist.count("GET", "list_items") == whole + 2

    # Then we calm down.
    for _ in range(12):
        await wait(hass, freezer, minutes=1, seconds=1)
    calm = weelist.count("GET", "list_items")
    await wait(hass, freezer, minutes=2)
    assert weelist.count("GET", "list_items") == calm


async def test_somebody_is_looking(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """With the list open, what others do shows up in seconds."""
    await connect(hass, entry)
    await wait(hass, freezer, minutes=2)
    weelist.change(weelist.named("Pan")["id"], is_done=True)
    trip = weelist.add_list("Viaje")
    weelist.add_item(trip, "Crema")

    # Opening it brings what changed since the last time, and the lists that are new.
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "todo/item/subscribe", "entity_id": "todo.compra"})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("todo.compra").state == "1"
    assert hass.states.get("todo.viaje").state == "1"

    # And while it is open, we keep up.
    weelist.change(weelist.named("Leche")["id"], is_done=True)
    await wait(hass, freezer, seconds=11)
    assert hass.states.get("todo.compra").state == "0"

    # If Weelist has a problem, we do not insist.
    weelist.fail = (503, {}, {})
    await wait(hass, freezer, seconds=11)
    weelist.fail = None
    failed = weelist.count("GET", "list_items")
    await wait(hass, freezer, seconds=31)
    assert weelist.count("GET", "list_items") == failed
    await wait(hass, freezer, seconds=31)
    assert weelist.count("GET", "list_items") == failed + 1


async def test_a_tablet_on_the_wall(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """A list that is always open does not ask every few seconds for ever: requests cost."""
    await connect(hass, entry)
    close = hass.data[DATA_COMPONENT].get_entity("todo.compra").async_subscribe_updates(print)
    for _ in range(20):
        await wait(hass, freezer, seconds=11)
    quiet = weelist.count("GET", "list_items")
    for _ in range(6):
        await wait(hass, freezer, minutes=1)
    assert weelist.count("GET", "list_items") == quiet + 3

    # Something happens: we keep up again.
    weelist.change(weelist.named("Pan")["id"], is_done=True)
    await wait(hass, freezer, minutes=2, seconds=1)
    assert hass.states.get("todo.compra").state == "1"
    weelist.change(weelist.named("Leche")["id"], is_done=True)
    await wait(hass, freezer, seconds=11)
    assert hass.states.get("todo.compra").state == "0"

    # The tablet is switched off, and some time later nobody is using the list.
    close()
    for _ in range(12):
        await wait(hass, freezer, minutes=1, seconds=1)
    closed = weelist.count("GET", "list_items")
    await wait(hass, freezer, minutes=2, seconds=1)
    assert weelist.count("GET", "list_items") == closed


async def test_lists_that_come_and_go(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """New, renamed and deleted lists, without touching Home Assistant."""
    trip = weelist.add_list("Viaje")
    await connect(hass, entry)

    new = weelist.add_list("Casa", owner=BRUNO, shared_with=ANA)
    weelist.add_item(new, "Bombillas", created_at="2026-01-01T00:00:00+00:00")
    weelist.lists[shopping]["name"] = "Compra de la semana"
    del weelist.lists[trip]
    await wait(hass, freezer, minutes=31)

    assert hass.states.get("todo.casa").state == "1"
    assert hass.states.get("todo.viaje") is None
    assert er.async_get(hass).async_get("todo.viaje") is None
    assert hass.states.get("todo.compra").name == "Compra de la semana"


async def test_a_list_made_again(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry, shopping: str
) -> None:
    """Automations keep working when somebody deletes a list and makes it again."""
    await connect(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    del weelist.lists[shopping]
    weelist.add_item(weelist.add_list("Compra"), "Pan")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("todo.compra").state == "1"


async def test_weelist_is_down(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """Nothing is lost, people get a clear message, and it comes back by itself."""
    await connect(hass, entry)
    weelist.fail = (503, {}, {})
    with pytest.raises(HomeAssistantError, match="could not be reached"):
        await call(hass, "add_item", item="Arroz")
    await wait(hass, freezer, minutes=6)
    assert hass.states.get("todo.compra").state == STATE_UNAVAILABLE

    weelist.fail = None
    await wait(hass, freezer, minutes=6)
    assert hass.states.get("todo.compra").state == "2"


async def test_disconnected_in_the_app(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
) -> None:
    """Home Assistant asks to connect again when the person removed the connection."""
    await connect(hass, entry)
    weelist.fail = (403, {"code": "42501", "message": "sesion_cerrada"}, {})
    await wait(hass, freezer, minutes=6)

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"item": "a" * 501}, "up to 500"),
        ({"item": "Pan", "description": "1" * 51}, "up to 50"),
    ],
)
async def test_limits(
    hass: HomeAssistant,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    shopping: str,
    data: dict[str, str],
    message: str,
) -> None:
    """The same limits as in the app, with a message people understand."""
    await connect(hass, entry)
    with pytest.raises(ServiceValidationError, match=message):
        await call(hass, "add_item", **data)
