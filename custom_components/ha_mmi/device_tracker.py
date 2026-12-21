"""GPS position of the car."""

from __future__ import annotations

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .car import KEY_LOCATION, KIND_DEVICE_TRACKER, AudiCar, AudiMmiConfigEntry
from .const import SIGNAL_NEW_ENTITIES
from .entity import AudiMmiEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the tracker once the car has reported a location.

    PROTOCOL.md: location is omitted until GPS is wired, so the entity is
    only created after the first fix (and then kept across restarts).
    """
    car = entry.runtime_data
    added = False

    @callback
    def _add() -> None:
        nonlocal added
        if not added:
            added = True
            async_add_entities([AudiMmiTracker(car)])

    if car.location is not None:
        _add()
        return

    @callback
    def _on_new(items: list[tuple[str, str]]) -> None:
        if any(kind == KIND_DEVICE_TRACKER for kind, _ in items):
            _add()

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_NEW_ENTITIES.format(entry.entry_id), _on_new)
    )


class AudiMmiTracker(AudiMmiEntity, TrackerEntity):
    """Car position (GPS)."""

    _attr_source_type = SourceType.GPS
    _attr_name = None  # The device name ("Audi A4") is the entity name.

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_LOCATION)
        self._attr_unique_id = f"{car.unique_prefix}_location"
        self._refresh()

    @property
    def device_info(self) -> DeviceInfo:
        """Attach the tracker to the car device."""
        return self._car.device_info

    @callback
    def _refresh(self) -> None:
        loc = self._car.location
        if loc is None:
            self._attr_latitude = self._attr_longitude = None
            self._attr_location_accuracy = 0
            self._attr_extra_state_attributes = {}
            return
        self._attr_latitude = loc.lat
        self._attr_longitude = loc.lon
        self._attr_location_accuracy = float(loc.acc_m or 0)
        attrs = {}
        if loc.speed_kmh is not None:
            attrs["speed_kmh"] = loc.speed_kmh
        if loc.heading is not None:
            attrs["heading"] = loc.heading
        self._attr_extra_state_attributes = attrs
