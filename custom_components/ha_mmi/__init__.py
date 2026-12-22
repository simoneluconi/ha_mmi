"""MMI Bridge (ha_mmi): car data pushed by the hamib daemon on the head unit.

The car POSTs to /api/ha_mmi/push (see view.py); pending commands queued by
the ha_mmi.send_* services, the notify entity and the Reboot MMI button ride
back in the response. The on-demand SSH tunnel (protocol v1.1) uses the WebSocket
/api/ha_mmi/tunnel (tunnel.py). While the ignition is on, the car keeps the
control WebSocket /api/ha_mmi/control (protocol v1.2, control.py) open: a
queued command pokes the car, which pushes at once.
"""

from __future__ import annotations

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .car import AudiCar, AudiMmiConfigEntry, storage_key
from .const import DOMAIN, STORAGE_VERSION
from .services import async_setup_services
from .view import AudiMmiControlView, AudiMmiPushView, AudiMmiTunnelView

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.SWITCH,
    Platform.BUTTON,
    Platform.NOTIFY,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the push view and the services once per hass instance."""
    hass.http.register_view(AudiMmiPushView())
    hass.http.register_view(AudiMmiTunnelView())
    hass.http.register_view(AudiMmiControlView())
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AudiMmiConfigEntry) -> bool:
    """Set up one car."""
    car = AudiCar(hass, entry)
    await car.async_load()

    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, car.car_id)},
        name=car.name,
        manufacturer="Audi",
        model="MMI (hamib)",
    )
    car.device_id = device.id
    car.async_remove_builtin_duplicates()

    entry.runtime_data = car
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    async def _async_stop(_event: Event) -> None:
        # Tell the car why its control socket goes away (it reconnects with
        # backoff once Home Assistant is back).
        await car.control.async_shutdown("stop")

    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _async_stop))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: AudiMmiConfigEntry) -> None:
    """Options (or the token) changed: apply them without a reload.

    The push interval, idle timeout and token are read live; a running
    tunnel listener is moved to the new bind/port.
    """
    await entry.runtime_data.tunnel.async_apply_options()


async def async_unload_entry(hass: HomeAssistant, entry: AudiMmiConfigEntry) -> bool:
    """Unload a car: stop the tunnel, flush its state to disk."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.control.async_shutdown("unload")
        await entry.runtime_data.tunnel.async_shutdown()
        await entry.runtime_data.async_flush()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AudiMmiConfigEntry) -> None:
    """Delete the stored state of a removed car."""
    await Store(hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_remove()
