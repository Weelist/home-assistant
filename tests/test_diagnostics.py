"""Bug reports."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.weelist.diagnostics import async_get_config_entry_diagnostics

from .conftest import connect
from .fake_weelist import FakeWeelist


async def test_nothing_private(
    hass: HomeAssistant, weelist: FakeWeelist, entry: MockConfigEntry
) -> None:
    """No names, texts, accounts or tokens."""
    weelist.add_item(weelist.add_list("Regalo de Eva"), "Bufanda")
    await connect(hass, entry)
    answer = await async_get_config_entry_diagnostics(hass, entry)
    assert answer["lists"] == [{"own": True, "pending": 1, "completed": 0}]
    for private in ("Eva", "Bufanda", "ana@", entry.unique_id):
        assert private not in str(answer)
