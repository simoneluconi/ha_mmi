"""Base entity for MMI Bridge."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .car import AudiCar, AudiMmiConfigEntry
from .const import SIGNAL_NEW_ENTITIES, SIGNAL_UPDATE


class AudiMmiEntity(Entity):
    """An entity fed by car pushes.

    Entities stay available when the car is off: they keep the last value the
    car reported (persisted across restarts). A value of null means "not
    available in the car" and shows as unknown.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, car: AudiCar, key: str) -> None:
        """Initialise; key is the schema id or one of the built-in keys."""
        self._car = car
        self._key = key
        self._attr_device_info = car.device_info

    async def async_added_to_hass(self) -> None:
        """Subscribe to pushes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATE.format(self._car.entry.entry_id),
                self._handle_push,
            )
        )

    @callback
    def _handle_push(self, changed: frozenset[str]) -> None:
        if self._key in changed:
            self._refresh()
            self.async_write_ha_state()

    @callback
    def _refresh(self) -> None:
        """Update the _attr_ values from the car state."""


@callback
def async_setup_dynamic(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    kind: str,
    factory: Callable[[AudiCar, str], Entity],
    add: Callable[[list[Any]], None],
) -> None:
    """Add entities for existing schema ids and for ids that appear later."""
    car = entry.runtime_data
    created: set[str] = set()

    @callback
    def _add(ids: list[str]) -> None:
        new = [sid for sid in ids if sid not in created]
        if not new:
            return
        created.update(new)
        add([factory(car, sid) for sid in new])

    _add(car.entity_ids_for(kind))

    @callback
    def _on_new(items: list[tuple[str, str]]) -> None:
        _add([sid for item_kind, sid in items if item_kind == kind])

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_NEW_ENTITIES.format(entry.entry_id), _on_new)
    )
