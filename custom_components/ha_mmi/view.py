"""HTTP endpoint the car pushes to."""

from __future__ import annotations

from http import HTTPStatus
import hmac
import logging
from typing import Any

from aiohttp import hdrs, web
from aiohttp.web_exceptions import HTTPUnauthorized

from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.components.http.ban import process_success_login
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util.json import json_loads

from .car import AudiCar
from .const import (
    CONF_CAR_TOKEN,
    CONTROL_MAX_MSG,
    CONTROL_URL,
    CONTROL_VIEW_NAME,
    DOMAIN,
    PUSH_URL,
    PUSH_VIEW_NAME,
    TUNNEL_HEARTBEAT,
    TUNNEL_URL,
    TUNNEL_VIEW_NAME,
)
from .protocol import (
    MAX_BODY_BYTES,
    TUNNEL_HEADER_LEN,
    TUNNEL_MAX_PAYLOAD,
    PayloadError,
    parse_push,
)

_LOGGER = logging.getLogger(__name__)

_UNAUTHORIZED_BODY = '{"ok": false, "error": "unauthorized"}'


def match_entry(hass: HomeAssistant, authorization: str | None) -> ConfigEntry | None:
    """Return the config entry whose car_token matches the Bearer header.

    Every entry is compared (no early exit) with hmac.compare_digest.
    """
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    presented = token.encode()
    match: ConfigEntry | None = None
    for entry in hass.config_entries.async_entries(DOMAIN):
        stored = entry.data.get(CONF_CAR_TOKEN)
        if isinstance(stored, str) and hmac.compare_digest(
            stored.encode(), presented
        ):
            match = entry
    return match


async def read_limited(request: web.Request, limit: int) -> bytes | None:
    """Read the body, or return None when it is larger than limit bytes."""
    if request.content_length is not None and request.content_length > limit:
        return None
    data = bytearray()
    async for chunk in request.content.iter_chunked(8192):
        data += chunk
        if len(data) > limit:
            return None
    return bytes(data)


class AudiMmiPushView(HomeAssistantView):
    """Receive car pushes; answer with the pending commands.

    requires_auth is False because the car does not hold a Home Assistant
    token: it authenticates with its own car_token. A missing or wrong token
    raises HTTPUnauthorized, which Home Assistant's ban middleware turns into
    process_wrong_login() (log + notification + ip_ban counter), the same
    path HomeAssistantView uses for its own authentication failures.
    """

    url = PUSH_URL
    name = PUSH_VIEW_NAME
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        """Handle a push from the car."""
        car = authenticate(request)
        if isinstance(car, web.Response):
            return car

        body = await read_limited(request, MAX_BODY_BYTES)
        if body is None:
            return _error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too_large")

        try:
            obj: Any = json_loads(body)
        except ValueError:
            return _error(HTTPStatus.BAD_REQUEST, "invalid_json")

        try:
            push = parse_push(obj)
        except PayloadError as err:
            _LOGGER.warning("%s: rejected push: %s", car.name, err)
            return _error(HTTPStatus.BAD_REQUEST, err.error)

        return self.json(await car.async_process_push(push))


class AudiMmiTunnelView(HomeAssistantView):
    """WebSocket the car opens for the on-demand SSH tunnel (v1.1).

    Same authentication as the push view. Accepted only while the tunnel
    switch is on.
    """

    url = TUNNEL_URL
    name = TUNNEL_VIEW_NAME
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        """Upgrade to a WebSocket and relay channels until it closes."""
        car = authenticate(request)
        if isinstance(car, web.Response):
            return car
        if not car.tunnel.requested:
            _LOGGER.info("%s: tunnel connection refused: not requested", car.name)
            return _error(HTTPStatus.CONFLICT, "not_requested")

        ws = web.WebSocketResponse(
            heartbeat=TUNNEL_HEARTBEAT,
            # aiohttp rejects size >= max_msg_size, hence +1; decode_frame
            # enforces the exact 16 KB payload limit.
            max_msg_size=TUNNEL_HEADER_LEN + TUNNEL_MAX_PAYLOAD + 1,
        )
        if not ws.can_prepare(request).ok:
            return _error(HTTPStatus.BAD_REQUEST, "websocket_required")
        await ws.prepare(request)
        await car.tunnel.async_run(ws, request.remote)
        return ws


class AudiMmiControlView(HomeAssistantView):
    """WebSocket the car keeps open while the ignition is on (v1.2).

    Same authentication as the push view. Home Assistant sends a poke on it
    whenever a command is queued; the car answers with a push. See control.py.
    """

    url = CONTROL_URL
    name = CONTROL_VIEW_NAME
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        """Upgrade to a WebSocket and keep it until it closes."""
        car = authenticate(request)
        if isinstance(car, web.Response):
            return car
        # No server pings: the car pings (its interval fits its mobile network's
        # NAT); aiohttp answers them, and control.py closes a silent connection.
        ws = web.WebSocketResponse(
            heartbeat=None, autoping=True, max_msg_size=CONTROL_MAX_MSG
        )
        if not ws.can_prepare(request).ok:
            return _error(HTTPStatus.BAD_REQUEST, "websocket_required")
        await ws.prepare(request)
        await car.control.async_run(ws, request.remote)
        return ws


def _error(status: HTTPStatus, error: str) -> web.Response:
    return HomeAssistantView.json({"ok": False, "error": error}, status_code=status)


def authenticate(request: web.Request) -> AudiCar | web.Response:
    """Check the car token; return the car or an error response.

    Missing or wrong token: raise HTTPUnauthorized so the ban middleware
    counts it (process_wrong_login). Valid token: reset the IP's counter
    (process_success_login), as a successful login does.
    """
    hass = request.app[KEY_HASS]
    entry = match_entry(hass, request.headers.get(hdrs.AUTHORIZATION))
    if entry is None:
        raise HTTPUnauthorized(
            text=_UNAUTHORIZED_BODY,
            content_type="application/json",
            headers={hdrs.WWW_AUTHENTICATE: 'Bearer realm="ha_mmi"'},
        )
    if entry.disabled_by is not None:
        # Valid token, integration disabled by the user: make the daemon
        # back off (403) without counting a failed login.
        return _error(HTTPStatus.FORBIDDEN, "disabled")
    if entry.state is not ConfigEntryState.LOADED:
        return _error(HTTPStatus.SERVICE_UNAVAILABLE, "not_ready")
    process_success_login(request)
    return entry.runtime_data
