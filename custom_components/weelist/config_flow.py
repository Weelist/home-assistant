"""Config flow for Weelist."""

from collections.abc import Mapping
import logging
from typing import Any, override

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlowResult
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler
import jwt

from .const import DOMAIN
from .oauth import WeelistOAuth2Implementation


class WeelistConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Connect a Weelist account."""

    DOMAIN = DOMAIN
    VERSION = 1

    @property
    @override
    def logger(self) -> logging.Logger:
        """Return the logger."""
        return logging.getLogger(__name__)

    @property
    @override
    def extra_authorize_data(self) -> dict[str, str]:
        """Ask for the least: only to know whose lists they are."""
        return {"scope": "email"}

    @override
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Send the person to Weelist to allow the connection."""
        if "my" not in self.hass.config.components:
            # Weelist only sends people back to my.home-assistant.io.
            return self.async_abort(reason="needs_my_home_assistant")
        # There is only one way in, so there is nothing to choose.
        self.flow_impl = WeelistOAuth2Implementation(self.hass)
        self.async_register_implementation(self.hass, self.flow_impl)
        return await self.async_step_auth()

    @override
    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Save the connection."""
        try:
            claims = jwt.decode(data["token"]["access_token"], options={"verify_signature": False})
            user_id = claims["sub"]
        except jwt.InvalidTokenError, KeyError:
            return self.async_abort(reason="oauth_error")

        await self.async_set_unique_id(user_id)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=claims.get("email") or "Weelist", data=data)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start again when the connection is no longer valid."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain why before sending the person to Weelist."""
        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm",
                description_placeholders={"account": self._get_reauth_entry().title},
            )
        return await self.async_step_user()
