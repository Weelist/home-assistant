"""Weelist shared lists in Home Assistant."""

from contextlib import suppress

from homeassistant.const import CONF_ACCESS_TOKEN, Platform, __version__
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    OAuth2TokenRequestError,
    OAuth2TokenRequestReauthError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import (
    OAuth2Session,
    async_register_implementation,
)
from homeassistant.loader import async_get_integration

from .api import (
    WeelistAuthError,
    WeelistClient,
    WeelistConnectionError,
    WeelistError,
)
from .const import DOMAIN, SERVER
from .coordinator import WeelistConfigEntry, WeelistCoordinator
from .oauth import WeelistOAuth2Implementation

PLATFORMS = [Platform.TODO]


async def async_setup_entry(hass: HomeAssistant, entry: WeelistConfigEntry) -> bool:
    """Connect to a Weelist account."""
    coordinator = WeelistCoordinator(hass, entry, await _async_client(hass, entry))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WeelistConfigEntry) -> bool:
    """Disconnect from a Weelist account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: WeelistConfigEntry) -> None:
    """Sign out, so Home Assistant leaves the list of connections of the Weelist app."""
    client = await _async_client(hass, entry)
    with suppress(WeelistError):
        await client.close_session()


async def _async_client(hass: HomeAssistant, entry: WeelistConfigEntry) -> WeelistClient:
    """Return a client that acts as the person who connected Weelist."""
    implementation = WeelistOAuth2Implementation(hass)
    async_register_implementation(hass, DOMAIN, implementation)
    session = OAuth2Session(hass, entry, implementation)

    async def get_token() -> str:
        """Return a token that is still valid, renewing it if needed."""
        try:
            await session.async_ensure_token_valid()
        except OAuth2TokenRequestReauthError as err:
            raise WeelistAuthError("Weelist did not renew the connection") from err
        except OAuth2TokenRequestError as err:
            raise WeelistConnectionError("Could not renew the connection") from err
        return session.token[CONF_ACCESS_TOKEN]

    integration = await async_get_integration(hass, DOMAIN)
    assert entry.unique_id
    return WeelistClient(
        async_get_clientsession(hass),
        SERVER,
        entry.unique_id,
        get_token,
        f"Weelist/{integration.version} HomeAssistant/{__version__}",
    )
