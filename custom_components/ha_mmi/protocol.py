"""Wire protocol v1 between the hamib daemon and Home Assistant.

Pure Python on purpose (no Home Assistant imports): parsing and validating a
push, the (boot, seq) staleness rule and the command queue live here so they
can be unit tested without a running Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Any
import uuid

PROTOCOL_VERSION = 1
MAX_BODY_BYTES = 64 * 1024

MAX_SCHEMA_ITEMS = 200
MAX_SENSOR_ITEMS = 300
MAX_ACK_ITEMS = 100
MAX_STATE_LEN = 255  # Home Assistant state strings are capped at 255 chars.
MAX_NAME_LEN = 100
MAX_OPTIONS = 100
MAX_QUEUE = 20
MAX_COMMAND_ID_LEN = 64
MAX_EVENT_LEN = 32
MAX_MSG_LEN = 255

KIND_SENSOR = "sensor"
KIND_BINARY_SENSOR = "binary_sensor"
KINDS = (KIND_SENSOR, KIND_BINARY_SENSOR)

KNOWN_EVENTS = ("startup", "update", "ignition_off", "ignition_on")
EVENT_STARTUP = "startup"

# Sensor ids end up in unique ids: keep them simple.
SENSOR_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
COMMAND_TYPE_RE = re.compile(r"^[a-z0-9_]{1,32}$")
RESERVED_COMMAND_FIELDS = frozenset({"id", "type", "ttl_s", "age_s"})

# Reboots the head unit. The daemon refuses it when it was queued more than
# REBOOT_MAX_AGE_S ago (age_s), so a queued press never reboots the car later.
COMMAND_REBOOT_MMI = "reboot_mmi"
REBOOT_TTL = 60
REBOOT_MAX_AGE_S = 60


class PayloadError(Exception):
    """The request body is not a valid v1 push."""

    def __init__(self, error: str, detail: str = "") -> None:
        """Store a short machine readable error code and a detail text."""
        super().__init__(f"{error}: {detail}" if detail else error)
        self.error = error
        self.detail = detail


@dataclass(slots=True)
class SchemaItem:
    """One entity description sent by the daemon."""

    id: str
    kind: str = KIND_SENSOR
    name: str | None = None
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    icon: str | None = None
    entity_category: str | None = None
    options: list[str] | None = None
    precision: int | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serialisable dict (for the Store)."""
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "unit": self.unit,
            "device_class": self.device_class,
            "state_class": self.state_class,
            "icon": self.icon,
            "entity_category": self.entity_category,
            "options": list(self.options) if self.options is not None else None,
            "precision": self.precision,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> SchemaItem:
        """Parse one schema entry; raises ValueError when unusable."""
        if not isinstance(raw, dict):
            raise ValueError("schema entry is not an object")
        sid = raw.get("id")
        if not isinstance(sid, str) or not SENSOR_ID_RE.match(sid):
            raise ValueError(f"invalid schema id {sid!r}")
        kind = raw.get("kind", KIND_SENSOR)
        if kind is None:
            kind = KIND_SENSOR
        if kind not in KINDS:
            raise ValueError(f"unsupported kind {kind!r} for {sid}")
        options = raw.get("options")
        if options is not None:
            if not isinstance(options, list) or not all(
                isinstance(opt, str) for opt in options
            ):
                options = None
            else:
                options = [opt[:MAX_STATE_LEN] for opt in options[:MAX_OPTIONS]]
        return cls(
            id=sid,
            kind=kind,
            name=_opt_str(raw.get("name"), MAX_NAME_LEN),
            unit=_opt_str(raw.get("unit"), 32),
            device_class=_opt_str(raw.get("device_class"), 64),
            state_class=_opt_str(raw.get("state_class"), 64),
            icon=_icon(raw.get("icon")),
            entity_category=_opt_str(raw.get("entity_category"), 32),
            options=options,
            precision=_precision(raw.get("precision")),
        )


