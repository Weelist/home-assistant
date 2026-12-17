"""Information to attach to a bug report. It never includes names, texts or accounts."""

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import WeelistConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: WeelistConfigEntry
) -> dict[str, Any]:
    """Return how many things there are, not what they are."""
    coordinator = entry.runtime_data
    return {
        "last_update_success": coordinator.last_update_success,
        "update_interval": str(coordinator.update_interval),
        "lists": [
            {
                "own": state.info.owner_id == entry.unique_id,
                "pending": len(state.pending),
                "completed": len(state.completed),
            }
            for state in coordinator.data.values()
        ],
    }
