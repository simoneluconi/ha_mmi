"""On-demand SSH tunnel to the head unit (protocol v1.1).

switch on  -> every push response carries a tunnel_open command
car        -> opens a WebSocket to /api/ha_mmi/tunnel (Bearer car_token)
HA         -> while the WebSocket is up, listens on <tunnel_bind>:<tunnel_port>;
              every accepted TCP client becomes a channel (OPEN -> OPEN_OK ->
              DATA both ways -> CLOSE). The car connects the channel to its
              local sshd (127.0.0.1:22).

Teardown: switch off, ignition off, idle timeout, WebSocket error/close,
config entry unload. The listener only exists while the car is connected.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
import logging
import time
from typing import TYPE_CHECKING, Any

from aiohttp import WSMsgType, web

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import (
    CONF_TUNNEL_BIND,
    CONF_TUNNEL_IDLE,
    CONF_TUNNEL_PORT,
    DEFAULT_TUNNEL_BIND,
    DEFAULT_TUNNEL_IDLE,
    DEFAULT_TUNNEL_PORT,
    EVENT_TUNNEL,
    SIGNAL_UPDATE,
    TUNNEL_DRAIN_TIMEOUT,
    TUNNEL_OPEN_TIMEOUT,
)
from .protocol import (
    OP_CLOSE,
    OP_DATA,
    OP_OPEN,
    OP_OPEN_FAIL,
    OP_OPEN_OK,
    TUNNEL_MAX_CHANNELS,
    TUNNEL_MAX_PAYLOAD,
    TUNNEL_OPEN_TTL,
    decode_frame,
    encode_frame,
    new_command_id,
)

if TYPE_CHECKING:
    from .car import AudiCar

_LOGGER = logging.getLogger(__name__)

KEY_TUNNEL = "__tunnel__"

# After the car refuses tunnel_open, wait this long before offering it again.
TUNNEL_REFUSED_BACKOFF_S = 60


@dataclass(slots=True)
class _Channel:
    """One TCP client relayed over the WebSocket."""

    id: int
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    peer: str
    ready: asyncio.Future[bool]
    task: asyncio.Task[Any] | None = None
    bytes_to_car: int = 0
    bytes_from_car: int = 0
    opened_at: float = field(default_factory=time.monotonic)


class CarTunnel:
    """Tunnel state of one car."""

    def __init__(self, hass: HomeAssistant, car: AudiCar) -> None:
        """Initialise (switch off, nothing connected)."""
        self.hass = hass
        self.car = car
        # Not persisted: the switch is always off after a restart.
        self.requested = False
        self._refused_until = 0.0
        self._ws: web.WebSocketResponse | None = None
        self._server: asyncio.Server | None = None
        self._channels: dict[int, _Channel] = {}
        self._next_channel = 1
        self._last_activity = time.monotonic()
        self._watchdog: asyncio.Task[None] | None = None
        self._close_reason: str | None = None
        self.connected_since: str | None = None
        self.peer: str | None = None
        # Overridable in tests.
        self.idle_seconds: float | None = None
        self.watchdog_interval: float | None = None

    # ----------------------------------------------------------- properties

    @property
    def bind(self) -> str:
        """Listener address."""
        return str(
            self.car.entry.options.get(CONF_TUNNEL_BIND, DEFAULT_TUNNEL_BIND)
        ).strip() or DEFAULT_TUNNEL_BIND

    @property
    def port(self) -> int:
        """Listener port."""
        try:
            return int(self.car.entry.options.get(CONF_TUNNEL_PORT, DEFAULT_TUNNEL_PORT))
        except (TypeError, ValueError):
            return DEFAULT_TUNNEL_PORT

    @property
    def idle_timeout(self) -> float:
        """Seconds without channel traffic before teardown."""
        if self.idle_seconds is not None:
            return self.idle_seconds
        try:
            minutes = float(
                self.car.entry.options.get(CONF_TUNNEL_IDLE, DEFAULT_TUNNEL_IDLE)
            )
        except (TypeError, ValueError):
            minutes = DEFAULT_TUNNEL_IDLE
        return max(1.0, minutes) * 60

    @property
    def is_up(self) -> bool:
        """True while the car is connected and the LAN listener runs."""
        return self._ws is not None and self._server is not None

    @property
    def channel_count(self) -> int:
        """Open channels."""
        return len(self._channels)

    # --------------------------------------------------------------- helpers

    def _fire(self, action: str, **data: Any) -> None:
        self.hass.bus.async_fire(
            EVENT_TUNNEL,
            {
                "car_id": self.car.car_id,
                "config_entry_id": self.car.entry.entry_id,
                "action": action,
                **data,
            },
        )

    def _notify(self) -> None:
        async_dispatcher_send(
            self.hass,
            SIGNAL_UPDATE.format(self.car.entry.entry_id),
            frozenset({KEY_TUNNEL}),
        )

    def _touch(self) -> None:
        self._last_activity = time.monotonic()

    # ------------------------------------------------------------- requests

    @callback
    def pending_commands(self) -> list[dict[str, Any]]:
        """tunnel_open for the push response while requested and not up.

        A fresh id each time: a daemon that de-duplicates command ids still
        retries after a failed attempt.
        """
        if not self.requested or self._ws is not None:
            return []
        if time.monotonic() < self._refused_until:
            return []
        cmd_id = new_command_id()
        self.car.remember_command(cmd_id, "tunnel_open")
        return [{"id": cmd_id, "type": "tunnel_open", "ttl_s": TUNNEL_OPEN_TTL}]

    @callback
    def note_refused(self, msg: str) -> None:
        """The car refused tunnel_open: wait before offering it again."""
        self._refused_until = time.monotonic() + TUNNEL_REFUSED_BACKOFF_S
        _LOGGER.info(
            "%s: car refused the SSH tunnel (%s); retrying in %d s",
            self.car.name,
            msg or "no reason",
            TUNNEL_REFUSED_BACKOFF_S,
        )

    @callback
    def async_set_requested(self, on: bool, reason: str) -> None:
        """Switch the tunnel request on or off."""
        if on == self.requested:
            return
        self.requested = on
        self._refused_until = 0.0
        if on:
            _LOGGER.info("%s: SSH tunnel requested (%s)", self.car.name, reason)
            self._fire("requested", reason=reason)
        else:
            _LOGGER.info("%s: SSH tunnel cancelled (%s)", self.car.name, reason)
            self._fire("cancelled", reason=reason)
            if reason == "switch":
                # Tell the daemon explicitly (it may be about to connect).
                self.car.enqueue("tunnel_close", None, TUNNEL_OPEN_TTL)
            if self._ws is not None:
                self.car.entry.async_create_background_task(
                    self.hass, self.async_close(reason), "ha_mmi tunnel close"
                )
        self._notify()

    async def async_close(self, reason: str) -> None:
        """Close the car WebSocket; the session teardown does the rest."""
        ws = self._ws
        if ws is None:
            return
        self._close_reason = self._close_reason or reason
        with suppress(Exception):
            await ws.close(code=1000, message=reason.encode()[:120])

    async def async_shutdown(self) -> None:
        """Stop everything (config entry unload)."""
        self.requested = False
        await self.async_close("unload")
        await self._teardown()

    # --------------------------------------------------------------- session

    async def async_run(self, ws: web.WebSocketResponse, peer: str | None) -> None:
        """Serve one car WebSocket until it closes."""
        if self._ws is not None:
            _LOGGER.info("%s: new tunnel connection replaces the old one", self.car.name)
            await self.async_close("replaced")
            await self._teardown()

        self._ws = ws
        self._close_reason = None
        self.peer = peer
        try:
            self._server = await asyncio.start_server(
                self._on_client, self.bind, self.port, reuse_address=True
            )
        except OSError as err:
            _LOGGER.error(
                "%s: cannot listen on %s:%s for the SSH tunnel: %s",
                self.car.name,
                self.bind,
                self.port,
                err,
            )
            self._fire("error", reason=f"listen failed: {err}")
            self._ws = None
            with suppress(Exception):
                await ws.close(code=1011, message=b"listener failed")
            self._notify()
            return

        self.connected_since = dt_util.utcnow().isoformat()
        self._touch()
        _LOGGER.info(
            "%s: SSH tunnel up (car %s), listening on %s:%s",
            self.car.name,
            peer,
            self.bind,
            self.port,
        )
        self._fire("connected", bind=self.bind, port=self.port)
        self._notify()
        self._watchdog = self.car.entry.async_create_background_task(
            self.hass, self._idle_watchdog(ws), "ha_mmi tunnel idle watchdog"
        )

        try:
            async for msg in ws:
                if msg.type is WSMsgType.BINARY:
                    await self._on_frame(msg.data)
                elif msg.type is WSMsgType.TEXT:
                    _LOGGER.debug("%s: ignoring text frame on tunnel", self.car.name)
                elif msg.type is WSMsgType.ERROR:
                    _LOGGER.warning(
                        "%s: tunnel WebSocket error: %s", self.car.name, ws.exception()
                    )
                    self._close_reason = self._close_reason or "websocket_error"
                    break
        finally:
            if self._ws is ws:
                await self._teardown()

    async def _teardown(self) -> None:
        """Stop the listener and drop all channels (idempotent)."""
        ws, server = self._ws, self._server
        if ws is None and server is None:
            # Already torn down (or another call is doing it right now).
            return
        reason = self._close_reason or "car_disconnected"
        self._ws = None
        self._server = None
        if self._watchdog is not None and self._watchdog is not asyncio.current_task():
            self._watchdog.cancel()
        self._watchdog = None
        if server is not None:
            server.close()
        for ch_id in list(self._channels):
            await self._close_channel(ch_id, notify_car=False, reason=reason)
        if server is not None:
            with suppress(TimeoutError):
                await asyncio.wait_for(server.wait_closed(), 5)
        if ws is not None and not ws.closed:
            with suppress(Exception):
                await ws.close(code=1000, message=reason.encode()[:120])
        self.connected_since = None
        self._close_reason = None
        _LOGGER.info("%s: SSH tunnel down (%s)", self.car.name, reason)
        self._fire("disconnected", reason=reason)
        self._notify()

    async def _idle_watchdog(self, ws: web.WebSocketResponse) -> None:
        interval = self.watchdog_interval or min(30.0, self.idle_timeout / 2)
        while self._ws is ws:
            await asyncio.sleep(interval)
            if self._ws is not ws:
                return
            if time.monotonic() - self._last_activity >= self.idle_timeout:
                _LOGGER.info("%s: SSH tunnel idle, closing", self.car.name)
                self._close_reason = "idle"
                # A new session needs the switch again.
                self.async_set_requested(False, "idle")
                await self.async_close("idle")
                return

    async def _send(self, op: int, channel: int, payload: bytes = b"") -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise ConnectionError("tunnel not connected")
        # send_bytes waits for the transport to drain once aiohttp's writer
        # buffer passes its 64 KB limit: that is the TCP -> WebSocket
        # backpressure (the channel does not read its socket meanwhile).
        await ws.send_bytes(encode_frame(op, channel, payload))

    # -------------------------------------------------------------- channels

    def _alloc_channel(self) -> int:
        for _ in range(0xFFFF):
            ch_id = self._next_channel
            self._next_channel = ch_id % 0xFFFF + 1
            if ch_id not in self._channels:
                return ch_id
        raise RuntimeError("no free channel id")  # pragma: no cover

    async def _on_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peername = writer.get_extra_info("peername")
        peer = f"{peername[0]}:{peername[1]}" if peername else "?"
        if self._ws is None or len(self._channels) >= TUNNEL_MAX_CHANNELS:
            _LOGGER.warning(
                "%s: tunnel client %s refused (%s)",
                self.car.name,
                peer,
                "not connected" if self._ws is None else "too many channels",
            )
            self._fire("channel_refused", peer=peer)
            writer.close()
            return

        ch = _Channel(
            id=self._alloc_channel(),
            reader=reader,
            writer=writer,
            peer=peer,
            ready=asyncio.get_running_loop().create_future(),
            task=asyncio.current_task(),
        )
        self._channels[ch.id] = ch
        self._touch()
        _LOGGER.info("%s: tunnel channel %s opening for %s", self.car.name, ch.id, peer)
        self._fire("channel_open", channel=ch.id, peer=peer)

        reason = "client_closed"
        notify_car = True
        try:
            await self._send(OP_OPEN, ch.id)
            try:
                ok = await asyncio.wait_for(ch.ready, TUNNEL_OPEN_TIMEOUT)
            except TimeoutError:
                ok = False
                reason = "open_timeout"
            if not ok:
                if reason != "open_timeout":
                    reason, notify_car = "open_failed", False
                return
            while True:
                data = await reader.read(TUNNEL_MAX_PAYLOAD)
                if not data:
                    break
                ch.bytes_to_car += len(data)
                self._touch()
                await self._send(OP_DATA, ch.id, data)
        except (ConnectionError, OSError) as err:
            reason = f"error: {err}"
        except asyncio.CancelledError:
            reason, notify_car = "cancelled", False
            raise
        finally:
            await self._close_channel(ch.id, notify_car=notify_car, reason=reason)

    async def _close_channel(self, ch_id: int, *, notify_car: bool, reason: str) -> None:
        ch = self._channels.pop(ch_id, None)
        if ch is None:
            return
        if not ch.ready.done():
            ch.ready.set_result(False)
        ch.writer.close()
        if notify_car:
            with suppress(Exception):
                await self._send(OP_CLOSE, ch_id)
        if ch.task is not None and ch.task is not asyncio.current_task():
            ch.task.cancel()
        _LOGGER.info(
            "%s: tunnel channel %s closed (%s; %s B to car, %s B from car, %.0f s)",
            self.car.name,
            ch_id,
            reason,
            ch.bytes_to_car,
            ch.bytes_from_car,
            time.monotonic() - ch.opened_at,
        )
        self._fire(
            "channel_close",
            channel=ch_id,
            peer=ch.peer,
            reason=reason,
            bytes_to_car=ch.bytes_to_car,
            bytes_from_car=ch.bytes_from_car,
        )

    async def _on_frame(self, frame: bytes) -> None:
        try:
            op, ch_id, payload = decode_frame(frame)
        except ValueError as err:
            _LOGGER.warning("%s: bad tunnel frame: %s", self.car.name, err)
            return
        ch = self._channels.get(ch_id)

        if op == OP_OPEN_OK:
            if ch is not None and not ch.ready.done():
                ch.ready.set_result(True)
                _LOGGER.info("%s: tunnel channel %s open", self.car.name, ch_id)
        elif op == OP_OPEN_FAIL:
            if ch is not None and not ch.ready.done():
                _LOGGER.warning(
                    "%s: car could not open tunnel channel %s: %s",
                    self.car.name,
                    ch_id,
                    payload.decode(errors="replace")[:200],
                )
                ch.ready.set_result(False)
        elif op == OP_DATA:
            if ch is None or not ch.ready.done() or not ch.ready.result():
                # Unknown/closed channel: tell the car to drop it.
                with suppress(Exception):
                    await self._send(OP_CLOSE, ch_id)
                return
            ch.bytes_from_car += len(payload)
            self._touch()
            ch.writer.write(payload)
            try:
                # WebSocket -> TCP backpressure: stop reading the WebSocket
                # while this client's buffer is above the asyncio high-water
                # mark (64 KB); a client stuck for too long loses its channel.
                await asyncio.wait_for(ch.writer.drain(), TUNNEL_DRAIN_TIMEOUT)
            except (TimeoutError, ConnectionError, OSError):
                await self._close_channel(ch_id, notify_car=True, reason="client_stalled")
        elif op == OP_CLOSE:
            if ch is not None:
                await self._close_channel(ch_id, notify_car=False, reason="car_closed")
        else:  # OP_OPEN from the car is not allowed
            _LOGGER.warning("%s: unexpected tunnel op %s from car", self.car.name, op)

    # ----------------------------------------------------------- diagnostics

    def diagnostics(self) -> dict[str, Any]:
        """Tunnel snapshot."""
        return {
            "requested": self.requested,
            "up": self.is_up,
            "bind": self.bind,
            "port": self.port,
            "idle_timeout_s": self.idle_timeout,
            "connected_since": self.connected_since,
            "channels": [
                {
                    "id": ch.id,
                    "bytes_to_car": ch.bytes_to_car,
                    "bytes_from_car": ch.bytes_from_car,
                }
                for ch in self._channels.values()
            ],
        }
