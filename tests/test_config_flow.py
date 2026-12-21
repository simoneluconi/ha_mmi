"""Config and options flow tests."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ha_mmi.const import (
    CONF_CAR_ID,
    CONF_CAR_TOKEN,
    CONF_INTERVAL,
    CONF_REGENERATE_TOKEN,
    DOMAIN,
)

from .conftest import TOKEN


async def test_user_flow(hass: HomeAssistant) -> None:
    """Name + car_id, then the token step, then the entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Audi A4", CONF_CAR_ID: "Bad ID!"}
    )
    assert result["errors"] == {CONF_CAR_ID: "invalid_car_id"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Audi A4", CONF_CAR_ID: "a4b9"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "token"
    token = result["description_placeholders"]["car_token"]
    assert len(token) >= 40
    assert result["description_placeholders"]["push_url"].endswith(
        "/api/ha_mmi/push"
    )

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Audi A4"
    assert result["data"] == {"name": "Audi A4", CONF_CAR_ID: "a4b9", CONF_CAR_TOKEN: token}
    assert result["options"] == {
        CONF_INTERVAL: 30,
        "tunnel_bind": "0.0.0.0",
        "tunnel_port": 2223,
        "tunnel_idle_min": 10,
    }
    assert result["result"].unique_id == "a4b9"


async def test_duplicate_car_id(hass: HomeAssistant, config_entry) -> None:
    """The same car_id cannot be added twice."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Other", CONF_CAR_ID: "a4b9"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_show_and_interval(hass: HomeAssistant, setup_integration) -> None:
    """Options show the token and store the interval."""
    entry = setup_integration
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    assert result["description_placeholders"]["car_token"] == TOKEN

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_INTERVAL: 60, CONF_REGENERATE_TOKEN: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_INTERVAL] == 60
    assert entry.data[CONF_CAR_TOKEN] == TOKEN


async def test_options_regenerate_token(
    hass: HomeAssistant, setup_integration, hass_client_no_auth
) -> None:
    """Regenerating the token invalidates the old one at once."""
    entry = setup_integration
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_INTERVAL: 45, CONF_REGENERATE_TOKEN: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "new_token"
    new = result["description_placeholders"]["car_token"]
    assert new != TOKEN
    assert entry.data[CONF_CAR_TOKEN] == new

    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_INTERVAL] == 45
    await hass.async_block_till_done()

    client = await hass_client_no_auth()
    body = {"v": 1, "seq": 1, "boot": 1, "event": "startup"}
    resp = await client.post(
        "/api/ha_mmi/push", json=body, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    assert resp.status == 401
    resp = await client.post(
        "/api/ha_mmi/push", json=body, headers={"Authorization": f"Bearer {new}"}
    )
    assert resp.status == 200
    assert (await resp.json())["interval_s"] == 45