@dataclass(slots=True)
class Location:
    """GPS fix reported by the car."""

    lat: float
    lon: float
    acc_m: float | None = None
    speed_kmh: float | None = None
    heading: float | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serialisable dict."""
        return {
            "lat": self.lat,
            "lon": self.lon,
            "acc_m": self.acc_m,
            "speed_kmh": self.speed_kmh,
            "heading": self.heading,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> Location:
        """Parse a location object; raises ValueError when unusable."""
        if not isinstance(raw, dict):
            raise ValueError("location is not an object")
        lat = _finite(raw.get("lat"))
        lon = _finite(raw.get("lon"))
        if lat is None or lon is None:
            raise ValueError("location without lat/lon")
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError("location out of range")
        acc = _finite(raw.get("acc_m"))
        if acc is not None and acc < 0:
            acc = None
        return cls(
            lat=lat,
            lon=lon,
            acc_m=acc,
            speed_kmh=_finite(raw.get("speed_kmh")),
            heading=_finite(raw.get("heading")),
        )


@dataclass(slots=True)
class CommandResult:
    """Execution result of one command."""

    ok: bool
    msg: str = ""


@dataclass(slots=True)
class Push:
    """A validated push request."""

    v: int
    car_id: str | None
    seq: int
    boot: int
    uptime_s: float | None
    event: str
    ignition: bool | None
    schema: list[SchemaItem] | None
    sensors: dict[str, Any]
    location: Location | None
    ack: list[str]
    results: dict[str, CommandResult]
    warnings: list[str] = field(default_factory=list)
    # Awake reporting (hamib 0.3.9): True = the MMI runs with the ignition off and the car
    # keeps reporting; False = no more reports follow; None = not sent (ignition on or
    # unknown, awake reporting off, older daemons).
    awake: bool | None = None


def _opt_str(value: Any, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:max_len] or None


def _icon(value: Any) -> str | None:
    value = _opt_str(value, 64)
    if value is None or ":" not in value:
        return None
    return value


MAX_PRECISION = 6


def _precision(value: Any) -> int | None:
    """Optional display precision (decimals): an integer 0..MAX_PRECISION."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= MAX_PRECISION else None


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _int(value: Any, name: str, *, required: bool = True) -> int | None:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PayloadError("invalid_field", f"{name} must be a non-negative integer")
    return value


def sanitize_value(value: Any) -> tuple[bool, Any]:
    """Return (ok, value) for a sensor value: number, string, bool or None."""
    if value is None or isinstance(value, bool):
        return True, value
    if isinstance(value, int):
        return True, value
    if isinstance(value, float):
        return (True, value) if math.isfinite(value) else (True, None)
    if isinstance(value, str):
        return True, value[:MAX_STATE_LEN]
    return False, None


