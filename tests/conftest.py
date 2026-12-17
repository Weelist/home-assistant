"""Fixtures for the tests."""

import time
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import jwt
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.weelist.const import DOMAIN

from .fake_weelist import ANA, FakeWeelist


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration."""


def access_token(user_id: str = ANA, email: str = "ana@example.com") -> str:
    """Return a token like those of Weelist."""
    return jwt.encode(
        {"sub": user_id, "email": email, "client_id": "client-id"},
        "a secret that is long enough for the tests",
        algorithm="HS256",
    )


def token(expires_in: int = 3600, **claims: Any) -> dict[str, Any]:
    """Return what Weelist gives when somebody allows the connection."""
    return {
        "access_token": access_token(**claims),
        "refresh_token": "refresh",
        "token_type": "bearer",
        "expires_in": expires_in,
        "expires_at": time.time() + expires_in,
    }


@pytest.fixture
def weelist(aioclient_mock: AiohttpClientMocker) -> FakeWeelist:
    """Return an empty Weelist."""
    fake = FakeWeelist()
    fake.install(aioclient_mock)
    return fake


@pytest.fixture
def entry() -> MockConfigEntry:
    """Return the connection of Ana."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="ana@example.com",
        unique_id=ANA,
        data={"auth_implementation": DOMAIN, "token": token()},
    )


async def connect(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Start the integration."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
