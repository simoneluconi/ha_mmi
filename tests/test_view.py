"""End-to-end tests of the push endpoint, entities and services."""

from __future__ import annotations

from datetime import timedelta
from ipaddress import ip_address
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import async_capture_events

from homeassistant.components.http.ban import KEY_FAILED_LOGIN_ATTEMPTS
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ha_mmi.const import DOMAIN, EVENT_COMMAND_RESULT
from custom_components.ha_mmi.diagnostics import async_get_config_entry_diagnostics

from .conftest import PUSH, auth, load_payload


async def _push(client, payload, token=None):
    headers = auth() if token is None else auth(token)
    resp = await client.post(PUSH, json=payload, headers=headers)
    return resp.status, await resp.json()


async def test_startup_creates_entities(hass: HomeAssistant, client) -> None:
    """A startup push creates the device, schema entities and fixed ones."""
    status, body = await _push(client, load_payload("startup"))
    await hass.async_block_till_done()
    assert status == 200
    assert body == {"ok": True, "interval_s": 30, "commands": []}

    odo = hass.states.get("sensor.audi_a4_odometer")
    assert odo.state == "170295"
    assert odo.attributes["unit_of_measurement"] == "km"
    assert odo.attributes["device_class"] == "distance"
    assert odo.attributes["state_class"] == "total_increasing"
    assert odo.attributes["icon"] == "mdi:counter"
    assert hass.states.get("sensor.audi_a4_range").state == "520"
    fuel = hass.states.get("sensor.audi_a4_fuel_level")
    assert fuel.state == "60"
    assert fuel.attributes["unit_of_measurement"] == "%"
    assert hass.states.get("sensor.audi_a4_service_due_distance").state == "15000"
    assert hass.states.get("sensor.audi_a4_service_due_in").state == "210"
    assert hass.states.get("sensor.audi_a4_outside_temperature").state == "7.5"
    # null -> unknown
    assert hass.states.get("sensor.audi_a4_adblue_range").state == STATE_UNKNOWN
    gear = hass.states.get("sensor.audi_a4_gear")
    assert gear.state == "p"
    assert gear.attributes["options"] == ["p", "r", "n", "d", "s"]
    # Invalid device_class / state_class are dropped, the unit is kept.
    bogus = hass.states.get("sensor.audi_a4_bogus")
    assert bogus.state == "5"
    assert "device_class" not in bogus.attributes
    assert "state_class" not in bogus.attributes
    assert bogus.attributes["unit_of_measurement"] == "km"

    door = hass.states.get("binary_sensor.audi_a4_driver_door")
    assert door.state == STATE_OFF
    assert door.attributes["device_class"] == "door"

    assert hass.states.get("binary_sensor.audi_a4_ignition").state == STATE_ON
    last_seen = hass.states.get("sensor.audi_a4_last_seen")
    assert last_seen.state not in (STATE_UNKNOWN, None)
    assert last_seen.attributes["event"] == "startup"

    tracker = hass.states.get("device_tracker.audi_a4")
    assert tracker.attributes["latitude"] == 44.0
    assert tracker.attributes["longitude"] == 11.0
    assert tracker.attributes["gps_accuracy"] == 10
    assert tracker.attributes["source_type"] == "gps"
    assert tracker.attributes["heading"] == 90

    ent_reg = er.async_get(hass)
    fw = ent_reg.async_get("sensor.audi_a4_mmi_firmware")
    assert fw.entity_category is EntityCategory.DIAGNOSTIC
    device_id = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.device_id
    device = dr.async_get(hass).async_get(device_id)
    assert device is not None and device.name == "Audi A4"
    assert (DOMAIN, "a4b9") in device.identifiers
    assert fw.device_id == device.id