def parse_push(obj: Any) -> Push:
    """Validate a decoded JSON body. Raises PayloadError on fatal problems.

    Fatal: wrong top level shape, missing/invalid v, seq, boot.
    Lenient: individual bad schema entries, sensor values or a bad location are
    dropped and reported in Push.warnings, so one bad sensor never loses the
    whole push.
    """
    if not isinstance(obj, dict):
        raise PayloadError("invalid_body", "body must be a JSON object")
    version = obj.get("v")
    if isinstance(version, bool) or not isinstance(version, int):
        raise PayloadError("invalid_field", "v must be an integer")
    if version != PROTOCOL_VERSION:
        raise PayloadError("unsupported_version", f"v={version}")

    seq = _int(obj.get("seq"), "seq")
    boot = _int(obj.get("boot"), "boot")
    assert seq is not None and boot is not None

    warnings: list[str] = []

    car_id = obj.get("car_id")
    if car_id is not None and not isinstance(car_id, str):
        raise PayloadError("invalid_field", "car_id must be a string")

    uptime = obj.get("uptime_s")
    uptime_s = _finite(uptime)

    event = obj.get("event", "update")
    if not isinstance(event, str) or not event or len(event) > MAX_EVENT_LEN:
        raise PayloadError("invalid_field", "event must be a short string")
    if event not in KNOWN_EVENTS:
        warnings.append(f"unknown event {event!r}")

    ignition = obj.get("ignition")
    if ignition is not None and not isinstance(ignition, bool):
        raise PayloadError("invalid_field", "ignition must be a boolean")

    # Optional and informational: a bad value is dropped, the push still counts.
    awake = obj.get("awake")
    if awake is not None and not isinstance(awake, bool):
        warnings.append("awake must be a boolean")
        awake = None

    schema: list[SchemaItem] | None = None
    raw_schema = obj.get("schema")
    if raw_schema is not None:
        if not isinstance(raw_schema, list):
            raise PayloadError("invalid_field", "schema must be a list")
        if len(raw_schema) > MAX_SCHEMA_ITEMS:
            raise PayloadError("too_many_items", "schema")
        schema = []
        seen: set[str] = set()
        for raw in raw_schema:
            try:
                item = SchemaItem.from_dict(raw)
            except ValueError as err:
                warnings.append(str(err))
                continue
            if item.id in seen:
                warnings.append(f"duplicate schema id {item.id}")
                continue
            seen.add(item.id)
            schema.append(item)

    sensors: dict[str, Any] = {}
    raw_sensors = obj.get("sensors")
    if raw_sensors is not None:
        if not isinstance(raw_sensors, dict):
            raise PayloadError("invalid_field", "sensors must be an object")
        if len(raw_sensors) > MAX_SENSOR_ITEMS:
            raise PayloadError("too_many_items", "sensors")
        for sid, raw_value in raw_sensors.items():
            if not SENSOR_ID_RE.match(sid):
                warnings.append(f"invalid sensor id {sid!r}")
                continue
            ok, value = sanitize_value(raw_value)
            if not ok:
                warnings.append(f"invalid value type for {sid}")
                continue
            sensors[sid] = value

    location: Location | None = None
    raw_location = obj.get("location")
    if raw_location is not None:
        try:
            location = Location.from_dict(raw_location)
        except ValueError as err:
            warnings.append(str(err))

    ack: list[str] = []
    raw_ack = obj.get("ack")
    if raw_ack is not None:
        if not isinstance(raw_ack, list) or len(raw_ack) > MAX_ACK_ITEMS:
            raise PayloadError("invalid_field", "ack must be a short list")
        ack = [
            cid
            for cid in raw_ack
            if isinstance(cid, str) and 0 < len(cid) <= MAX_COMMAND_ID_LEN
        ]

    results: dict[str, CommandResult] = {}
    raw_results = obj.get("results")
    if raw_results is not None:
        if not isinstance(raw_results, dict) or len(raw_results) > MAX_ACK_ITEMS:
            raise PayloadError("invalid_field", "results must be a small object")
        for cid, raw in raw_results.items():
            if not 0 < len(cid) <= MAX_COMMAND_ID_LEN:
                continue
            if isinstance(raw, dict):
                ok = raw.get("ok")
                msg = raw.get("msg")
                results[cid] = CommandResult(
                    ok=ok if isinstance(ok, bool) else False,
                    msg=msg[:MAX_MSG_LEN] if isinstance(msg, str) else "",
                )
            elif isinstance(raw, bool):
                results[cid] = CommandResult(ok=raw)

    return Push(
        v=version,
        car_id=car_id,
        seq=seq,
        boot=boot,
        uptime_s=uptime_s,
        event=event,
        ignition=ignition,
        schema=schema,
        sensors=sensors,
        location=location,
        ack=ack,
        results=results,
        warnings=warnings,
        awake=awake,
    )


def push_says_awake(push: Push) -> bool:
    """Do more reports follow this push (the MMI is up and the car keeps pushing)?

    An explicit "awake" decides. Without it (the ignition on or unknown, awake reporting
    off, daemons before 0.3.9) every push but "ignition_off" means yes: after the
    ignition-off push such a car stays silent until the ignition is on again.
    """
    if push.awake is not None:
        return push.awake
    return push.event != "ignition_off"


