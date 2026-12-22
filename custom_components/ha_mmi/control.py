"""Control socket of one car (protocol v1.2).

The daemon keeps a WebSocket to /api/ha_mmi/control open while the ignition
is on (same Bearer car_token as the push). Whenever a command is queued for
the car, Home Assistant sends one tiny text message on it:

    {"t":"poke"}

and the car answers with an immediate push; the commands, acks and results
still travel in the push and its response, so the push protocol stays the
single source of truth. A poke carries no data and cannot make the car do
anything but push. Nothing else is sent; messages from the car are ignored.

Keep-alive: the car pings every 45 s and aiohttp answers with a pong. When
nothing arrives from the car for CONTROL_RECEIVE_TIMEOUT the connection is
taken as dead and closed. One connection per car: a new one replaces the old.
Without a connection (car parked, old daemon) nothing changes: commands wait
for the next push, as before.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
from typing import TYPE_CHECKING, Any

from aiohttp import WSMsgType, web

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import CONTROL_CLOSE_TIMEOUT, CONTROL_RECEIVE_TIMEOUT, SIGNAL_UPDATE

if TYPE_CHECKING:
    from .car import AudiCar

_LOGGER = logging.getLogger(__name__)

KEY_CONTROL = "__control__"

POKE = '{"t":"poke"}'


class CarControl:
    """Control socket state of one car."""

    def __init__(self, hass: HomeAssistant, car: AudiCar) -> None:
        """Initialise (not connected)."""
        self.hass = hass
        self.car = car
        self._ws: web.WebSocketResponse | None = None
        self._poke_task: asyncio.Task[None] | None = None
        self._poke_scheduled = False
        self.connected_since: str | None = None
        self.connects = 0
        self.pokes_sent = 0
        self.last_poke: str | None = None
        self.last_close_reason: str | None = None
        # Overridable in tests.
        self.receive_timeout: float = CONTROL_RECEIVE_TIMEOUT

    @property
    def is_up(self) -> bool:
        """True while the car's control socket is connected."""
        return self._ws is not None and not self._ws.closed

    def _notify(self) -> None:
        async_dispatcher_send(
            self.hass,
            SIGNAL_UPDATE.format(self.car.entry.entry_id),
            frozenset({KEY_CONTROL}),
        )

    # ------------------------------------------------------------------ poke

    @callback
    def poke(self, why: str) -> bool:
        """Ask the car to push now; False when it is not connected.

        Pokes are coalesced: commands queued in the same event loop iteration
        (or while a poke is still being written) give one poke; the push it
        triggers carries every command queued until then.
        """
        ws = self._ws
        if ws is None or ws.closed:
            return False
        if self._poke_scheduled or (
            self._poke_task is not None and not self._poke_task.done()
        ):
            return True
        self._poke_scheduled = True
        self.hass.loop.call_soon(self._start_poke, why)
        return True

    @callback
    def _start_poke(self, why: str) -> None:
        self._poke_scheduled = False
        ws = self._ws
        if ws is None or ws.closed:
            return
        self._poke_task = self.car.entry.async_create_background_task(
            self.hass, self._async_send_poke(ws, why), "ha_mmi control poke"
        )

    async def _async_send_poke(self, ws: web.WebSocketResponse, why: str) -> None:
        try:
            await ws.send_str(POKE)
        except (ConnectionError, RuntimeError) as err:
            _LOGGER.debug("%s: poke not sent (%s): %s", self.car.name, why, err)
            return
        self.pokes_sent += 1
        self.last_poke = dt_util.utcnow().isoformat()
        _LOGGER.debug("%s: poke sent (%s)", self.car.name, why)
        self._notify()

    # --------------------------------------------------------------- session

    async def async_run(self, ws: web.WebSocketResponse, peer: str | None) -> None:
        """Serve one control connection until it closes."""
        old, self._ws = self._ws, ws
        if old is not None and not old.closed:
            _LOGGER.info("%s: new control connection replaces the old one", self.car.name)
            # In the background: a dead old connection must not hold up the new one.
            self.car.entry.async_create_background_task(
                self.hass, self._async_close_ws(old, "replaced"), "ha_mmi control replace"
            )
        self.connects += 1
        self.connected_since = dt_util.utcnow().isoformat()
        _LOGGER.info("%s: control link up (car %s)", self.car.name, peer)
        self._notify()
        reason = "closed"
        try:
            while True:
                try:
                    msg = await ws.receive(timeout=self.receive_timeout)
                except TimeoutError:
                    reason = "timeout"
                    _LOGGER.info(
                        "%s: nothing from the car on the control link for %.0f s, closing",
                        self.car.name,
                        self.receive_timeout,
                    )
                    await self._async_close_ws(ws, "timeout")
                    break
                if msg.type in (WSMsgType.TEXT, WSMsgType.BINARY):
                    _LOGGER.debug("%s: ignoring a message on the control link", self.car.name)
                elif msg.type is WSMsgType.CLOSE:
                    extra = msg.extra if isinstance(msg.extra, str) else ""
                    reason = extra.strip()[:64] or "car_closed"
                    break
                elif msg.type is WSMsgType.ERROR:
                    reason = "websocket_error"
                    break
                elif msg.type in (WSMsgType.CLOSING, WSMsgType.CLOSED):
                    break
        finally:
            if self._ws is ws:
                self._ws = None
                self.connected_since = None
                self.last_close_reason = reason
                _LOGGER.info("%s: control link down (%s)", self.car.name, reason)
                self._notify()

    async def _async_close_ws(self, ws: web.WebSocketResponse, reason: str) -> None:
        with suppress(Exception):
            async with asyncio.timeout(CONTROL_CLOSE_TIMEOUT):
                await ws.close(code=1000, message=reason.encode()[:120])

    async def async_shutdown(self, reason: str) -> None:
        """Close the connection (entry unload, Home Assistant stop)."""
        ws = self._ws
        if ws is None:
            return
        self._ws = None
        self.connected_since = None
        self.last_close_reason = reason
        await self._async_close_ws(ws, reason)
        _LOGGER.info("%s: control link closed (%s)", self.car.name, reason)
        self._notify()

    # ----------------------------------------------------------- diagnostics

    def diagnostics(self) -> dict[str, Any]:
        """Control socket snapshot."""
        return {
            "up": self.is_up,
            "connected_since": self.connected_since,
            "connects": self.connects,
            "pokes_sent": self.pokes_sent,
            "last_poke": self.last_poke,
            "last_close_reason": self.last_close_reason,
            "receive_timeout_s": self.receive_timeout,
        }
