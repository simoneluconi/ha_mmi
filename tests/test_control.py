"""The control socket (protocol v1.2): a queued command pokes the car."""

from __future__ import annotations

import asyncio

import aiohttp
from aiohttp import WSMsgType
import pytest

from homeassistant.const import ATTR_ENTITY_ID, EVENT_HOMEASSISTANT_STOP, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.ha_mmi.const import DOMAIN
from custom_components.ha_mmi.diagnostics import async_get_config_entry_diagnostics

from .conftest import PUSH, auth, load_payload

CONTROL = "/api/ha_mmi/control"
LINK = "binary_sensor.audi_a4_control_link"
POKE = '{"t":"poke"}'


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not predicate():
        if loop.time() > end:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.02)


async def _push(client, payload) -> dict:
    resp = await client.post(PUSH, json=payload, headers=auth())
    assert resp.status == 200
    return await resp.json()


async def _connect(hass: HomeAssistant, client) -> aiohttp.ClientWebSocketResponse:
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    before = car.control.connects
    ws = await client.ws_connect(CONTROL, headers=auth())
    await _wait_for(lambda: car.control.connects > before and car.control.is_up)
    await hass.async_block_till_done()
    return ws


async def _next(ws: aiohttp.ClientWebSocketResponse, timeout: float = 2.0):
    return await asyncio.wait_for(ws.receive(), timeout)


async def _no_message(ws: aiohttp.ClientWebSocketResponse, wait: float = 0.3) -> None:
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(ws.receive(), wait)


async def test_auth(hass: HomeAssistant, client) -> None:
    """Wrong or missing token: 401 (a failed login, as on the push)."""
    for headers in ({}, auth("wrong")):
        with pytest.raises(aiohttp.WSServerHandshakeError) as err:
            await client.ws_connect(CONTROL, headers=headers)
        assert err.value.status == 401
    # A plain GET (a proxy without WebSocket upgrades): 400, not 404.
    resp = await client.get(CONTROL, headers=auth())
    assert resp.status == 400
    assert (await resp.json())["error"] == "websocket_required"


async def test_link_sensor_and_pokes(hass: HomeAssistant, client) -> None:
    """Every queued command pokes; the command itself rides on the push."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    state = hass.states.get(LINK)
    assert state.state == "off"
    assert state.attributes["device_class"] == "connectivity"
    assert er.async_get(hass).async_get(LINK).entity_category is EntityCategory.DIAGNOSTIC

    await _push(client, load_payload("startup"))
    ws = await _connect(hass, client)
    assert hass.states.get(LINK).state == "on"
    assert hass.states.get(LINK).attributes["connected_since"]

    # send_message -> poke; the message comes in the next push response
    await hass.services.async_call(DOMAIN, "send_message", {"text": "hello"}, blocking=True)
    msg = await _next(ws)
    assert msg.type is WSMsgType.TEXT and msg.data == POKE
    body = await _push(client, load_payload("update"))
    assert [(c["type"], c["text"]) for c in body["commands"]] == [("message", "hello")]

    # send_command -> poke
    await hass.services.async_call(
        DOMAIN, "send_command", {"type": "noop"}, blocking=True
    )
    assert (await _next(ws)).data == POKE

    # the Reboot MMI button -> poke
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: "button.audi_a4_reboot_mmi"}, blocking=True
    )
    assert (await _next(ws)).data == POKE

    # tunnel switch on (tunnel_open rides on the response) and off (tunnel_close)
    for service in ("turn_on", "turn_off"):
        await hass.services.async_call(
            "switch", service, {ATTR_ENTITY_ID: "switch.audi_a4_ssh_tunnel"}, blocking=True
        )
        assert (await _next(ws)).data == POKE
    await _no_message(ws)

    # pushes and responses never poke (no loop)
    update = load_payload("update")
    update["seq"] = 3
    await _push(client, update)
    await _no_message(ws)
    await hass.async_block_till_done()
    assert hass.states.get(LINK).attributes["pokes_sent"] == 5
    assert car.control.pokes_sent == 5

    await ws.close()
    await _wait_for(lambda: not car.control.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(LINK).state == "off"
    assert car.control.last_close_reason == "car_closed"


async def test_pokes_coalesce(hass: HomeAssistant, client) -> None:
    """Commands queued together: one poke (the push carries all of them)."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    ws = await _connect(hass, client)
    car.enqueue("message", {"text": "a"}, 600)
    car.enqueue("message", {"text": "b"}, 600)
    car.enqueue("noop", None, 600)
    assert (await _next(ws)).data == POKE
    await _no_message(ws)
    body = await _push(client, load_payload("startup"))
    assert [c["type"] for c in body["commands"]] == ["message", "message", "noop"]
    # a later command pokes again
    car.enqueue("noop", None, 600)
    assert (await _next(ws)).data == POKE
    await ws.close()


