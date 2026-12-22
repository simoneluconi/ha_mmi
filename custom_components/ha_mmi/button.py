"""Reboot MMI button: asks the car to reboot its head unit (command reboot_mmi)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .car import KEY_REBOOT, AudiCar, AudiMmiConfigEntry
from .entity import AudiMmiEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the reboot button."""
    entry.async_on_unload(entry.runtime_data.async_cancel_reboot_timer)
    async_add_entities([AudiMmiRebootButton(entry.runtime_data)])


class AudiMmiRebootButton(AudiMmiEntity, ButtonEntity):
    """Press: queue reboot_mmi (TTL 60 s) for a car that is online.

    The attributes show the last press and the car's result: result is
    pending, ok (the unit reboots now; back in about a minute), failed (with
    the car's reason in message) or expired (not picked up within 60 s).
    """

    _attr_translation_key = "reboot_mmi"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_REBOOT)
        self._attr_unique_id = f"{car.unique_prefix}_reboot_mmi"
        self._refresh()

    @callback
    def _refresh(self) -> None:
        reboot = self._car.reboot
        attrs: dict[str, Any] = {}
        if reboot:
            attrs = {
                "command_id": reboot.get("command_id"),
                "pressed": reboot.get("pressed"),
                "result": reboot.get("result"),
                "message": reboot.get("message"),
            }
        self._attr_extra_state_attributes = attrs

    async def async_press(self) -> None:
        """Queue the reboot; HomeAssistantError when the car is not online."""
        self._car.async_request_reboot()