def is_stale(
    last_boot: int | None, last_seq: int | None, boot: int, seq: int, event: str
) -> bool:
    """Return True when (boot, seq) is not newer than the last accepted push.

    PROTOCOL.md: the integration ignores requests with an older (boot, seq).
    A repeated (boot, seq) is treated as stale too (a retry of a request that
    was already applied).

    Exception: a "startup" push with a *different* boot is always accepted,
    and the integration then follows that boot. The daemon persists boot when
    it can, otherwise it picks a random one, so a new boot may be numerically
    smaller than the previous one; without this rule such a car would be
    ignored until its boot counter caught up. (A startup of the *same* boot
    with an older seq stays stale: it is a late copy of a request the daemon
    already retried.) The integration writes a newly accepted boot to disk
    before answering (AudiCar.async_process_push), so a restart cannot bring
    back the previous boot and make the new run look stale.
    """
    if last_boot is None or last_seq is None:
        return False
    if boot == last_boot:
        return seq <= last_seq
    if boot > last_boot:
        return False
    return event != EVENT_STARTUP


def _new_command_id() -> str:
    return uuid.uuid4().hex


def new_command_id() -> str:
    """Return a fresh command id."""
    return _new_command_id()


# --------------------------------------------------------------------------
# v1.1 SSH tunnel multiplexing (binary WebSocket frames)
#   byte 0    op
#   bytes 1-2 channel id, big endian
#   bytes 3.. payload: at most TUNNEL_MAX_PAYLOAD (16384) bytes, so a whole
#             frame (WebSocket message) is at most 3 + 16384 = 16387 bytes.
#             Both sides (this module and the daemon's tunnel.c) use this
#             limit; see docs/PROTOCOL.md.

OP_OPEN = 0x01  # HA -> car: open TCP to 127.0.0.1:22
OP_DATA = 0x02  # both ways
OP_CLOSE = 0x03  # both ways
OP_OPEN_OK = 0x04  # car -> HA
OP_OPEN_FAIL = 0x05  # car -> HA
TUNNEL_OPS = frozenset({OP_OPEN, OP_DATA, OP_CLOSE, OP_OPEN_OK, OP_OPEN_FAIL})

TUNNEL_MAX_CHANNELS = 4
TUNNEL_MAX_PAYLOAD = 16 * 1024  # data bytes per frame, header not included
TUNNEL_HEADER_LEN = 3
TUNNEL_MAX_FRAME = TUNNEL_HEADER_LEN + TUNNEL_MAX_PAYLOAD
TUNNEL_HIGH_WATER = 64 * 1024
TUNNEL_OPEN_TTL = 120

# Reason in the WebSocket close frame the daemon sends when it ends the tunnel
# on purpose. After these the integration turns the tunnel switch off (the car
# would not, or should not, reconnect); any other close keeps the request on
# and the next push response offers tunnel_open again.
TUNNEL_CLOSE_IDLE = "idle"
TUNNEL_CLOSE_IGNITION_OFF = "ignition_off"
TUNNEL_CLOSE_REQUESTED = "tunnel_close"
TUNNEL_CLOSE_DISABLED = "disabled"
TUNNEL_FINAL_CLOSE_REASONS = frozenset(
    {
        TUNNEL_CLOSE_IDLE,
        TUNNEL_CLOSE_IGNITION_OFF,
        TUNNEL_CLOSE_REQUESTED,
        TUNNEL_CLOSE_DISABLED,
    }
)


def encode_frame(op: int, channel: int, payload: bytes = b"") -> bytes:
    """Build one tunnel frame."""
    if op not in TUNNEL_OPS:
        raise ValueError(f"unknown op {op}")
    if not 0 <= channel <= 0xFFFF:
        raise ValueError("channel out of range")
    if len(payload) > TUNNEL_MAX_PAYLOAD:
        raise ValueError("payload too large")
    return bytes((op, channel >> 8, channel & 0xFF)) + payload


def decode_frame(frame: bytes) -> tuple[int, int, bytes]:
    """Split a tunnel frame into (op, channel, payload); ValueError if bad."""
    if len(frame) < TUNNEL_HEADER_LEN:
        raise ValueError("frame too short")
    if len(frame) > TUNNEL_MAX_FRAME:
        raise ValueError("frame too large")
    op = frame[0]
    if op not in TUNNEL_OPS:
        raise ValueError(f"unknown op {op}")
    return op, (frame[1] << 8) | frame[2], bytes(frame[TUNNEL_HEADER_LEN:])