async def test_no_socket_unchanged(hass: HomeAssistant, client) -> None:
    """An old daemon (no control socket): commands wait for the next push."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    assert car.control.poke("test") is False
    await hass.services.async_call(DOMAIN, "send_message", {"text": "later"}, blocking=True)
    body = await _push(client, load_payload("startup"))
    assert [c["text"] for c in body["commands"]] == ["later"]
    assert car.control.pokes_sent == 0


async def test_new_connection_replaces_old(hass: HomeAssistant, client) -> None:
    """One connection per car: the old one is closed with 'replaced'."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    old = await _connect(hass, client)
    new = await _connect(hass, client)
    msg = await _next(old)
    assert msg.type is WSMsgType.CLOSE and msg.extra == "replaced"
    car.enqueue("noop", None, 600)
    assert (await _next(new)).data == POKE
    assert car.control.is_up and car.control.connects == 2
    await new.close()
    await _wait_for(lambda: not car.control.is_up)


async def test_silent_car_times_out(hass: HomeAssistant, client) -> None:
    """Nothing from the car (no pings) for the receive timeout: closed."""
    car = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    car.control.receive_timeout = 0.4
    # a car that pings keeps the connection
    alive = await client.ws_connect(CONTROL, headers=auth(), heartbeat=0.1)
    await _wait_for(lambda: car.control.is_up)
    await asyncio.sleep(1.0)
    assert car.control.is_up and not alive.closed
    await alive.close()
    await _wait_for(lambda: not car.control.is_up)
    # a silent one is closed with "timeout"
    silent = await _connect(hass, client)
    msg = await _next(silent)
    assert msg.type is WSMsgType.CLOSE and msg.extra == "timeout"
    await _wait_for(lambda: car.control.last_close_reason == "timeout")
    assert not car.control.is_up


async def test_unload_closes(hass: HomeAssistant, client, setup_integration) -> None:
    """Unload: closed with 'unload', the poke path goes quiet."""
    car = setup_integration.runtime_data
    ws = await _connect(hass, client)
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    msg = await _next(ws)
    assert msg.type is WSMsgType.CLOSE and msg.extra == "unload"
    assert not car.control.is_up
    # an unloaded entry no longer accepts the car (503 not_ready)
    with pytest.raises(aiohttp.WSServerHandshakeError) as err:
        await client.ws_connect(CONTROL, headers=auth())
    assert err.value.status == 503


async def test_stop_closes(hass: HomeAssistant, client, setup_integration) -> None:
    """Home Assistant stopping: the car is told why ('stop')."""
    car = setup_integration.runtime_data
    ws = await _connect(hass, client)
    await car.control.async_shutdown("stop")  # what the stop listener runs
    msg = await _next(ws)
    assert msg.type is WSMsgType.CLOSE and msg.extra == "stop"
    # the listener is wired to EVENT_HOMEASSISTANT_STOP
    ws = await _connect(hass, client)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    msg = await _next(ws, 6)
    assert msg.type is WSMsgType.CLOSE
    await _wait_for(lambda: not car.control.is_up)


async def test_diagnostics(hass: HomeAssistant, client, setup_integration) -> None:
    """The control block in the diagnostics (no peer address)."""
    car = setup_integration.runtime_data
    ws = await _connect(hass, client)
    car.enqueue("noop", None, 600)
    assert (await _next(ws)).data == POKE
    await _wait_for(lambda: car.control.pokes_sent == 1)
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    control = diag["car"]["control"]
    assert control["up"] is True
    assert control["connects"] == 1 and control["pokes_sent"] == 1
    assert control["last_poke"] and control["connected_since"]
    assert control["receive_timeout_s"] == 120
    assert "127.0.0.1" not in str(control)
    await ws.close()
