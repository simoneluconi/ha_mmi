"""Fixtures for MMI Bridge tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.ha_mmi.const import (
    CONF_CAR_ID,
    CONF_CAR_TOKEN,
    CONF_INTERVAL,
    DOMAIN,
)

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "test-token-0123456789abcdefghijklmnopqrstuvwx"
PUSH = "/api/ha_mmi/push"


def load_payload(name: str) -> dict[str, Any]:
    """Load a sample payload."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def auth(token: str = TOKEN) -> dict[str, str]:
    """Authorization header for the car."""
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Allow loading custom_components/ha_mmi."""
    return


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A configured car."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Audi A4",
        unique_id="a4b9",
        data={"name": "Audi A4", CONF_CAR_ID: "a4b9", CONF_CAR_TOKEN: TOKEN},
        options={CONF_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up http (with ip_ban) and the integration."""
    assert await async_setup_component(
        hass,
        "http",
        {"http": {"ip_ban_enabled": True, "login_attempts_threshold": 3}},
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


@pytest.fixture
async def client(hass: HomeAssistant, hass_client_no_auth, setup_integration):
    """HTTP client without a Home Assistant token."""
    return await hass_client_no_auth()
