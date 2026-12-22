"""Standalone tests of the push handling logic (no Home Assistant needed).

Runs the same steps as the view for a sequence of sample payloads:
parse_push -> is_stale -> ack/results -> queue -> response commands.

    python -m pytest tests_standalone        (or)
    python tests_standalone/test_protocol.py
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"

# Load protocol.py by path: importing the package would import Home Assistant.
_spec = importlib.util.spec_from_file_location(
    "ha_mmi_protocol",
    ROOT / "custom_components" / "ha_mmi" / "protocol.py",
)
protocol = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = protocol
_spec.loader.exec_module(protocol)


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeCar:
    """Mimics AudiCar.async_handle_push without Home Assistant."""

    def __init__(self) -> None:
        self.schema: dict[str, protocol.SchemaItem] = {}
        self.values: dict = {}
        self.ignition = None
        self.location = None
        self.last = (None, None)
        self.queue = protocol.CommandQueue()
        self.events: list[dict] = []
        self.applied = 0

    def handle(self, body: bytes, now: float) -> tuple[int, dict]:
        if len(body) > protocol.MAX_BODY_BYTES:
            return 413, {"ok": False, "error": "too_large"}
        try:
            obj = json.loads(body)
        except ValueError:
            return 400, {"ok": False, "error": "invalid_json"}
        try:
            push = protocol.parse_push(obj)
        except protocol.PayloadError as err:
            return 400, {"ok": False, "error": err.error}

        removed = self.queue.ack(push.ack + list(push.results))
        types = {cmd["id"]: cmd["type"] for cmd in removed}
        for cmd_id, res in push.results.items():
            self.events.append(
                {"command_id": cmd_id, "type": types.get(cmd_id), "ok": res.ok}
            )

        if not protocol.is_stale(*self.last, push.boot, push.seq, push.event):
            self.applied += 1
            self.last = (push.boot, push.seq)
            for item in push.schema or []:
                self.schema[item.id] = item
            for sid, value in push.sensors.items():
                self.schema.setdefault(sid, protocol.SchemaItem(id=sid))
                self.values[sid] = value
            if push.ignition is not None:
                self.ignition = push.ignition
            if push.location is not None:
                self.location = push.location
        self.queue.purge(now)
        return 200, {"ok": True, "interval_s": 30, "commands": self.queue.pending(now)}


def dump(obj: dict) -> bytes:
    return json.dumps(obj).encode()


def test_startup_payload_parses() -> None:
    push = protocol.parse_push(load("startup"))
    assert push.event == "startup"
    assert push.ignition is True
    ids = [item.id for item in push.schema]
    assert ids[:3] == ["odometer", "range", "fuel_level"]
    assert push.sensors["odometer"] == 170295
    assert push.sensors["range"] == 520
    assert push.sensors["fuel_level"] == 60
    assert push.sensors["adblue_range"] is None
    assert push.location.lat == 44.0 and push.location.acc_m == 10
    gear = next(item for item in push.schema if item.id == "gear")
    assert gear.options == ["p", "r", "n", "d", "s"]
    assert push.warnings == []


def test_sequence_through_handler() -> None:
    car = FakeCar()
    now = 1_000_000.0

    status, resp = car.handle(dump(load("startup")), now)
    assert status == 200 and resp == {"ok": True, "interval_s": 30, "commands": []}
    assert car.values["odometer"] == 170295
    assert car.ignition is True

    cmd, _ = car.queue.add("message", {"text": "Cancello aperto"}, 600, now)
    status, resp = car.handle(dump(load("update")), now + 30)
    assert status == 200
    assert resp["commands"] == [
        {
            "id": cmd["id"],
            "type": "message",
            "text": "Cancello aperto",
            "ttl_s": 570,
            "age_s": 30,
        }
    ]
    # Unknown id without schema becomes a plain sensor.
    assert "trip_avg_speed" in car.schema
    assert car.values["odometer"] == 170297

    off = load("ignition_off")
    off["ack"] = [cmd["id"]]
    off["results"] = {cmd["id"]: {"ok": True, "msg": ""}}
    status, resp = car.handle(dump(off), now + 60)
    assert status == 200 and resp["commands"] == []
    assert car.ignition is False
    assert car.events == [{"command_id": cmd["id"], "type": "message", "ok": True}]


def test_stale_requests_ignored_but_acks_applied() -> None:
    car = FakeCar()
    now = 1_000.0
    car.handle(dump(load("update")), now)  # boot 17 seq 2
    cmd, _ = car.queue.add("noop", None, 600, now)

    old = load("startup")  # boot 17 seq 1 (older), same boot -> stale
    old["sensors"] = {"odometer": 1}
    old["ack"] = [cmd["id"]]
    status, resp = car.handle(dump(old), now + 1)
    assert status == 200
    assert car.values["odometer"] == 170297  # not overwritten
    assert car.applied == 1
    assert resp["commands"] == []  # ...but the ack was honoured

    # Same (boot, seq) again: duplicate -> stale.
    assert protocol.is_stale(17, 2, 17, 2, "update")
    # Newer seq / newer boot: accepted.
    assert not protocol.is_stale(17, 2, 17, 3, "update")
    assert not protocol.is_stale(17, 2, 18, 0, "update")
    # Lower boot: stale, unless it is a startup (random boot after reflash).
    assert protocol.is_stale(17, 2, 3, 99, "update")
    assert not protocol.is_stale(17, 2, 3, 1, "startup")
    # Nothing seen yet.
    assert not protocol.is_stale(None, None, 0, 0, "update")


def test_errors() -> None:
    car = FakeCar()
    assert car.handle(b"{not json", 0)[0] == 400
    assert car.handle(dump({"v": 2, "seq": 1, "boot": 1}), 0)[1]["error"] == (
        "unsupported_version"
    )
    assert car.handle(dump({"v": 1, "seq": -1, "boot": 1}), 0)[0] == 400
    assert car.handle(dump({"v": 1, "seq": True, "boot": 1}), 0)[0] == 400
    assert car.handle(dump([1, 2]), 0)[1]["error"] == "invalid_body"
    big = b'{"v":1,"seq":1,"boot":1,"pad":"' + b"x" * protocol.MAX_BODY_BYTES + b'"}'
    assert car.handle(big, 0)[0] == 413


def test_lenient_items() -> None:
    push = protocol.parse_push(
        {
            "v": 1,
            "seq": 5,
            "boot": 1,
            "schema": [
                {"id": "ok_one", "kind": "sensor"},
                {"id": "bad id with spaces"},
                {"id": "lamp", "kind": "switch"},
                "garbage",
            ],
            "sensors": {"a": 1.5, "b": [1, 2], "c": {"x": 1}, "d": "x" * 400},
            "location": {"lat": 200, "lon": 11},
        }
    )
    assert [item.id for item in push.schema] == ["ok_one"]
    assert push.sensors == {"a": 1.5, "d": "x" * protocol.MAX_STATE_LEN}
    assert push.location is None
    assert len(push.warnings) == 6


def test_queue_ttl_cap_and_persistence() -> None:
    queue = protocol.CommandQueue(max_size=3)
    ids = [queue.add("noop", None, 100 + i, 0)[0]["id"] for i in range(3)]
    _, dropped = queue.add("message", {"text": "x"}, 10, 0)
    assert [c["id"] for c in dropped] == [ids[0]]
    assert len(queue) == 3

    restored = protocol.CommandQueue(queue.as_list(), max_size=3)
    assert [c["id"] for c in restored.pending(0)] == [
        c["id"] for c in queue.pending(0)
    ]

    # The message (ttl 10) expires first.
    assert [c["type"] for c in queue.purge(10)] == ["message"]
    assert all(c["type"] == "noop" for c in queue.pending(10))
    assert queue.pending(1000) == []

    try:
        queue.add("noop", {"id": "x"}, 10, 0)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("reserved field accepted")
    try:
        queue.add("noop", {"age_s": 0}, 10, 0)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("age_s accepted as a data field")


def test_age_and_has_pending() -> None:
    queue = protocol.CommandQueue()
    queue.add(protocol.COMMAND_REBOOT_MMI, None, protocol.REBOOT_TTL, 100.0)
    assert queue.has_pending("reboot_mmi", 100.0)
    assert not queue.has_pending("noop", 100.0)
    (wire,) = queue.pending(159.9)
    assert wire["type"] == "reboot_mmi"
    assert wire["age_s"] == 59 and wire["ttl_s"] == 1
    # Restored from the Store: the age still counts from the original queueing.
    (wire,) = protocol.CommandQueue(queue.as_list()).pending(130.0)
    assert wire["age_s"] == 30
    assert queue.pending(160.0) == []
    assert not queue.has_pending("reboot_mmi", 160.0)
    try:
        queue.add("Bad Type", None, 10, 0)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("bad type accepted")


def test_schema_precision() -> None:
    item = protocol.SchemaItem.from_dict({"id": "x", "precision": 2})
    assert item.precision == 2 and item.as_dict()["precision"] == 2
    for bad in (-1, 7, 1.5, True, "2"):
        assert protocol.SchemaItem.from_dict({"id": "x", "precision": bad}).precision is None
    assert protocol.SchemaItem.from_dict({"id": "x"}).precision is None


def test_awake_field() -> None:
    """hamib 0.3.9 "awake": optional bool; without it only ignition_off ends the reports."""
    base = {"v": 1, "seq": 1, "boot": 1, "ignition": False}
    cases = [
        ({"event": "update", "awake": True}, True, True),
        ({"event": "ignition_off", "awake": True}, True, True),   # awake reporting follows
        ({"event": "update", "awake": False}, False, False),      # no more reports
        ({"event": "startup", "awake": True}, True, True),        # a boot with the ignition off
        ({"event": "ignition_off"}, None, False),                 # 0.3.8, awake_reporting=0
        ({"event": "update"}, None, True),
        ({"event": "ignition_on", "ignition": True}, None, True),
    ]
    for extra, field, says in cases:
        push = protocol.parse_push({**base, **extra})
        assert push.awake is field, extra
        assert protocol.push_says_awake(push) is says, extra
        assert not push.warnings, extra
    # a bad value is dropped with a warning, the push still counts
    for bad in (1, "true", None, [], {}):
        push = protocol.parse_push({**base, "event": "update", "awake": bad})
        assert push.awake is None
        assert bool(push.warnings) == (bad is not None)
        assert protocol.push_says_awake(push) is True


def test_tunnel_frame_contract() -> None:
    # 16 KB of DATA per frame, 3 header bytes on top (daemon: TUNNEL_MAX_FRAME).
    assert protocol.TUNNEL_MAX_PAYLOAD == 16384
    assert protocol.TUNNEL_MAX_FRAME == 16387
    assert protocol.TUNNEL_FINAL_CLOSE_REASONS == {
        "idle", "ignition_off", "tunnel_close", "disabled"
    }


def test_fixtures_have_no_vin() -> None:
    import re

    vin = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")
    for path in FIXTURES.glob("*.json"):
        assert not vin.search(path.read_text(encoding="utf-8")), path.name


if __name__ == "__main__":
    failures = 0
    for name, func in list(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except Exception as err:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {err!r}")
    sys.exit(1 if failures else 0)
