#!/usr/bin/env python3
"""Reference implementation of ha_sensors.map (see README.md, "Sensor map").

Reads a DSITracer capture (file or stdin), applies the map and prints every
sensor state change:

    python dsi_sensors.py ../../daemon/conf/ha_sensors.map ../../daemon/tests/fixtures/capture1.txt
    python dsi_sensors.py ../../daemon/conf/ha_sensors.map capture.txt --final   # last state only

Standard library only. The C daemon (hamib) should behave exactly like this file.
It accepts the full hamib map syntax, including the hamib extensions:
  - transforms na_le:<f> / na_ge:<f> (value <= / >= f becomes unavailable) and b64
    (base64-decode the value);
  - an optional trailing "@slow" token after the name (a push-timing hint for the daemon;
    here it is only parsed and exposed as SensorLine.slow);
  - an optional trailing "@diag" token (with @slow in any order): the daemon's schema marks
    the entity diagnostic; exposed as SensorLine.diag;
  - hold:<ms> (daemon debounce: a change back to 0/off/false waits <ms> after the last other
    value); parsed and exposed as SensorLine.hold_ms, not applied by this offline decoder;
  - VIN methods (updateVINData, updateVIN, updateVehicleIdentificationNumber) are refused.
"""
from __future__ import annotations

import base64
import binascii
import math
import os
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # works with python -I too
import dsi_parse as P  # noqa: E402

TRANSFORM_NAMES = ("raw", "int", "bool", "float_bits", "double_bits", "scale",
                   "offset", "recip", "round", "neg_if", "enum",
                   "na_le", "na_ge", "b64")          # last three: hamib extensions

# Methods that carry the VIN: never mapped (same list as hamib's dsi_sensitive_method()).
SENSITIVE_METHODS = ("updateVINData", "updateVIN", "updateVehicleIdentificationNumber")


class MapError(ValueError):
    pass


@dataclass
class Cond:
    path: str
    values: Tuple[str, ...]


@dataclass
class SensorLine:
    key: str                  # DSICarKombiListener#updateBCTankLevel1
    path: str                 # "1", "0.1", "-"
    guard: List[Cond]         # all must hold
    sensor_id: str
    transforms: List[Tuple[str, str]]   # (name, argument)
    unit: Optional[str]
    device_class: Optional[str]
    icon: Optional[str]
    name: str
    lineno: int
    slow: bool = False        # hamib "@slow" token after the name
    hold_ms: int = 0          # hamib "hold:<ms>" (timing only, not a value step)
    diag: bool = False        # hamib "@diag" token after the name

    @property
    def is_binary(self) -> bool:
        """binary_sensor iff the last transform is bool, or an enum mapping only to ON/OFF."""
        if not self.transforms:
            return False
        t, arg = self.transforms[-1]
        if t == "bool":
            return True
        if t == "enum":
            targets = {kv.split("=", 1)[1] for kv in arg.split(",")}
            return targets <= {"ON", "OFF"}
        return False


def _parse_cond(text: str, lineno: int) -> Cond:
    if "=" not in text:
        raise MapError(f"line {lineno}: bad guard {text!r}")
    p, vals = text.split("=", 1)
    _check_path(p, lineno)
    return Cond(p, tuple(vals.split(",")))


def _check_path(p: str, lineno: int) -> None:
    if p == "-":
        return
    for part in p.split("."):
        if not part.isdigit():
            raise MapError(f"line {lineno}: bad field path {p!r}")


def _parse_hold(text: str, lineno: int) -> int:
    """hold:<ms> anywhere in the pipeline (hamib: 1..600000 ms); 0 if absent."""
    hold = 0
    for step in text.split("|"):
        name, _, arg = step.partition(":")
        if name == "hold":
            if not arg.isdigit() or not 0 < int(arg) <= 600000:
                raise MapError(f"line {lineno}: bad hold argument {arg!r} (ms)")
            hold = max(hold, int(arg))
    return hold


def _parse_transforms(text: str, lineno: int) -> List[Tuple[str, str]]:
    out = []
    for step in text.split("|"):
        name, _, arg = step.partition(":")
        if name == "hold":
            continue                  # timing rule, not a value step (see _parse_hold)
        if name not in TRANSFORM_NAMES:
            raise MapError(f"line {lineno}: unknown transform {name!r}")
        if name in ("scale", "offset", "recip", "na_le", "na_ge"):
            float(arg)
        elif name == "round":
            int(arg)
        elif name == "enum":
            if not arg or any("=" not in kv for kv in arg.split(",")):
                raise MapError(f"line {lineno}: bad enum {arg!r}")
        elif name == "neg_if":
            _parse_cond(arg, lineno)
        out.append((name, arg))
    return out


