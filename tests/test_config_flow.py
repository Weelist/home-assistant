"""Connecting an account."""

from typing import Any
from urllib.parse import parse_qs, urlsplit

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.weelist.const import DOMAIN, SERVER

from .conftest import token
from .fake_weelist import ANA, BRUNO, FakeWeelist

BACK = "https://my.home-assistant.io/redirect/oauth"


@pytest.fixture(autouse=True)
async def my_home_assistant(hass: HomeAssistant) -> None:
    """Every normal Home Assistant has it."""
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("my")


async def allow(
    hass: HomeAssistant,
    client: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    result: dict[str, Any],
    **claims: Any,
) -> dict[str, Any]:
    """Do what the person does in the browser: allow, and come back."""
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    url = urlsplit(result["url"])
    query = {key: values[0] for key, values in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == SERVER.authorize_url
    assert query["client_id"] == SERVER.client_id
    assert query["redirect_uri"] == BACK
    assert query["scope"] == "email"
    assert query["code_challenge_method"] == "S256"

    aioclient_mock.post(SERVER.token_url, json=token(**claims))
    answer = await (await client()).get(f"/auth/external/callback?code=abcd&state={query['state']}")
    assert answer.status == 200
    return await hass.config_entries.flow.async_configure(result["flow_id"])


async def test_connect(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    weelist: FakeWeelist,
) -> None:
    """One button, no credentials to copy and no password."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await allow(hass, hass_client_no_auth, aioclient_mock, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "ana@example.com"
    assert result["result"].unique_id == ANA
    sent = aioclient_mock.mock_calls[0][2]
    assert "code_verifier" in sent
    assert not sent.get("client_secret")


async def test_same_account_twice(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
) -> None:
    """The same account cannot be connected twice."""
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await allow(hass, hass_client_no_auth, aioclient_mock, result)
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("user_id", "reason"), [(ANA, "reauth_successful"), (BRUNO, "wrong_account")]
)
async def test_connect_again(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    weelist: FakeWeelist,
    entry: MockConfigEntry,
    user_id: str,
    reason: str,
) -> None:
    """After disconnecting, only the same account can come back."""
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await allow(hass, hass_client_no_auth, aioclient_mock, result, user_id=user_id)
    assert result["reason"] == reason


async def test_without_my_home_assistant(hass: HomeAssistant) -> None:
    """Say what is missing instead of failing at Weelist."""
    hass.config.components.remove("my")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["reason"] == "needs_my_home_assistant"
