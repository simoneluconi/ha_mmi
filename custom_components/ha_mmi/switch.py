"""SSH tunnel request switch (protocol v1.1)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .car import AudiCar, AudiMmiConfigEntry
from .entity import AudiMmiEntity
from .tunnel import KEY_TUNNEL

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the tunnel switch."""
    async_add_entities([AudiMmiTunnelSwitch(entry.runtime_data)])


class AudiMmiTunnelSwitch(AudiMmiEntity, SwitchEntity):
    """On: ask the car to open the SSH tunnel.

    Deliberately not a RestoreEntity: always off after a restart.
    Turned off automatically on ignition off and idle timeout.
    """

    _attr_translation_key = "ssh_tunnel"

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_TUNNEL)
        self._attr_unique_id = f"{car.unique_prefix}_ssh_tunnel"
        self._refresh()

    @callback
    def _refresh(self) -> None:
        self._attr_is_on = self._car.tunnel.requested

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Request the tunnel."""
        self._car.tunnel.async_set_requested(True, "switch")

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Cancel the tunnel (closes it if it is up)."""
        self._car.tunnel.async_set_requested(False, "switch")
