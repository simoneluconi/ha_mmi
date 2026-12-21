"""Sensors of the MMI Bridge integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import math
from typing import Any

from homeassistant.components.sensor import (
    DEVICE_CLASS_STATE_CLASSES,
    DEVICE_CLASS_UNITS,
    NON_NUMERIC_DEVICE_CLASSES,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .car import KEY_LAST_SEEN, AudiCar, AudiMmiConfigEntry
from .entity import AudiMmiDataEntity, AudiMmiEntity, async_setup_dynamic
from .protocol import KIND_SENSOR, SchemaItem

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

try:  # Only in newer state class sets; optional.
    from homeassistant.components.sensor import STATE_CLASS_UNITS
except ImportError:  # pragma: no cover
    STATE_CLASS_UNITS: dict[Any, set[Any]] = {}


def _parse_enum[T](enum_cls: type[T], value: str | None) -> T | None:
    if value is None:
        return None
    try:
        return enum_cls(value.lower())  # type: ignore[call-arg]
    except ValueError:
        return None


def default_name(sensor_id: str) -> str:
    """Readable name for an id without a schema name."""
    return sensor_id.replace("_", " ").replace("-", " ").strip().capitalize()


@dataclass(slots=True)
class SensorDesc:
    """Schema entry checked against Home Assistant's sensor rules."""

    name: str
    device_class: SensorDeviceClass | None
    state_class: SensorStateClass | None
    unit: str | None
    options: list[str] | None
    icon: str | None
    entity_category: EntityCategory | None
    numeric: bool
    problems: list[str]
    precision: int | None = None


# Default display precision (decimals) by unit, for numeric sensors whose
# schema has no "precision": whole km/m/miles, one decimal for speeds,
# consumption, temperatures and pressures. Other units: Home Assistant's own
# default (the value as sent).
_PRECISION_BY_UNIT: dict[str, int] = {
    "km": 0,
    "m": 0,
    "mi": 0,
    "km/h": 1,
    "mph": 1,
    "m/s": 1,
    "km/l": 1,
    "l/100km": 1,
    "mpg": 1,
    "kwh/100km": 1,
    "°c": 1,
    "°f": 1,
    "bar": 1,
    "psi": 1,
    "kpa": 0,
}


def default_precision(unit: str | None) -> int | None:
    """Display precision suggested by the unit, or None."""
    if unit is None:
        return None
    return _PRECISION_BY_UNIT.get(unit.strip().lower())


def resolve_sensor_description(item: SchemaItem) -> SensorDesc:
    """Turn a schema entry into a combination Home Assistant accepts.

    Invalid or incompatible device_class / state_class / unit values are
    dropped (and reported in .problems) instead of making the state write fail.
    """
    problems: list[str] = []
    device_class = _parse_enum(SensorDeviceClass, item.device_class)
    if item.device_class and device_class is None:
        problems.append(f"unknown device_class {item.device_class!r}")
    state_class = _parse_enum(SensorStateClass, item.state_class)
    if item.state_class and state_class is None:
        problems.append(f"unknown state_class {item.state_class!r}")
    unit = item.unit
    options = item.options

    if options is not None and device_class is None:
        device_class = SensorDeviceClass.ENUM
    if options is not None and device_class is not SensorDeviceClass.ENUM:
        problems.append("options ignored: device_class is not enum")
        options = None
    if device_class is SensorDeviceClass.ENUM and options is None:
        options = []

    if device_class in NON_NUMERIC_DEVICE_CLASSES:
        if unit is not None:
            problems.append(f"unit dropped for {device_class}")
            unit = None
        if state_class is not None:
            problems.append(f"state_class dropped for {device_class}")
            state_class = None

    if (
        device_class is not None
        and (units := DEVICE_CLASS_UNITS.get(device_class)) is not None
        and unit not in units
    ):
        problems.append(f"device_class {device_class} dropped: unit {unit!r} invalid")
        device_class = None

    if (
        state_class is not None
        and device_class is not None
        and (classes := DEVICE_CLASS_STATE_CLASSES.get(device_class)) is not None
        and state_class not in classes
    ):
        problems.append(f"state_class {state_class} invalid for {device_class}")
        state_class = None

    if (
        state_class is not None
        and (units := STATE_CLASS_UNITS.get(state_class)) is not None
        and unit not in units
    ):
        problems.append(f"state_class {state_class} dropped: unit {unit!r} invalid")
        state_class = None

    entity_category = None
    if item.entity_category == EntityCategory.DIAGNOSTIC.value:
        entity_category = EntityCategory.DIAGNOSTIC
    elif item.entity_category is not None:
        problems.append(f"entity_category {item.entity_category!r} ignored")

    numeric = device_class not in NON_NUMERIC_DEVICE_CLASSES and (
        device_class is not None or state_class is not None or unit is not None
    )
    precision: int | None = None
    if numeric:
        precision = item.precision if item.precision is not None else default_precision(unit)
    elif item.precision is not None:
        problems.append("precision ignored: not a numeric sensor")
    return SensorDesc(
        name=item.name or default_name(item.id),
        device_class=device_class,
        state_class=state_class,
        unit=unit,
        options=options,
        icon=item.icon,
        entity_category=entity_category,
        numeric=numeric,
        problems=problems,
        precision=precision,
    )