class CommandQueue:
    """Commands waiting to be delivered to the car.

    A command stays in the queue (and is re-sent in every response) until the
    daemon acks it or it expires. The queue is capped: when full the oldest
    command is dropped.
    """

    def __init__(
        self, commands: list[dict[str, Any]] | None = None, max_size: int = MAX_QUEUE
    ) -> None:
        """Create the queue, optionally from stored commands."""
        self.max_size = max_size
        self._commands: list[dict[str, Any]] = []
        for raw in commands or []:
            if (
                isinstance(raw, dict)
                and isinstance(raw.get("id"), str)
                and isinstance(raw.get("type"), str)
                and isinstance(raw.get("expires"), (int, float))
                and isinstance(raw.get("fields", {}), dict)
            ):
                self._commands.append(
                    {
                        "id": raw["id"],
                        "type": raw["type"],
                        "fields": dict(raw.get("fields", {})),
                        "created": float(raw.get("created", raw["expires"])),
                        "expires": float(raw["expires"]),
                    }
                )
        self._commands = self._commands[-max_size:]

    def __len__(self) -> int:
        """Return the number of queued commands (expired ones included)."""
        return len(self._commands)

    def add(
        self,
        cmd_type: str,
        fields: dict[str, Any] | None,
        ttl_s: int,
        now: float,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Queue a command. Returns (command, dropped_commands)."""
        if not COMMAND_TYPE_RE.match(cmd_type):
            raise ValueError(f"invalid command type {cmd_type!r}")
        fields = dict(fields or {})
        clash = RESERVED_COMMAND_FIELDS.intersection(fields)
        if clash:
            raise ValueError(f"reserved field(s) in data: {', '.join(sorted(clash))}")
        if ttl_s <= 0:
            raise ValueError("ttl_s must be positive")
        self.purge(now)
        cmd = {
            "id": _new_command_id(),
            "type": cmd_type,
            "fields": fields,
            "created": now,
            "expires": now + ttl_s,
        }
        self._commands.append(cmd)
        dropped: list[dict[str, Any]] = []
        while len(self._commands) > self.max_size:
            dropped.append(self._commands.pop(0))
        return cmd, dropped

    def purge(self, now: float) -> list[dict[str, Any]]:
        """Drop expired commands and return them."""
        expired = [cmd for cmd in self._commands if cmd["expires"] <= now]
        if expired:
            self._commands = [cmd for cmd in self._commands if cmd["expires"] > now]
        return expired

    def ack(self, ids: list[str]) -> list[dict[str, Any]]:
        """Remove acknowledged commands and return them."""
        wanted = set(ids)
        removed = [cmd for cmd in self._commands if cmd["id"] in wanted]
        if removed:
            self._commands = [
                cmd for cmd in self._commands if cmd["id"] not in wanted
            ]
        return removed

    def get(self, cmd_id: str) -> dict[str, Any] | None:
        """Return a queued command by id."""
        for cmd in self._commands:
            if cmd["id"] == cmd_id:
                return cmd
        return None

    def pending(self, now: float) -> list[dict[str, Any]]:
        """Commands in wire format, oldest first.

        ttl_s = remaining seconds; age_s = whole seconds since the command was
        queued (Home Assistant's clock: the car's clock is not set).
        """
        out = []
        for cmd in self._commands:
            remaining = cmd["expires"] - now
            if remaining <= 0:
                continue
            wire: dict[str, Any] = {"id": cmd["id"], "type": cmd["type"]}
            wire.update(cmd["fields"])
            wire["ttl_s"] = max(1, math.ceil(remaining))
            wire["age_s"] = max(0, math.floor(now - cmd["created"]))
            out.append(wire)
        return out

    def has_pending(self, cmd_type: str, now: float) -> bool:
        """Return True when a command of this type waits for delivery or its ack."""
        return any(
            cmd["type"] == cmd_type and cmd["expires"] > now for cmd in self._commands
        )

    def as_list(self) -> list[dict[str, Any]]:
        """Return the stored form (for the Store)."""
        return [dict(cmd, fields=dict(cmd["fields"])) for cmd in self._commands]
