"""Diagnostics for MMI Bridge (token, location and message texts redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .car import AudiMmiConfigEntry
from .const import CONF_CAR_TOKEN

TO_REDACT = {
    CONF_CAR_TOKEN,
    "location",
    "lat",
    "lon",
    "latitude",
    "longitude",
    "text",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AudiMmiConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "car": async_redact_data(entry.runtime_data.diagnostics(), TO_REDACT),
    }
