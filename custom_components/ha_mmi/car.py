"""Runtime state of one car (one config entry)."""

from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    AWAKE_WINDOW,
    CONF_CAR_ID,
    CONF_CAR_TOKEN,
    CONF_INTERVAL,
    DEFAULT_INTERVAL,
    DOMAIN,
    EVENT_COMMAND_RESULT,
    MAX_INTERVAL,
    MIN_INTERVAL,
    REBOOT_ONLINE_WINDOW,
    SIGNAL_NEW_ENTITIES,
    SIGNAL_REMOVED_ENTITIES,
    SIGNAL_UPDATE,
    STORAGE_KEY_PREFIX,
    STORAGE_SAVE_DELAY,
    STORAGE_VERSION,
)
from .protocol import (
    COMMAND_REBOOT_MMI,
    KIND_BINARY_SENSOR,
    KIND_SENSOR,
    REBOOT_TTL,
    CommandQueue,
    Location,
    Push,
    SchemaItem,
    is_stale,
    push_says_awake,
)
from .control import CarControl
from .tunnel import CarTunnel

_LOGGER = logging.getLogger(__name__)

# Keys used in the SIGNAL_UPDATE payload for the built-in entities.
KEY_LAST_SEEN = "__last_seen__"
KEY_IGNITION = "__ignition__"
KEY_LOCATION = "__location__"
KEY_REBOOT = "__reboot__"
KEY_AWAKE = "__awake__"

# Outcome of the last "Reboot MMI" press (button attribute "result").
REBOOT_PENDING = "pending"
REBOOT_OK = "ok"
REBOOT_FAILED = "failed"
REBOOT_EXPIRED = "expired"

KIND_DEVICE_TRACKER = "device_tracker"

# Schema ids that get no entity of their own because a built-in entity already
# shows them: the daemon's map has an "ignition" sensor (terminal 15) and the
# same state is the push's "ignition" field (binary_sensor.<car>_ignition).
# The value is still stored (diagnostics).
BUILTIN_IDS = frozenset({"ignition"})

_RECENT_RESULTS = 200
_RECENT_ACKED = 100


def storage_key(entry_id: str) -> str:
    """Return the Store key of a config entry."""
    return f"{STORAGE_KEY_PREFIX}.{entry_id}"


type AudiMmiConfigEntry = ConfigEntry[AudiCar]


