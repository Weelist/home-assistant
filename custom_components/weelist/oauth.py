"""Connecting a Weelist account, with the person's permission and without their password."""

from typing import override

from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2ImplementationWithPkce,
)

from .const import DOMAIN, SERVER


class WeelistOAuth2Implementation(LocalOAuth2ImplementationWithPkce):
    """Weelist's own application: nobody has to create credentials by hand."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the implementation."""
        super().__init__(
            hass,
            DOMAIN,
            SERVER.client_id,
            SERVER.authorize_url,
            SERVER.token_url,
        )

    @property
    @override
    def name(self) -> str:
        """Return the name people see."""
        return "Weelist"
