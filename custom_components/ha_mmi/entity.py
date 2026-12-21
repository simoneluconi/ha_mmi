"""Base entity for MMI Bridge."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .car import AudiCar, AudiMmiConfigEntry
from .const import SIGNAL_NEW_ENTITIES, SIGNAL_REMOVED_ENTITIES, SIGNAL_UPDATE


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
        if self._key in changed and self._is_current():
            self._refresh()
            self.async_write_ha_state()

    @callback
    def _is_current(self) -> bool:
        """False once the key no longer belongs to this entity.

        Data entities override this: after the car drops an id or changes its
        kind, the old entity is being removed (asynchronously) and must not
        read the new schema entry in the meantime.
        """
        return True

    @callback
    def _refresh(self) -> None:
        """Update the _attr_ values from the car state."""


class AudiMmiDataEntity(AudiMmiEntity):
    """An entity for one schema id of a given kind (sensor/binary_sensor)."""

    _kind: str

    @callback
    def _is_current(self) -> bool:
        item = self._car.schema.get(self._key)
        return item is not None and item.kind == self._kind


@callback
def async_setup_dynamic(
    hass: HomeAssistant,
    entry: AudiMmiConfigEntry,
    kind: str,
    factory: Callable[[AudiCar, str], Entity],
    add: Callable[[list[Any]], None],
) -> None:
    """Add entities for existing schema ids and for ids that appear later.

    `created` remembers the ids this platform has an entity for. The car
    signals ids whose entity it removed (id dropped by a startup push, or kind
    changed), so an id that comes back later gets a new entity.
    """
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

    @callback
    def _on_removed(items: list[tuple[str, str]]) -> None:
        for item_kind, sid in items:
            if item_kind == kind:
                created.discard(sid)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_NEW_ENTITIES.format(entry.entry_id), _on_new)
    )
    entry.async_on_unload(
        async_dispatcher_connect(
            hass, SIGNAL_REMOVED_ENTITIES.format(entry.entry_id), _on_removed
        )
    )