class AudiCar:
    """State, schema and command queue of one car."""

    def __init__(self, hass: HomeAssistant, entry: AudiMmiConfigEntry) -> None:
        """Initialise from the config entry; call async_load next."""
        self.hass = hass
        self.entry = entry
        self.store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            storage_key(entry.entry_id),
            private=True,
            atomic_writes=True,
        )
        self.schema: dict[str, SchemaItem] = {}
        self.values: dict[str, Any] = {}
        self.ignition: bool | None = None
        # Do more reports follow the last push (protocol.push_says_awake)? With
        # last_seen it gives binary_sensor.<car>_mmi_awake.
        self.awake: bool | None = None
        self.last_seen: datetime | None = None
        self.location: Location | None = None
        self.last_boot: int | None = None
        self.last_seq: int | None = None
        self.last_event: str | None = None
        self.uptime_s: float | None = None
        self.queue = CommandQueue()
        # In memory only: de-duplicates results re-sent by the daemon and keeps
        # the type of recently acked commands for the result event.
        self._recent_results: deque[str] = deque(maxlen=_RECENT_RESULTS)
        self._recent_acked: OrderedDict[str, str] = OrderedDict()
        self._car_id_warned = False
        self._save_now = False
        # Last "Reboot MMI" press: command_id, pressed (ISO time), result
        # (REBOOT_*), message (the car's msg). In memory only.
        self.reboot: dict[str, Any] = {}
        self._reboot_timer: CALLBACK_TYPE | None = None
        self.tunnel = CarTunnel(hass, self)
        self.control = CarControl(hass, self)
        # Set by async_setup_entry from device_registry.async_get_or_create;
        # avoids identifier lookups (async_get_device is deprecated in 2026).
        self.device_id: str | None = None
        self.stats: dict[str, Any] = {
            "pushes": 0,
            "stale": 0,
            "last_warnings": [],
            "reported_car_id": None,
        }

    # ------------------------------------------------------------------ config

    @property
    def car_id(self) -> str:
        """Return the configured car id."""
        return self.entry.data[CONF_CAR_ID]

    @property
    def token(self) -> str:
        """Return the shared secret of the car."""
        return self.entry.data[CONF_CAR_TOKEN]

    @property
    def name(self) -> str:
        """Return the car (device) name."""
        return self.entry.data.get(CONF_NAME) or self.entry.title

    @property
    def interval(self) -> int:
        """Return the push interval suggested to the daemon."""
        value = self.entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = DEFAULT_INTERVAL
        return max(MIN_INTERVAL, min(MAX_INTERVAL, value))

    @property
    def unique_prefix(self) -> str:
        """Prefix for the unique ids of this car's entities."""
        return self.entry.unique_id or self.car_id

    @property
    def device_info(self) -> DeviceInfo:
        """Device registry info shared by all entities of the car."""
        return DeviceInfo(identifiers={(DOMAIN, self.car_id)})

    @callback
    def _remove_entities(self, items: list[tuple[str, str]], why: str) -> None:
        """Remove the data entities (kind, sid) from the registry.

        Removing the registry entry also removes the entity from Home
        Assistant. The platforms are told as well, so that an id that comes
        back later (same or other kind) gets a new entity.
        """
        registry = er.async_get(self.hass)
        for kind, sid in items:
            unique_id = f"{self.unique_prefix}_data_{sid}"
            entity_id = registry.async_get_entity_id(kind, DOMAIN, unique_id)
            if entity_id is not None:
                _LOGGER.info("%s: %s %s, removing %s", self.name, sid, why, entity_id)
                registry.async_remove(entity_id)
        async_dispatcher_send(
            self.hass, SIGNAL_REMOVED_ENTITIES.format(self.entry.entry_id), items
        )

    def entity_ids_for(self, kind: str) -> list[str]:
        """Return the schema ids that belong to a platform (built-in ids excluded)."""
        return [
            sid
            for sid, item in self.schema.items()
            if item.kind == kind and sid not in BUILTIN_IDS
        ]

    @callback
    def async_remove_builtin_duplicates(self) -> None:
        """Remove entities that earlier versions created for BUILTIN_IDS."""
        registry = er.async_get(self.hass)
        for sid in BUILTIN_IDS:
            unique_id = f"{self.unique_prefix}_data_{sid}"
            for platform in ("sensor", "binary_sensor"):
                entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
                if entity_id is not None:
                    _LOGGER.info(
                        "%s: removing %s (duplicate of the built-in %s entity)",
                        self.name,
                        entity_id,
                        sid,
                    )
                    registry.async_remove(entity_id)

    # ----------------------------------------------------------------- storage

    async def async_load(self) -> None:
        """Load persisted schema, values and command queue."""
        data = await self.store.async_load()
        if not isinstance(data, dict):
            return
        for raw in data.get("schema", []):
            try:
                item = SchemaItem.from_dict(raw)
            except ValueError:
                continue
            self.schema[item.id] = item
        values = data.get("values")
        if isinstance(values, dict):
            self.values = {k: v for k, v in values.items() if k in self.schema}
        ignition = data.get("ignition")
        self.ignition = ignition if isinstance(ignition, bool) else None
        awake = data.get("awake")
        self.awake = awake if isinstance(awake, bool) else None
        if isinstance(last_seen := data.get("last_seen"), str):
            self.last_seen = dt_util.parse_datetime(last_seen)
        if (location := data.get("location")) is not None:
            try:
                self.location = Location.from_dict(location)
            except ValueError:
                self.location = None
        boot, seq = data.get("boot"), data.get("seq")
        if isinstance(boot, int) and isinstance(seq, int):
            self.last_boot, self.last_seq = boot, seq
        self.queue = CommandQueue(data.get("commands") or [])

    @callback
    def _data_to_store(self) -> dict[str, Any]:
        return {
            "schema": [item.as_dict() for item in self.schema.values()],
            "values": self.values,
            "ignition": self.ignition,
            "awake": self.awake,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "location": self.location.as_dict() if self.location else None,
            "boot": self.last_boot,
            "seq": self.last_seq,
            "commands": self.queue.as_list(),
        }

    @callback
    def schedule_save(self, delay: float = STORAGE_SAVE_DELAY) -> None:
        """Persist the state (delayed, coalesced)."""
        self.store.async_delay_save(self._data_to_store, delay)

    async def async_flush(self) -> None:
        """Write the state now (on unload)."""
        await self.store.async_save(self._data_to_store())

    # ---------------------------------------------------------------- commands

    @callback
    def enqueue(
        self, cmd_type: str, fields: dict[str, Any] | None, ttl_s: int
    ) -> dict[str, Any]:
        """Queue a command for the next push response."""
        now = dt_util.utcnow().timestamp()
        cmd, dropped = self.queue.add(cmd_type, fields, ttl_s, now)
        for old in dropped:
            _LOGGER.warning(
                "%s: command queue full, dropped oldest command %s (%s)",
                self.name,
                old["id"],
                old["type"],
            )
        # Commands are rare and must survive a restart: save soon.
        self.schedule_save(1)
        # Every queued command (services, button, tunnel_close, any future
        # one) pokes the car, which then pushes at once and gets it in the
        # response; without a control socket it waits for the next push.
        self.control.poke(cmd_type)
        return cmd

    @callback
    def is_online(self, now: datetime | None = None) -> bool:
        """Return True when the car pushed recently and its ignition is not off."""
        if self.ignition is False or self.last_seen is None:
            return False
        now = now or dt_util.utcnow()
        return (now - self.last_seen).total_seconds() <= REBOOT_ONLINE_WINDOW

    @callback
    def awake_until(self) -> datetime | None:
        """When mmi_awake turns off without a new push; None when it is off.

        The car pushes at least every 60 s with the ignition on and every 120 s
        while it reports with the ignition off; AWAKE_WINDOW (180 s) without a
        push means it has gone to sleep (it gives no warning when the unit
        powers down).
        """
        if not self.awake or self.last_seen is None:
            return None
        return self.last_seen + timedelta(seconds=AWAKE_WINDOW)

    @callback
    def is_awake(self, now: datetime | None = None) -> bool:
        """Return True while the MMI is up and the car keeps reporting."""
        until = self.awake_until()
        return until is not None and (now or dt_util.utcnow()) < until

    @callback
    def async_request_reboot(self) -> dict[str, Any]:
        """Queue reboot_mmi with a short TTL; refuse when the car is not online.

        The daemon refuses the command when it arrives more than 60 s after
        it was queued, so a press never reboots the car later.
        """
        now = dt_util.utcnow()
        if not self.is_online(now):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="car_offline",
                translation_placeholders={"name": self.name},
            )
        if self.queue.has_pending(COMMAND_REBOOT_MMI, now.timestamp()):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="reboot_pending"
            )
        cmd = self.enqueue(COMMAND_REBOOT_MMI, {}, REBOOT_TTL)
        _LOGGER.info("%s: reboot of the MMI requested (command %s)", self.name, cmd["id"])
        self.reboot = {
            "command_id": cmd["id"],
            "pressed": now.isoformat(),
            "result": REBOOT_PENDING,
            "message": None,
        }
        self.async_cancel_reboot_timer()
        self._reboot_timer = async_call_later(
            self.hass, REBOOT_TTL + 1, self._async_reboot_expired
        )
        self._reboot_changed()
        return cmd

    @callback
    def async_cancel_reboot_timer(self) -> None:
        """Stop waiting for the reboot result (also on unload)."""
        if self._reboot_timer is not None:
            self._reboot_timer()
            self._reboot_timer = None

    @callback
    def _async_reboot_expired(self, _now: datetime) -> None:
        self._reboot_timer = None
        if self.reboot.get("result") == REBOOT_PENDING:
            _LOGGER.info(
                "%s: reboot command %s expired: the car did not pick it up",
                self.name,
                self.reboot.get("command_id"),
            )
            self.reboot["result"] = REBOOT_EXPIRED
            self._reboot_changed()

    @callback
    def _reboot_changed(self) -> None:
        async_dispatcher_send(
            self.hass,
            SIGNAL_UPDATE.format(self.entry.entry_id),
            frozenset({KEY_REBOOT}),
        )

    @callback
    def remember_command(self, cmd_id: str, cmd_type: str) -> None:
        """Remember the type of a command sent outside the queue."""
        self._recent_acked[cmd_id] = cmd_type
        self._recent_acked.move_to_end(cmd_id)
        while len(self._recent_acked) > _RECENT_ACKED:
            self._recent_acked.popitem(last=False)

    # -------------------------------------------------------------------- push

    async def async_process_push(self, push: Push) -> dict[str, Any]:
        """Apply a push; persist at once when it started a new boot."""
        response = self.async_handle_push(push)
        if self._save_now:
            self._save_now = False
            await self.async_flush()
        return response

    @callback
    def async_handle_push(self, push: Push) -> dict[str, Any]:
        """Apply an authenticated push and build the response body."""
        now = dt_util.utcnow()
        now_ts = now.timestamp()
        changed: set[str] = set()
        new_items: list[tuple[str, str]] = []
        dirty = False

        self.stats["pushes"] += 1
        self.stats["last_warnings"] = push.warnings[:20]
        if push.warnings:
            _LOGGER.debug("%s: push warnings: %s", self.name, push.warnings)

        # Acks and results are applied even for a stale push: they are
        # idempotent, and dropping them would make the car execute a command
        # twice.
        if push.ack or push.results:
            dirty |= self._apply_acks(push)

        stale = is_stale(
            self.last_boot, self.last_seq, push.boot, push.seq, push.event
        )
        if stale:
            self.stats["stale"] += 1
            _LOGGER.debug(
                "%s: ignoring stale push boot=%s seq=%s (last %s/%s)",
                self.name,
                push.boot,
                push.seq,
                self.last_boot,
                self.last_seq,
            )
        else:
            dirty = True
            if push.boot != self.last_boot:
                # A new daemon run (its boot may even be lower: random when
                # the daemon cannot persist it). Write it to disk before the
                # car gets its answer: with only the delayed save, a crash
                # would bring back the old boot and make every later push of
                # this run look stale.
                self._save_now = True
            self.last_boot, self.last_seq = push.boot, push.seq
            self.last_event = push.event
            self.uptime_s = push.uptime_s
            self._check_car_id(push.car_id)

            if push.schema is not None:
                if push.event == "startup":
                    # A startup push carries the daemon's complete schema:
                    # ids it no longer sends are gone for good (e.g. a sensor
                    # dropped from the map). Forget them and remove their
                    # entities, otherwise the stored schema would recreate
                    # them with stale values after every HA restart.
                    keep = {item.id for item in push.schema}
                    removed = [
                        (item.kind, sid)
                        for sid, item in self.schema.items()
                        if sid not in keep
                    ]
                    for _kind, sid in removed:
                        self.schema.pop(sid, None)
                        self.values.pop(sid, None)
                    if removed:
                        self._remove_entities(removed, "is no longer sent by the car")
                for item in push.schema:
                    old = self.schema.get(item.id)
                    if old is None or old.kind != item.kind:
                        if old is not None:
                            # Same unique id on another platform: the old
                            # entity goes, a new one of the new kind follows.
                            _LOGGER.warning(
                                "%s: %s changed kind %s -> %s; replacing the "
                                "%s entity with a %s entity",
                                self.name,
                                item.id,
                                old.kind,
                                item.kind,
                                old.kind,
                                item.kind,
                            )
                            self._remove_entities(
                                [(old.kind, item.id)], f"changed kind to {item.kind}"
                            )
                        new_items.append((item.kind, item.id))
                    if old != item:
                        changed.add(item.id)
                    self.schema[item.id] = item

            for sid, value in push.sensors.items():
                if sid not in self.schema:
                    # Unknown id without a schema: plain sensor named after it.
                    self.schema[sid] = SchemaItem(id=sid, kind=KIND_SENSOR)
                    new_items.append((KIND_SENSOR, sid))
                if sid not in self.values or self.values[sid] != value:
                    changed.add(sid)
                self.values[sid] = value

            ignition = push.ignition
            if ignition is None and push.event in ("ignition_on", "ignition_off"):
                ignition = push.event == "ignition_on"
            if ignition is not None and ignition != self.ignition:
                self.ignition = ignition
                changed.add(KEY_IGNITION)
            if ignition is False:
                # The daemon closes the tunnel on ignition off and never
                # reopens it: end the request too.
                self.tunnel.async_set_requested(False, "ignition_off")

            awake = push_says_awake(push)
            if awake != self.awake:
                _LOGGER.debug("%s: awake %s -> %s (%s)", self.name, self.awake, awake, push.event)
                self.awake = awake

            if push.location is not None:
                if self.location is None:
                    new_items.append((KIND_DEVICE_TRACKER, KEY_LOCATION))
                self.location = push.location
                changed.add(KEY_LOCATION)

        # Any authenticated, valid push proves the car is alive (and moves the
        # end of the mmi_awake window).
        self.last_seen = now
        changed.add(KEY_LAST_SEEN)
        changed.add(KEY_AWAKE)

        if self.queue.purge(now_ts):
            dirty = True
        if dirty:
            self.schedule_save()

        new_items = [(kind, sid) for kind, sid in new_items if sid not in BUILTIN_IDS]
        if new_items:
            async_dispatcher_send(
                self.hass, SIGNAL_NEW_ENTITIES.format(self.entry.entry_id), new_items
            )
        async_dispatcher_send(
            self.hass, SIGNAL_UPDATE.format(self.entry.entry_id), frozenset(changed)
        )

        return {
            "ok": True,
            "interval_s": self.interval,
            "commands": self.queue.pending(now_ts) + self.tunnel.pending_commands(),
        }

    def _check_car_id(self, reported: str | None) -> None:
        self.stats["reported_car_id"] = reported
        if reported is None or reported == self.car_id or self._car_id_warned:
            return
        # The token identifies the car; a different car_id is only reported.
        self._car_id_warned = True
        _LOGGER.warning(
            "%s: push authenticated with this car's token reports car_id %r "
            "(configured: %r)",
            self.name,
            reported,
            self.car_id,
        )

    def _apply_acks(self, push: Push) -> bool:
        removed = self.queue.ack(push.ack + list(push.results))
        for cmd in removed:
            self.remember_command(cmd["id"], cmd["type"])

        device_id = self._device_id()
        for cmd_id, result in push.results.items():
            if cmd_id in self._recent_results:
                continue
            self._recent_results.append(cmd_id)
            if not result.ok and self._recent_acked.get(cmd_id) == "tunnel_open":
                # The car refused (e.g. ignition off): do not offer the tunnel
                # again in every response, that would make the daemon push
                # its refusal every couple of seconds.
                self.tunnel.note_refused(result.msg)
            if cmd_id == self.reboot.get("command_id"):
                # The result of the last "Reboot MMI" press: ok = the car
                # reboots now; else the reason (stale, rate limited, ...).
                self.async_cancel_reboot_timer()
                self.reboot["result"] = REBOOT_OK if result.ok else REBOOT_FAILED
                self.reboot["message"] = result.msg
                log = _LOGGER.info if result.ok else _LOGGER.warning
                log(
                    "%s: reboot command %s: %s",
                    self.name,
                    cmd_id,
                    result.msg or ("ok" if result.ok else "failed"),
                )
                self._reboot_changed()
            self.hass.bus.async_fire(
                EVENT_COMMAND_RESULT,
                {
                    "car_id": self.car_id,
                    "config_entry_id": self.entry.entry_id,
                    "device_id": device_id,
                    "command_id": cmd_id,
                    "type": self._recent_acked.get(cmd_id),
                    "ok": result.ok,
                    "msg": result.msg,
                },
            )
        return bool(removed)

    def _device_id(self) -> str | None:
        return self.device_id

    # ------------------------------------------------------------- diagnostics

    def diagnostics(self) -> dict[str, Any]:
        """Return a diagnostics snapshot (redaction is done by the caller)."""
        now_ts = dt_util.utcnow().timestamp()
        return {
            "interval_s": self.interval,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "last_event": self.last_event,
            "boot": self.last_boot,
            "seq": self.last_seq,
            "uptime_s": self.uptime_s,
            "ignition": self.ignition,
            "awake": self.awake,
            "awake_now": self.is_awake(),
            "location": self.location.as_dict() if self.location else None,
            "schema": [item.as_dict() for item in self.schema.values()],
            "values": dict(self.values),
            "sensor_kinds": {
                KIND_SENSOR: len(self.entity_ids_for(KIND_SENSOR)),
                KIND_BINARY_SENSOR: len(self.entity_ids_for(KIND_BINARY_SENSOR)),
            },
            "queue": [
                {
                    "id": cmd["id"],
                    "type": cmd["type"],
                    "fields": cmd["fields"],
                    "expires_in_s": round(cmd["expires"] - now_ts),
                }
                for cmd in self.queue.as_list()
            ],
            "stats": dict(self.stats),
            "reboot": dict(self.reboot),
            "tunnel": self.tunnel.diagnostics(),
            "control": self.control.diagnostics(),
        }