def _to_datetime(value: Any) -> datetime | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        parsed = dt_util.parse_datetime(value)
        if parsed is not None and parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed
    return None


def coerce_sensor_value(desc: SensorDesc, value: Any) -> Any:
    """Convert a pushed value to what the sensor needs; None if impossible."""
    if value is None:
        return None
    device_class = desc.device_class
    if device_class is SensorDeviceClass.DATE:
        return dt_util.parse_date(value) if isinstance(value, str) else None
    if device_class is SensorDeviceClass.ENUM:
        text = str(value).lower() if isinstance(value, bool) else str(value)
        if desc.options and text not in desc.options:
            return None
        return text
    if device_class in NON_NUMERIC_DEVICE_CLASSES:
        # timestamp (and uptime on recent cores): needs an aware datetime.
        return _to_datetime(value)
    if desc.numeric:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return value if math.isfinite(value) else None
        if isinstance(value, str):
            try:
                number = float(value)
            except ValueError:
                return None
            return number if math.isfinite(number) else None
        return None
    if isinstance(value, bool):
        return "on" if value else "off"
    return value


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of a car."""
    car = entry.runtime_data
    async_add_entities([AudiMmiLastSeenSensor(car)])
    async_setup_dynamic(hass, entry, KIND_SENSOR, AudiMmiDataSensor, async_add_entities)


class AudiMmiDataSensor(AudiMmiDataEntity, SensorEntity):
    """A sensor described by the car's schema."""

    _kind = KIND_SENSOR

    def __init__(self, car: AudiCar, sensor_id: str) -> None:
        """Initialise from a schema id."""
        super().__init__(car, sensor_id)
        self._attr_unique_id = f"{car.unique_prefix}_data_{sensor_id}"
        self._reported: tuple[str, ...] = ()
        self._apply_description()
        self._attr_native_value = coerce_sensor_value(
            self._desc, car.values.get(sensor_id)
        )

    @callback
    def _apply_description(self) -> None:
        desc = resolve_sensor_description(self._car.schema[self._key])
        self._desc = desc
        self._attr_name = desc.name
        self._attr_device_class = desc.device_class
        self._attr_state_class = desc.state_class
        self._attr_native_unit_of_measurement = desc.unit
        self._attr_options = desc.options
        self._attr_suggested_display_precision = desc.precision
        self._attr_icon = desc.icon
        self._attr_entity_category = desc.entity_category
        if desc.problems and tuple(desc.problems) != self._reported:
            self._reported = tuple(desc.problems)
            _LOGGER.warning(
                "%s: schema of %s adjusted: %s",
                self._car.name,
                self._key,
                "; ".join(desc.problems),
            )

    @callback
    def _refresh(self) -> None:
        self._apply_description()
        raw = self._car.values.get(self._key)
        value = coerce_sensor_value(self._desc, raw)
        if value is None and raw is not None:
            _LOGGER.debug(
                "%s: value %r of %s does not fit %s; reported as unknown",
                self._car.name,
                raw,
                self._key,
                self._desc.device_class or "a numeric sensor",
            )
        self._attr_native_value = value


class AudiMmiLastSeenSensor(AudiMmiEntity, SensorEntity):
    """Time of the last valid push."""

    _attr_translation_key = "last_seen"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _unrecorded_attributes = frozenset({"boot", "seq", "uptime_s"})

    def __init__(self, car: AudiCar) -> None:
        """Initialise."""
        super().__init__(car, KEY_LAST_SEEN)
        self._attr_unique_id = f"{car.unique_prefix}_last_seen"
        self._refresh()

    @callback
    def _refresh(self) -> None:
        car = self._car
        self._attr_native_value = car.last_seen
        self._attr_extra_state_attributes = {
            "event": car.last_event,
            "boot": car.last_boot,
            "seq": car.last_seq,
            "uptime_s": car.uptime_s,
        }
