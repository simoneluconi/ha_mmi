"""Loopback tests of the on-demand SSH tunnel (protocol v1.1).

LAN client -> HA listener -> WebSocket -> fake car -> local echo server.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import os
import socket

import aiohttp
from aiohttp import WSMsgType
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.ha_mmi.const import (
    CONF_CAR_ID,
    CONF_CAR_TOKEN,
    CONF_INTERVAL,
    CONF_TUNNEL_BIND,
    CONF_TUNNEL_IDLE,
    CONF_TUNNEL_PORT,
    DOMAIN,
    EVENT_TUNNEL,
)
from custom_components.ha_mmi.protocol import (
    OP_CLOSE,
    OP_DATA,
    OP_OPEN,
    OP_OPEN_FAIL,
    OP_OPEN_OK,
    TUNNEL_MAX_FRAME,
    TUNNEL_MAX_PAYLOAD,
    decode_frame,
    encode_frame,
)

from .conftest import PUSH, TOKEN, auth, load_payload

TUNNEL = "/api/ha_mmi/tunnel"
SWITCH = "switch.audi_a4_ssh_tunnel"
SENSOR = "binary_sensor.audi_a4_tunnel"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not predicate():
        if loop.time() > end:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.02)


class FakeCar:
    """The daemon side: relays channels to a local TCP server."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse, target_port: int) -> None:
        self.ws = ws
        self.target_port = target_port
        self.fail_open = False
        self.conns: dict[int, asyncio.StreamWriter] = {}
        self.tasks: set[asyncio.Task] = set()
        self.opened = 0
        self.max_frame = 0
        self.closed_by_ha: list[int] = []

    async def flood(self, ch: int, total: int) -> int:
        """Send `total` bytes of DATA to channel ch (as the car would)."""
        chunk = os.urandom(TUNNEL_MAX_PAYLOAD)
        sent = 0
        while sent < total and ch in self.conns and not self.ws.closed:
            await self.ws.send_bytes(encode_frame(OP_DATA, ch, chunk))
            sent += len(chunk)
        return sent

    async def run(self) -> None:
        async for msg in self.ws:
            if msg.type is not WSMsgType.BINARY:
                continue
            self.max_frame = max(self.max_frame, len(msg.data))
            op, ch, payload = decode_frame(msg.data)
            if op == OP_OPEN:
                self.opened += 1
                if self.fail_open:
                    await self.ws.send_bytes(encode_frame(OP_OPEN_FAIL, ch, b"refused"))
                    continue
                reader, writer = await asyncio.open_connection(
                    "127.0.0.1", self.target_port
                )
                self.conns[ch] = writer
                await self.ws.send_bytes(encode_frame(OP_OPEN_OK, ch))
                task = asyncio.create_task(self._pump(ch, reader))
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
            elif op == OP_DATA and ch in self.conns:
                self.conns[ch].write(payload)
                await self.conns[ch].drain()
            elif op == OP_CLOSE and (writer := self.conns.pop(ch, None)):
                self.closed_by_ha.append(ch)
                writer.close()
        self.close_all()

    async def _pump(self, ch: int, reader: asyncio.StreamReader) -> None:
        while data := await reader.read(TUNNEL_MAX_PAYLOAD):
            await self.ws.send_bytes(encode_frame(OP_DATA, ch, data))
        if (writer := self.conns.pop(ch, None)) is not None:
            writer.close()
            if not self.ws.closed:
                await self.ws.send_bytes(encode_frame(OP_CLOSE, ch))

    def close_all(self) -> None:
        for writer in self.conns.values():
            writer.close()
        self.conns.clear()
        for task in list(self.tasks):
            task.cancel()