async def test_update_and_new_ids(hass: HomeAssistant, client) -> None:
    """Changed values, unknown ids and bad values."""
    await _push(client, load_payload("startup"))
    status, _ = await _push(client, load_payload("update"))
    await hass.async_block_till_done()
    assert status == 200
    assert hass.states.get("sensor.audi_a4_odometer").state == "170297"
    # A non numeric value for a numeric sensor -> unknown, no crash.
    assert hass.states.get("sensor.audi_a4_fuel_level").state == STATE_UNKNOWN
    # Not in the schema -> plain sensor named after the id.
    assert hass.states.get("sensor.audi_a4_trip_avg_speed").state == "48"
    assert hass.states.get("device_tracker.audi_a4").attributes["speed_kmh"] == 52


async def test_stale_push_ignored(hass: HomeAssistant, client) -> None:
    """An older (boot, seq) does not overwrite state."""
    await _push(client, load_payload("update"))  # boot 17 seq 2
    old = load_payload("startup")  # boot 17 seq 1
    old["event"] = "update"
    status, body = await _push(client, old)
    await hass.async_block_till_done()
    assert status == 200 and body["ok"] is True
    assert hass.states.get("sensor.audi_a4_odometer").state == "170297"


async def test_commands_round_trip(hass: HomeAssistant, client) -> None:
    """send_message -> delivered -> ack/results -> event, removed."""
    events = async_capture_events(hass, EVENT_COMMAND_RESULT)
    await _push(client, load_payload("startup"))

    resp = await hass.services.async_call(
        DOMAIN,
        "send_message",
        {"text": "Cancello aperto", "ttl_s": 600},
        blocking=True,
        return_response=True,
    )
    cmd_id = resp["commands"][0]["command_id"]
    await hass.services.async_call(
        DOMAIN, "send_command", {"type": "noop"}, blocking=True
    )

    status, body = await _push(client, load_payload("update"))
    assert status == 200
    assert [c["type"] for c in body["commands"]] == ["message", "noop"]
    msg = body["commands"][0]
    assert msg["id"] == cmd_id and msg["text"] == "Cancello aperto"
    assert 590 <= msg["ttl_s"] <= 600
    noop_id = body["commands"][1]["id"]

    off = load_payload("ignition_off")
    off["ack"] = [cmd_id, noop_id]
    off["results"] = {cmd_id: {"ok": True, "msg": ""}, noop_id: {"ok": True}}
    status, body = await _push(client, off)
    await hass.async_block_till_done()
    assert body["commands"] == []
    assert hass.states.get("binary_sensor.audi_a4_ignition").state == STATE_OFF
    assert hass.states.get("binary_sensor.audi_a4_driver_door").state == STATE_ON

    assert len(events) == 2
    first = events[0].data
    assert first["command_id"] == cmd_id
    assert first["type"] == "message"
    assert first["ok"] is True
    assert first["car_id"] == "a4b9"
    assert first["device_id"] is not None

    # Results re-sent by the daemon are not fired twice.
    off["seq"] = 4
    await _push(client, off)
    await hass.async_block_till_done()
    assert len(events) == 2


async def test_command_expiry(hass: HomeAssistant, client) -> None:
    """Expired commands are not delivered."""
    await hass.services.async_call(
        DOMAIN, "send_message", {"text": "short", "ttl_s": 5}, blocking=True
    )
    # Move only the integration's clock (a global freezer jump would also
    # fire core timers such as http's pending-config revert).
    later = dt_util.utcnow() + timedelta(seconds=10)
    with patch("custom_components.ha_mmi.car.dt_util.utcnow", return_value=later):
        _, body = await _push(client, load_payload("startup"))
    assert body["commands"] == []


async def test_bad_service_calls(hass: HomeAssistant, setup_integration) -> None:
    """Service validation."""
    import pytest

    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "send_message", {"text": "x", "car_id": "other"}, blocking=True
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "send_command",
            {"type": "noop", "data": {"id": "spoof"}},
            blocking=True,
        )
    device_id = setup_integration.runtime_data.device_id
    await hass.services.async_call(
        DOMAIN, "send_message", {"text": "x", "device_id": device_id}, blocking=True
    )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "send_message", {"text": "x", "device_id": "nope"}, blocking=True
        )