def parse_lines(text_lines) -> List[SensorLine]:
    """Map lines (an iterable of strings) -> SensorLines; blank lines and comments skipped."""
    lines: List[SensorLine] = []
    for lineno, ln in enumerate(text_lines, 1):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 7)
        if len(parts) < 8:
            raise MapError(f"line {lineno}: expected 8 columns, got {len(parts)}")
        key, fpath, sid, tr, unit, dclass, icon, name = parts
        if "#" not in key:
            raise MapError(f"line {lineno}: key must be <interface-short>#<method>")
        if key.split("#", 1)[1] in SENSITIVE_METHODS:
            raise MapError(f"line {lineno}: {key} is sensitive (VIN) and cannot be mapped")
        slow = diag = False
        words = name.split()
        while words and words[-1] in ("@slow", "@diag"):
            if words.pop() == "@slow":
                slow = True
            else:
                diag = True
            name = " ".join(words)
            if not name:
                raise MapError(f"line {lineno}: name missing before @slow/@diag")
        path, _, guard_s = fpath.partition("?")
        _check_path(path, lineno)
        guard = [_parse_cond(c, lineno) for c in guard_s.split("&")] if guard_s else []
        lines.append(SensorLine(
            key, path, guard, sid, _parse_transforms(tr, lineno),
            None if unit == "-" else unit,
            None if dclass == "-" else dclass,
            None if icon == "-" else icon,
            name, lineno, slow, _parse_hold(tr, lineno), diag))
    return lines


def load_map(path: str) -> List[SensorLine]:
    with open(path, "r", encoding="utf-8") as fh:
        return parse_lines(fh)


# ---------------------------------------------------------------- evaluation

def _num(v):
    v = P.leaf_value(v)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    raise TypeError(f"not a number: {v!r}")


def _get(arg0, path: str):
    v = P.resolve_path(arg0, path)
    if v is None:
        raise KeyError(path)
    if isinstance(v, (P.Struct, P.Array)) and path != "-":
        raise KeyError(path)          # path must end at a leaf
    return P.leaf_value(v)


def _cond_ok(arg0, c: Cond) -> bool:
    try:
        v = _get(arg0, c.path)
    except (KeyError, IndexError):
        return False
    return str(v) in c.values


def apply_transforms(value, arg0, transforms):
    for name, arg in transforms:
        if name == "raw":
            pass
        elif name == "int":
            value = int(_num(value))
        elif name == "bool":
            value = "ON" if _num(value) else "OFF"
        elif name == "float_bits":
            value = float(f"{P.float_bits(_num(value)):.7g}")
        elif name == "double_bits":
            value = float(f"{P.double_bits(_num(value)):.15g}")
        elif name == "scale":
            value = _num(value) * float(arg)
        elif name == "offset":
            value = _num(value) + float(arg)
        elif name == "recip":
            x = _num(value)
            if x == 0:
                return None
            value = float(arg) / x
        elif name == "round":
            value = round(_num(value), int(arg))
        elif name == "neg_if":
            c = _parse_cond(arg, 0)
            if _cond_ok(arg0, c):
                value = -_num(value)
        elif name == "enum":
            m = dict(kv.split("=", 1) for kv in arg.split(","))
            value = m.get(str(value), str(value))
        elif name == "na_le":
            if _num(value) <= float(arg):
                return None
        elif name == "na_ge":
            if _num(value) >= float(arg):
                return None
        elif name == "b64":
            try:
                value = base64.b64decode(str(value), validate=True).decode("utf-8", "replace")
            except (binascii.Error, ValueError):
                return None
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
    return value


def format_state(value) -> str:
    """Text sent to Home Assistant. None -> 'unavailable'."""
    if value is None:
        return "unavailable"
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return f"{value:.10g}"
    return str(value)


def evaluate(t: P.TraceLine, by_key: Dict[str, List[SensorLine]]) -> Dict[str, Optional[object]]:
    """Return {sensor_id: value or None(unavailable)} for one trace line."""
    out: Dict[str, Optional[object]] = {}
    lines = by_key.get(t.key)
    if not lines:
        return out
    valid = t.validity in (None, 1) and t.args and t.args[0] is not None
    arg0 = t.args[0] if t.args else None
    for sl in lines:
        if sl.sensor_id in out and out[sl.sensor_id] is not None:
            continue                  # an earlier line already produced a value
        val = None
        if valid and all(_cond_ok(arg0, c) for c in sl.guard):
            try:
                val = apply_transforms(_get(arg0, sl.path), arg0, sl.transforms)
            except (KeyError, IndexError, TypeError, ValueError):
                val = None
        out[sl.sensor_id] = val
    return out


def run(map_path: str, lines_iter, final: bool = False, out=sys.stdout):
    smap = load_map(map_path)
    by_key: Dict[str, List[SensorLine]] = {}
    for sl in smap:
        by_key.setdefault(sl.key, []).append(sl)
    state: Dict[str, str] = {}
    meta = {sl.sensor_id: sl for sl in smap}
    for t in P.iter_lines(lines_iter):
        for sid, val in evaluate(t, by_key).items():
            s = format_state(val)
            if state.get(sid) != s:
                state[sid] = s
                if not final:
                    u = meta[sid].unit or ""
                    print(f"{t.ts:>9} {sid}={s} {u}".rstrip(), file=out)
    if final:
        for sid in sorted(state):
            u = meta[sid].unit or ""
            print(f"{sid}={state[sid]} {u}".rstrip(), file=out)
    return state


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("map")
    ap.add_argument("capture", nargs="?", help="capture file (default: stdin)")
    ap.add_argument("--final", action="store_true", help="print only the final state")
    a = ap.parse_args(argv)
    if a.capture:
        with open(a.capture, "r", encoding="utf-8", errors="replace", newline="") as fh:
            run(a.map, fh, a.final)
    else:
        run(a.map, sys.stdin, a.final)
    return 0


if __name__ == "__main__":
    sys.exit(main())
