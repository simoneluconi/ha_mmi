"""Binary sensors of the MMI Bridge integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .car import KEY_IGNITION, AudiCar, AudiMmiConfigEntry
from .control import KEY_CONTROL
from .entity import AudiMmiDataEntity, AudiMmiEntity, async_setup_dynamic
from .protocol import KIND_BINARY_SENSOR
from .sensor import default_name
from .tunnel import KEY_TUNNEL

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

_TRUE = {"on", "true", "1", "yes", "open", "opened", "active"}
_FALSE = {"off", "false", "0", "no", "closed", "inactive"}


def to_bool(value: Any) -> bool | None:
    """Interpret a pushed value as on/off; None when unknown."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors of a car."""
    car = entry.runtime_data
    async_add_entities(
        [
            AudiMmiIgnitionSensor(car),
            AudiMmiTunnelSensor(car),
            AudiMmiControlLinkSensor(car),
        ]
    )
    async_setup_dynamic(
        hass, entry, KIND_BINARY_SENSOR, AudiMmiDataBinarySensor, async_add_entities
    )


class AudiMmiIgnitionSensor(AudiMmiEntity, BinarySensorEntity):
    """Ignition state reported by the daemon."""

    _attr_translation_key = "ignition"

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_IGNITION)
        self._attr_unique_id = f"{car.unique_prefix}_ignition"
        self._refresh()

    @callback
    def _refresh(self) -> None:
        self._attr_is_on = self._car.ignition


class AudiMmiTunnelSensor(AudiMmiEntity, BinarySensorEntity):
    """On while the car's tunnel WebSocket is up and the LAN listener runs."""

    _attr_translation_key = "tunnel"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_TUNNEL)
        self._attr_unique_id = f"{car.unique_prefix}_tunnel"
        self._refresh()

    @callback
    def _refresh(self) -> None:
        tunnel = self._car.tunnel
        self._attr_is_on = tunnel.is_up
        self._attr_extra_state_attributes = {
            # the address actually bound while up, else the configured one
            "listen": tunnel.listen,
            "channels": tunnel.channel_count,
            "connected_since": tunnel.connected_since,
        }


class AudiMmiControlLinkSensor(AudiMmiEntity, BinarySensorEntity):
    """On while the car's control socket is connected (commands reach it at once)."""

    _attr_translation_key = "control_link"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_CONTROL)
        self._attr_unique_id = f"{car.unique_prefix}_control_link"
        self._refresh()

    @callback
    def _refresh(self) -> None:
        control = self._car.control
        self._attr_is_on = control.is_up
        self._attr_extra_state_attributes = {
            "connected_since": control.connected_since,
            "pokes_sent": control.pokes_sent,
        }


class AudiMmiDataBinarySensor(AudiMmiDataEntity, BinarySensorEntity):
    """A binary sensor described by the car's schema."""

    _kind = KIND_BINARY_SENSOR

    def __init__(self, car: AudiCar, sensor_id: str) -> None:
        """Initialise from a schema id."""
        super().__init__(car, sensor_id)
        self._attr_unique_id = f"{car.unique_prefix}_data_{sensor_id}"
        self._reported_class: str | None = None
        self._refresh()

    @callback
    def _refresh(self) -> None:
        item = self._car.schema[self._key]
        self._attr_name = item.name or default_name(item.id)
        device_class = None
        if item.device_class:
            try:
                device_class = BinarySensorDeviceClass(item.device_class.lower())
            except ValueError:
                if self._reported_class != item.device_class:
                    self._reported_class = item.device_class
                    _LOGGER.warning(
                        "%s: unknown binary_sensor device_class %r for %s, ignored",
                        self._car.name,
                        item.device_class,
                        item.id,
                    )
        self._attr_device_class = device_class
        self._attr_icon = item.icon
        self._attr_entity_category = (
            EntityCategory.DIAGNOSTIC
            if item.entity_category == EntityCategory.DIAGNOSTIC.value
            else None
        )
        self._attr_is_on = to_bool(self._car.values.get(self._key))