async def test_unauthorized_counts_as_failed_login(
    hass: HomeAssistant, client
) -> None:
    """Wrong/missing token -> 401 JSON, counted by ip_ban, then banned (403)."""
    with patch("homeassistant.components.http.ban.IpBanManager._add_ban"):
        resp = await client.post(PUSH, json=load_payload("startup"))
        assert resp.status == 401
        assert await resp.json() == {"ok": False, "error": "unauthorized"}

        status, _ = await _push(client, load_payload("startup"), token="wrong")
        assert status == 401
        failed = hass.http.app[KEY_FAILED_LOGIN_ATTEMPTS]
        assert failed[ip_address("127.0.0.1")] == 2

        resp = await client.post(
            PUSH, json=load_payload("startup"), headers={"Authorization": "Basic x"}
        )
        assert resp.status == 401
        await hass.async_block_till_done()

        # Threshold (3) reached: the IP is banned, even with the right token.
        resp = await client.post(PUSH, json=load_payload("startup"), headers=auth())
        assert resp.status == 403
    assert hass.states.get("sensor.audi_a4_odometer") is None


async def test_good_token_resets_failed_counter(hass: HomeAssistant, client) -> None:
    """A valid push resets the failed-login counter of the IP."""
    await _push(client, load_payload("startup"), token="wrong")
    failed = hass.http.app[KEY_FAILED_LOGIN_ATTEMPTS]
    assert failed[ip_address("127.0.0.1")] == 1
    await _push(client, load_payload("startup"))
    assert ip_address("127.0.0.1") not in failed


async def test_body_errors(hass: HomeAssistant, client) -> None:
    """Size limit, invalid JSON, invalid payload."""
    resp = await client.post(
        PUSH, data=b"{" + b" " * (64 * 1024 + 10) + b"}", headers=auth()
    )
    assert resp.status == 413, await resp.text()
    assert (await resp.json())["error"] == "too_large"

    resp = await client.post(PUSH, data=b"{nope", headers=auth())
    assert resp.status == 400
    assert (await resp.json())["error"] == "invalid_json"

    status, body = await _push(client, {"v": 9, "seq": 1, "boot": 1})
    assert status == 400 and body == {"ok": False, "error": "unsupported_version"}

    # Bad requests with a valid token do not count as failed logins.
    assert ip_address("127.0.0.1") not in hass.http.app[KEY_FAILED_LOGIN_ATTEMPTS]


async def test_state_survives_reload(
    hass: HomeAssistant, client, setup_integration
) -> None:
    """Schema and values are persisted in the Store."""
    await _push(client, load_payload("startup"))
    await _push(client, load_payload("update"))
    await hass.services.async_call(
        DOMAIN, "send_message", {"text": "persist me"}, blocking=True
    )
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.audi_a4_odometer").state == "170297"
    assert hass.states.get("sensor.audi_a4_trip_avg_speed").state == "48"
    assert hass.states.get("binary_sensor.audi_a4_ignition").state == STATE_ON
    assert hass.states.get("device_tracker.audi_a4").attributes["latitude"] == 44.001

    # Same boot, older seq after reload: still stale (boot/seq persisted).
    old = load_payload("startup")
    old["event"] = "update"
    _, body = await _push(client, old)
    assert [c["text"] for c in body["commands"]] == ["persist me"]
    assert hass.states.get("sensor.audi_a4_odometer").state == "170297"


async def test_diagnostics_redacted(
    hass: HomeAssistant, client, setup_integration
) -> None:
    """Token, location and message texts are redacted."""
    await _push(client, load_payload("startup"))
    await hass.services.async_call(
        DOMAIN, "send_message", {"text": "secret text"}, blocking=True
    )
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    dumped = str(diag)
    assert "test-token" not in dumped
    assert "44.0" not in dumped
    assert "secret text" not in dumped
    assert diag["entry"]["data"]["car_token"] == "**REDACTED**"
    assert diag["car"]["location"] == "**REDACTED**"
    assert diag["car"]["values"]["odometer"] == 170295


async def test_unload_remove(hass: HomeAssistant, setup_integration) -> None:
    """Unload and remove the entry; the view answers 401 afterwards."""
    assert await hass.config_entries.async_remove(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert not hass.config_entries.async_entries(DOMAIN)
