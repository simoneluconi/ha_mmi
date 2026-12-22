"""binary_sensor.<car>_mmi_awake: the MMI is up and the car keeps reporting (hamib 0.3.9)."""

from __future__ import annotations

from datetime import timedelta

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ha_mmi.const import AWAKE_WINDOW

from .conftest import PUSH, auth, load_payload

AWAKE = "binary_sensor.audi_a4_mmi_awake"


async def _push(client, payload) -> dict:
    resp = await client.post(PUSH, json=payload, headers=auth())
    assert resp.status == 200
    return await resp.json()


def _off_push(seq: int, event: str = "update", **fields) -> dict:
    """A push of the same daemon run with the ignition off."""
    return {
        "v": 1, "car_id": "a4b9", "seq": seq, "boot": 17, "uptime_s": 100 + seq,
        "event": event, "ignition": False, "sensors": {}, **fields,
    }


async def test_on_with_the_ignition_on(hass: HomeAssistant, client) -> None:
    """Pushes with the ignition on (no awake key): awake, diagnostic entity."""
    assert hass.states.get(AWAKE).state == STATE_OFF  # nothing pushed yet
    await _push(client, load_payload("startup"))
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_ON
    assert state.attributes["ignition_off_reports"] is False
    until = dt_util.parse_datetime(state.attributes["until"])
    assert timedelta(seconds=AWAKE_WINDOW - 5) < until - dt_util.utcnow() <= timedelta(
        seconds=AWAKE_WINDOW
    )
    entry = er.async_get(hass).async_get(AWAKE)
    assert entry.entity_category is EntityCategory.DIAGNOSTIC
    assert entry.unique_id == "a4b9_mmi_awake"


async def test_ignition_off_without_awake_reporting(hass: HomeAssistant, client) -> None:
    """The ignition-off push of a daemon without awake reporting ends it at once."""
    await _push(client, load_payload("startup"))
    await _push(client, _off_push(2, "ignition_off"))
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_OFF
    assert state.attributes["until"] is None
    assert hass.states.get("binary_sensor.audi_a4_ignition").state == STATE_OFF


async def test_awake_reporting_with_the_ignition_off(hass: HomeAssistant, client) -> None:
    """ignition_off with awake true, reports, then awake false; a boot with the ignition off."""
    await _push(client, load_payload("startup"))
    await _push(client, _off_push(2, "ignition_off", awake=True))
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_ON
    assert state.attributes["ignition_off_reports"] is True
    assert hass.states.get("binary_sensor.audi_a4_ignition").state == STATE_OFF

    await _push(client, _off_push(3, awake=True, sensors={"fuel_level": 55}))
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_ON
    assert hass.states.get("sensor.audi_a4_fuel_level").state == "55"

    # the MMI goes to sleep: one awake false push
    await _push(client, _off_push(4, awake=False))
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_OFF

    # unlocked: the MMI boots with the ignition off, startup push of a new run
    boot = load_payload("startup")
    boot.update(boot=18, seq=1, ignition=False, awake=True)
    await _push(client, boot)
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_ON
    assert state.attributes["ignition_off_reports"] is True

    # ignition on again: plain pushes, still awake, no longer "with the ignition off"
    on = load_payload("update")
    on.update(boot=18, seq=2, event="ignition_on")
    await _push(client, on)
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_ON
    assert state.attributes["ignition_off_reports"] is False


async def test_window_passes_without_a_push(hass: HomeAssistant, client) -> None:
    """The unit powered down without a word: off after AWAKE_WINDOW; a push brings it back."""
    await _push(client, load_payload("startup"))
    await _push(client, _off_push(2, "ignition_off", awake=True))
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_ON

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=AWAKE_WINDOW - 30))
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_ON

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=AWAKE_WINDOW + 1))
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_OFF
    assert state.attributes["until"] is None

    await _push(client, _off_push(3, awake=True))
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_ON


async def test_bad_awake_value_ignored(hass: HomeAssistant, client) -> None:
    """A non-boolean awake is dropped: the push counts, the event decides."""
    await _push(client, load_payload("startup"))
    body = await _push(client, _off_push(2, "ignition_off", awake="yes"))
    assert body["ok"] is True
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_OFF


async def test_survives_reload(hass: HomeAssistant, client, setup_integration) -> None:
    """The flag is stored: after a reload it is on while the window lasts."""
    await _push(client, load_payload("startup"))
    await _push(client, _off_push(2, "ignition_off", awake=True))
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(AWAKE)
    assert state.state == STATE_ON
    assert state.attributes["ignition_off_reports"] is True
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=AWAKE_WINDOW + 1))
    await hass.async_block_till_done()
    assert hass.states.get(AWAKE).state == STATE_OFF