@pytest.fixture
async def echo_port() -> AsyncIterator[int]:
    """A local TCP echo server standing in for the MMI sshd."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()


@pytest.fixture
async def tunnel_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Car entry with the tunnel listener on a free loopback port."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Audi A4",
        unique_id="a4b9",
        data={"name": "Audi A4", CONF_CAR_ID: "a4b9", CONF_CAR_TOKEN: TOKEN},
        options={
            CONF_INTERVAL: 30,
            CONF_TUNNEL_BIND: "127.0.0.1",
            CONF_TUNNEL_PORT: _free_port(),
            CONF_TUNNEL_IDLE: 10,
        },
    )
    entry.add_to_hass(hass)
    assert await async_setup_component(
        hass, "http", {"http": {"ip_ban_enabled": True, "login_attempts_threshold": 5}}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def http(hass: HomeAssistant, hass_client_no_auth, tunnel_entry):
    """HTTP client without a Home Assistant token."""
    return await hass_client_no_auth()


async def _switch(hass: HomeAssistant, on: bool) -> None:
    await hass.services.async_call(
        "switch", "turn_on" if on else "turn_off", {"entity_id": SWITCH}, blocking=True
    )


async def _connect_car(http, echo_port: int) -> tuple[FakeCar, asyncio.Task]:
    ws = await http.ws_connect(TUNNEL, headers=auth())
    car = FakeCar(ws, echo_port)
    return car, asyncio.create_task(car.run())


async def _roundtrip(port: int, payload: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    await writer.drain()
    data = await asyncio.wait_for(reader.readexactly(len(payload)), 10)
    writer.close()
    return data


async def test_tunnel_loopback(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """Full round trip, channel limit, switch-off teardown."""
    events = async_capture_events(hass, EVENT_TUNNEL)
    port = tunnel_entry.options[CONF_TUNNEL_PORT]
    tunnel = tunnel_entry.runtime_data.tunnel

    assert hass.states.get(SWITCH).state == "off"
    assert hass.states.get(SENSOR).state == "off"

    # Not requested: no tunnel_open, WebSocket refused (409, not a failed login).
    resp = await http.post(PUSH, json=load_payload("startup"), headers=auth())
    assert [c["type"] for c in (await resp.json())["commands"]] == []
    with pytest.raises(aiohttp.WSServerHandshakeError) as err:
        await http.ws_connect(TUNNEL, headers=auth())
    assert err.value.status == 409

    await _switch(hass, True)
    assert hass.states.get(SWITCH).state == "on"
    resp = await http.post(PUSH, json=load_payload("update"), headers=auth())
    cmds = (await resp.json())["commands"]
    assert [c["type"] for c in cmds] == ["tunnel_open"]
    assert cmds[0]["ttl_s"] == 120

    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "on"

    # Echo through the tunnel, small and multi-frame payloads.
    assert await _roundtrip(port, b"SSH-2.0-test\r\n") == b"SSH-2.0-test\r\n"
    big = os.urandom(300_000)
    assert await _roundtrip(port, big) == big

    # While up, pushes no longer carry tunnel_open.
    off = load_payload("update")
    off["seq"] = 3
    resp = await http.post(PUSH, json=off, headers=auth())
    assert (await resp.json())["commands"] == []

    # Channel limit: 4 at a time; the 5th client is closed at once.
    clients = []
    for _ in range(4):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"x")
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(1), 5) == b"x"
        clients.append((reader, writer))
    assert tunnel.channel_count == 4
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    assert await asyncio.wait_for(reader.read(1), 5) == b""
    writer.close()
    for _, writer in clients:
        writer.close()
    await _wait_for(lambda: tunnel.channel_count == 0)
    await _wait_for(lambda: not car.conns)

    # Switch off: WebSocket closed by HA, listener gone, tunnel_close queued.
    await _switch(hass, False)
    await asyncio.wait_for(car_task, 10)
    assert car.ws.closed
    await _wait_for(lambda: not tunnel.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "off"
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)
    off["seq"] = 4
    resp = await http.post(PUSH, json=off, headers=auth())
    assert [c["type"] for c in (await resp.json())["commands"]] == ["tunnel_close"]

    actions = [e.data["action"] for e in events]
    assert actions[0] == "requested"
    assert "connected" in actions
    assert actions.count("channel_open") == 6
    assert "channel_refused" in actions
    assert actions.count("channel_close") == 6
    assert "cancelled" in actions
    assert actions[-1] == "disconnected"
    disconnected = [e.data for e in events if e.data["action"] == "disconnected"]
    assert disconnected[-1]["reason"] == "switch"


async def test_open_fail(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """OPEN_FAIL from the car closes the LAN client."""
    port = tunnel_entry.options[CONF_TUNNEL_PORT]
    tunnel = tunnel_entry.runtime_data.tunnel
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    car.fail_open = True
    await _wait_for(lambda: tunnel.is_up)

    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    assert await asyncio.wait_for(reader.read(1), 5) == b""
    writer.close()
    assert car.opened == 1
    await _wait_for(lambda: tunnel.channel_count == 0)

    await car.ws.close()
    await asyncio.wait_for(car_task, 10)
    await _wait_for(lambda: not tunnel.is_up)
    # Car went away but the switch stays on: the next push asks again.
    assert hass.states.get(SWITCH).state == "on"
    resp = await http.post(PUSH, json=load_payload("startup"), headers=auth())
    assert [c["type"] for c in (await resp.json())["commands"]] == ["tunnel_open"]
    await _switch(hass, False)


async def test_idle_teardown(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """No channel traffic for the idle time: tunnel closed, switch off."""
    events = async_capture_events(hass, EVENT_TUNNEL)
    tunnel = tunnel_entry.runtime_data.tunnel
    tunnel.idle_seconds = 0.3
    tunnel.watchdog_interval = 0.05
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)

    await asyncio.wait_for(car_task, 10)
    await _wait_for(lambda: not tunnel.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"
    reasons = [e.data.get("reason") for e in events if e.data["action"] == "disconnected"]
    assert reasons == ["idle"]


async def test_ignition_off_and_unload(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """ignition_off ends the request; unload stops a running tunnel."""
    tunnel = tunnel_entry.runtime_data.tunnel
    port = tunnel_entry.options[CONF_TUNNEL_PORT]

    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)
    resp = await http.post(PUSH, json=load_payload("ignition_off"), headers=auth())
    assert resp.status == 200
    await asyncio.wait_for(car_task, 10)
    await _wait_for(lambda: not tunnel.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"

    # Unload with the tunnel up and a channel open.
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"ping")
    assert await asyncio.wait_for(reader.readexactly(4), 5) == b"ping"

    assert await hass.config_entries.async_unload(tunnel_entry.entry_id)
    await hass.async_block_till_done()
    assert await asyncio.wait_for(reader.read(1), 5) == b""
    writer.close()
    await asyncio.wait_for(car_task, 10)
    assert not tunnel.is_up
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


async def test_tunnel_auth(hass: HomeAssistant, http, tunnel_entry) -> None:
    """Wrong or missing token on the tunnel endpoint: 401."""
    await _switch(hass, True)
    for headers in ({}, auth("wrong")):
        with pytest.raises(aiohttp.WSServerHandshakeError) as err:
            await http.ws_connect(TUNNEL, headers=headers)
        assert err.value.status == 401
    await _switch(hass, False)


def test_frame_codec() -> None:
    """Frame layout: op, channel (big endian), payload."""
    frame = encode_frame(OP_DATA, 0x0102, b"abc")
    assert frame == b"\x02\x01\x02abc"
    assert decode_frame(frame) == (OP_DATA, 0x0102, b"abc")
    with pytest.raises(ValueError):
        decode_frame(b"\x02\x00")
    with pytest.raises(ValueError):
        decode_frame(b"\x09\x00\x01")
    with pytest.raises(ValueError):
        encode_frame(OP_DATA, 1, b"x" * (TUNNEL_MAX_PAYLOAD + 1))
    # The 16 KB limit is the data per frame: a full frame is 3 + 16384 bytes
    # (the daemon accepts exactly that much, see daemon/src/tunnel.h).
    full = encode_frame(OP_DATA, 1, b"x" * TUNNEL_MAX_PAYLOAD)
    assert len(full) == TUNNEL_MAX_FRAME == 16387
    assert decode_frame(full)[2] == b"x" * TUNNEL_MAX_PAYLOAD
    with pytest.raises(ValueError):
        decode_frame(full + b"x")


async def test_full_size_frames_burst(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """A >1 MB upload in one burst uses full 3+16384-byte frames both ways."""
    port = tunnel_entry.options[CONF_TUNNEL_PORT]
    tunnel = tunnel_entry.runtime_data.tunnel
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)

    big = os.urandom(1_500_000)
    assert await _roundtrip(port, big) == big
    assert car.max_frame == TUNNEL_MAX_FRAME  # HA -> car frames at the limit
    assert tunnel.is_up and not car.ws.closed
    await _switch(hass, False)
    await asyncio.wait_for(car_task, 10)


@pytest.mark.parametrize("reason", ["idle", "ignition_off"])
async def test_car_closes_on_purpose(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int, reason: str
) -> None:
    """The car's close reason idle/ignition_off turns the switch off.

    Before: HA kept the request on and re-offered tunnel_open in the next
    push response, so the daemon's idle timeout reopened it every ~10 min.
    """
    events = async_capture_events(hass, EVENT_TUNNEL)
    tunnel = tunnel_entry.runtime_data.tunnel
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)

    await car.ws.close(code=1000, message=reason.encode())
    await asyncio.wait_for(car_task, 10)
    await _wait_for(lambda: not tunnel.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"
    assert not tunnel.requested
    resp = await http.post(PUSH, json=load_payload("update"), headers=auth())
    assert [c["type"] for c in (await resp.json())["commands"]] == []
    disconnected = [e.data for e in events if e.data["action"] == "disconnected"]
    assert disconnected[-1]["reason"] == reason
    cancelled = [e.data for e in events if e.data["action"] == "cancelled"]
    assert cancelled and cancelled[-1]["reason"] == reason


async def test_car_drop_without_reason_keeps_switch(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """An unexplained drop (or an unknown reason) keeps the request on."""
    tunnel = tunnel_entry.runtime_data.tunnel
    await _switch(hass, True)
    for message in (b"", b"websocket_closed"):
        car, car_task = await _connect_car(http, echo_port)
        await _wait_for(lambda: tunnel.is_up)
        await car.ws.close(code=1000, message=message)
        await asyncio.wait_for(car_task, 10)
        await _wait_for(lambda: not tunnel.is_up)
        await hass.async_block_till_done()
        assert hass.states.get(SWITCH).state == "on"
    resp = await http.post(PUSH, json=load_payload("update"), headers=auth())
    assert [c["type"] for c in (await resp.json())["commands"]] == ["tunnel_open"]
    await _switch(hass, False)


async def test_stalled_client_does_not_block_others(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """A LAN client that stops reading loses its channel, nothing else.

    Before: HA awaited that client's drain() in the WebSocket receive loop
    for up to 20 s, stalling every channel (and the WebSocket heartbeat).
    """
    events = async_capture_events(hass, EVENT_TUNNEL)
    port = tunnel_entry.options[CONF_TUNNEL_PORT]
    tunnel = tunnel_entry.runtime_data.tunnel
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)

    # Client A: tiny receive buffer, never reads.
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.setblocking(False)
    await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", port))
    _reader_a, writer_a = await asyncio.open_connection(sock=sock)
    await _wait_for(lambda: len(car.conns) == 1)
    (ch_a,) = car.conns

    # Client B works normally.
    reader_b, writer_b = await asyncio.open_connection("127.0.0.1", port)
    writer_b.write(b"hello")
    assert await asyncio.wait_for(reader_b.readexactly(5), 5) == b"hello"

    flood = asyncio.create_task(car.flood(ch_a, 32 * 1024 * 1024))
    try:
        # B keeps working while the car floods A.
        for i in range(20):
            msg = f"ping-{i}".encode()
            writer_b.write(msg)
            assert await asyncio.wait_for(reader_b.readexactly(len(msg)), 3) == msg
            if ch_a in car.closed_by_ha:
                break
        await _wait_for(lambda: ch_a in car.closed_by_ha, 20)
    finally:
        await asyncio.wait_for(flood, 20)
    assert flood.result() < 32 * 1024 * 1024  # stopped by the channel close
    closes = [e.data for e in events if e.data["action"] == "channel_close"]
    assert [c["reason"] for c in closes] == ["client_stalled"]

    # The WebSocket and channel B are still fine.
    assert tunnel.is_up and not car.ws.closed
    assert tunnel.channel_count == 1
    writer_b.write(b"after")
    assert await asyncio.wait_for(reader_b.readexactly(5), 5) == b"after"
    writer_a.close()
    writer_b.close()
    await _switch(hass, False)
    await asyncio.wait_for(car_task, 10)


async def test_options_move_listener(
    hass: HomeAssistant, http, tunnel_entry, echo_port: int
) -> None:
    """New bind/port in the options apply to a running tunnel; the sensor
    shows the address actually bound."""
    old_port = tunnel_entry.options[CONF_TUNNEL_PORT]
    tunnel = tunnel_entry.runtime_data.tunnel
    await _switch(hass, True)
    car, car_task = await _connect_car(http, echo_port)
    await _wait_for(lambda: tunnel.is_up)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).attributes["listen"] == f"127.0.0.1:{old_port}"

    # An open session survives the move.
    reader, writer = await asyncio.open_connection("127.0.0.1", old_port)
    writer.write(b"one")
    assert await asyncio.wait_for(reader.readexactly(3), 5) == b"one"

    new_port = _free_port()
    hass.config_entries.async_update_entry(
        tunnel_entry, options={**tunnel_entry.options, CONF_TUNNEL_PORT: new_port}
    )
    await hass.async_block_till_done()
    assert tunnel.listening_on == f"127.0.0.1:{new_port}"
    assert hass.states.get(SENSOR).attributes["listen"] == f"127.0.0.1:{new_port}"
    assert await _roundtrip(new_port, b"moved") == b"moved"
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", old_port)
    writer.write(b"two")
    assert await asyncio.wait_for(reader.readexactly(3), 5) == b"two"
    assert tunnel.is_up and not car.ws.closed
    writer.close()

    # A port that cannot be bound: the old listener stays, and is reported.
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy = blocker.getsockname()[1]
    try:
        hass.config_entries.async_update_entry(
            tunnel_entry, options={**tunnel_entry.options, CONF_TUNNEL_PORT: busy}
        )
        await hass.async_block_till_done()
        assert tunnel.listening_on == f"127.0.0.1:{new_port}"
        assert hass.states.get(SENSOR).attributes["listen"] == f"127.0.0.1:{new_port}"
        assert await _roundtrip(new_port, b"still") == b"still"
    finally:
        blocker.close()

    await _switch(hass, False)
    await asyncio.wait_for(car_task, 10)
    # Down: the configured address is shown.
    await _wait_for(
        lambda: hass.states.get(SENSOR).attributes["listen"] == f"127.0.0.1:{busy}"
    )
    assert tunnel.listening_on is None
