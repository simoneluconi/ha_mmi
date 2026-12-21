"""Services (actions) of the MMI Bridge integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps

from .car import AudiCar
from .const import (
    ATTR_CAR_ID,
    ATTR_DATA,
    ATTR_DEVICE_ID,
    ATTR_TEXT,
    ATTR_TTL,
    ATTR_TYPE,
    CONF_CAR_ID,
    DEFAULT_TTL,
    DOMAIN,
    MAX_TTL,
    SERVICE_SEND_COMMAND,
    SERVICE_SEND_MESSAGE,
)
from .protocol import COMMAND_TYPE_RE, RESERVED_COMMAND_FIELDS

MAX_TEXT_LEN = 500
MAX_DATA_BYTES = 4096

_TARGET = {
    vol.Optional(ATTR_CAR_ID): cv.string,
    vol.Optional(ATTR_DEVICE_ID): vol.All(cv.ensure_list, [cv.string]),
}
_TTL = vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_TTL))

SEND_MESSAGE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TEXT): vol.All(cv.string, vol.Length(min=1, max=MAX_TEXT_LEN)),
        vol.Optional(ATTR_TTL, default=DEFAULT_TTL): _TTL,
        **_TARGET,
    }
)

SEND_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TYPE): vol.All(cv.string, vol.Match(COMMAND_TYPE_RE)),
        vol.Optional(ATTR_DATA, default=dict): dict,
        vol.Optional(ATTR_TTL, default=DEFAULT_TTL): _TTL,
        **_TARGET,
    }
)


def _resolve_cars(hass: HomeAssistant, call: ServiceCall) -> list[AudiCar]:
    """Cars addressed by the call; all loaded cars when no target is given."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_car_loaded"
        )

    device_ids: list[str] = call.data.get(ATTR_DEVICE_ID) or []
    car_id: str | None = call.data.get(ATTR_CAR_ID)

    selected = list(entries)
    if device_ids:
        known = {e.runtime_data.device_id for e in entries}
        for device_id in device_ids:
            if device_id not in known:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_device",
                    translation_placeholders={"device_id": device_id},
                )
        selected = [e for e in selected if e.runtime_data.device_id in device_ids]
    if car_id:
        selected = [e for e in selected if e.data.get(CONF_CAR_ID) == car_id]
    if not selected:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_matching_car"
        )
    return [entry.runtime_data for entry in selected]


def _queue(
    hass: HomeAssistant,
    call: ServiceCall,
    cmd_type: str,
    fields: dict[str, Any],
) -> ServiceResponse:
    cars = _resolve_cars(hass, call)
    queued = []
    for car in cars:
        try:
            cmd = car.enqueue(cmd_type, fields, call.data[ATTR_TTL])
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_command",
                translation_placeholders={"error": str(err)},
            ) from err
        queued.append({"car_id": car.car_id, "command_id": cmd["id"]})
    if call.return_response:
        return {"commands": queued}
    return None


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the services (once, from async_setup)."""

    async def send_message(call: ServiceCall) -> ServiceResponse:
        return _queue(hass, call, "message", {"text": call.data[ATTR_TEXT]})

    async def send_command(call: ServiceCall) -> ServiceResponse:
        data: dict[str, Any] = call.data[ATTR_DATA]
        clash = RESERVED_COMMAND_FIELDS.intersection(data)
        if clash:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_command",
                translation_placeholders={
                    "error": f"reserved key(s) in data: {', '.join(sorted(clash))}"
                },
            )
        try:
            size = len(json_dumps(data))
        except (TypeError, ValueError) as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_command",
                translation_placeholders={"error": "data is not JSON serialisable"},
            ) from err
        if size > MAX_DATA_BYTES:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_command",
                translation_placeholders={
                    "error": f"data larger than {MAX_DATA_BYTES} bytes"
                },
            )
        return _queue(hass, call, call.data[ATTR_TYPE], dict(data))

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_MESSAGE,
        send_message,
        schema=SEND_MESSAGE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_COMMAND,
        send_command,
        schema=SEND_COMMAND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
