"""The Reboot MMI button (command reboot_mmi)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from homeassistant.components.button import ButtonDeviceClass
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ha_mmi.const import DOMAIN, EVENT_COMMAND_RESULT

from .conftest import PUSH, auth, load_payload

BUTTON = "button.audi_a4_reboot_mmi"


async def _push(client, payload):
    resp = await client.post(PUSH, json=payload, headers=auth())
    assert resp.status == 200
    return await resp.json()


async def _press(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: BUTTON}, blocking=True
    )


def _result_push(cmd_id: str, ok: bool, msg: str) -> dict:
    payload = load_payload("update")
    payload["ack"] = [cmd_id]
    payload["results"] = {cmd_id: {"ok": ok, "msg": msg}}
    return payload


async def test_button_entity(hass: HomeAssistant, client) -> None:
    """Restart device class, config category, translated name."""
    state = hass.states.get(BUTTON)
    assert state is not None
    assert state.attributes["device_class"] == ButtonDeviceClass.RESTART
    assert state.attributes["friendly_name"] == "Audi A4 Reboot MMI"
    entry = er.async_get(hass).async_get(BUTTON)
    assert entry.entity_category is EntityCategory.CONFIG
    assert entry.unique_id == "a4b9_reboot_mmi"


async def test_press_refused_when_offline(hass: HomeAssistant, client) -> None:
    """No push yet, ignition off, or no recent push: error, nothing queued."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data

    with pytest.raises(HomeAssistantError) as err:
        await _press(hass)
    assert err.value.translation_key == "car_offline"

    await _push(client, load_payload("startup"))
    later = dt_util.utcnow() + timedelta(minutes=4)
    with (
        patch("custom_components.ha_mmi.car.dt_util.utcnow", return_value=later),
        pytest.raises(HomeAssistantError) as err,
    ):
        await _press(hass)
    assert err.value.translation_key == "car_offline"

    await _push(client, load_payload("ignition_off"))
    with pytest.raises(HomeAssistantError):
        await _press(hass)
    assert len(car.queue) == 0
    assert "result" not in hass.states.get(BUTTON).attributes


async def test_press_round_trip(hass: HomeAssistant, client) -> None:
    """Press -> reboot_mmi (TTL 60 s, age_s) -> result ok -> attribute + event."""
    events = async_capture_events(hass, EVENT_COMMAND_RESULT)
    await _push(client, load_payload("startup"))
    await _press(hass)
    await hass.async_block_till_done()
    attrs = hass.states.get(BUTTON).attributes
    assert attrs["result"] == "pending"
    cmd_id = attrs["command_id"]

    # One request at a time.
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass)
    assert err.value.translation_key == "reboot_pending"

    body = await _push(client, load_payload("update"))
    (cmd,) = body["commands"]
    assert cmd["id"] == cmd_id and cmd["type"] == "reboot_mmi"
    assert 1 <= cmd["ttl_s"] <= 60
    assert cmd["age_s"] == 0
    assert set(cmd) == {"id", "type", "ttl_s", "age_s"}

    off = load_payload("ignition_off")
    off["ack"] = [cmd_id]
    off["results"] = {cmd_id: {"ok": True, "msg": "rebooting"}}
    body = await _push(client, off)
    await hass.async_block_till_done()
    assert body["commands"] == []
    attrs = hass.states.get(BUTTON).attributes
    assert attrs["result"] == "ok"
    assert attrs["message"] == "rebooting"
    assert [(e.data["type"], e.data["ok"], e.data["msg"]) for e in events] == [
        ("reboot_mmi", True, "rebooting")
    ]


async def test_press_refused_by_car(hass: HomeAssistant, client) -> None:
    """A refusal shows as failed with the car's reason."""
    await _push(client, load_payload("startup"))
    await _press(hass)
    cmd_id = hass.states.get(BUTTON).attributes["command_id"]
    msg = "rate limited: one reboot per 10 min, retry in 412 s"
    await _push(client, _result_push(cmd_id, False, msg))
    await hass.async_block_till_done()
    attrs = hass.states.get(BUTTON).attributes
    assert attrs["result"] == "failed"
    assert attrs["message"] == msg
    # The car answered: a new press is possible.
    await _press(hass)
    assert hass.states.get(BUTTON).attributes["result"] == "pending"


async def test_press_expires(hass: HomeAssistant, client) -> None:
    """Not picked up within the 60 s TTL: expired, never delivered later."""
    await _push(client, load_payload("startup"))
    await _press(hass)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    assert hass.states.get(BUTTON).attributes["result"] == "expired"
    later = dt_util.utcnow() + timedelta(seconds=62)
    with patch("custom_components.ha_mmi.car.dt_util.utcnow", return_value=later):
        body = await _push(client, load_payload("update"))
    assert body["commands"] == []
