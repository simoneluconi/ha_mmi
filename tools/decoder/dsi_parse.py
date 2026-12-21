#!/usr/bin/env python3
"""Parser for the MHI2 DSITracer telnet output (Audi/VW MIB2 high, HMI side).

One trace line looks like::

    27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#140401|{org.dsi.ifc.carkombi.BCTankLevel:1:60}|int:1

    <n>#<interface>#<method>#<ms>|<arg1>|<arg2>...

Argument grammar (as observed on firmware P3241/K3346)::

    arg      := '$'                         -> None (value not available / null)
              | type ':' value              -> Scalar   (int:5, boolean:1, byte:0,
                                                         java.lang.String:<base64>)
              | '{' body '}'                -> Struct or Array
    body     := classname (':' item)*       -> Struct (fields in Java declaration order)
              | elemtype '[]' (':' item)*   -> Array
    item     := '{' body '}' | '$' | bare   (bare = untyped token, normally an integer)

Inside structs the fields are printed without type: Java ``float`` fields appear
as their IEEE-754 int bits, ``double`` fields as their long bits, ``boolean`` as
0/1. Strings are base64 encoded (that is how ``java.lang.String:`` values look).

Standard library only. Python 3.8+.
"""
from __future__ import annotations

import base64
import binascii
import struct
import sys
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Union

__all__ = [
    "ParseError", "Scalar", "Struct", "Array", "TraceLine",
    "parse_value", "parse_args", "parse_line", "iter_file", "iter_lines",
    "resolve_path", "leaf_value", "float_bits", "double_bits", "format_value",
    "mask_line", "SENSITIVE_METHODS",
]

# Methods whose payload must never be printed / stored (VIN, ...).
SENSITIVE_METHODS = frozenset({"updateVINData", "updateVIN", "updateVehicleIdentificationNumber"})


class ParseError(ValueError):
    """Raised for a malformed line or argument."""


@dataclass
class Scalar:
    """A typed top-level value such as ``int:5``.

    ``value`` is an int for numeric/boolean types, the decoded text for
    java.lang.String (``raw`` keeps the base64), else the raw text.
    """
    type: str
    value: object
    raw: str = ""


@dataclass
class Struct:
    cls: str                      # fully qualified class name
    fields: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.cls.rsplit(".", 1)[-1]


@dataclass
class Array:
    elem_type: str                # e.g. "int" or "org.dsi.ifc.x.Foo"
    items: list = field(default_factory=list)


Value = Union[None, Scalar, Struct, Array, int, float, str]


@dataclass
class TraceLine:
    n: int                        # first column (tracer channel / proxy instance id)
    interface: str                # fully qualified, e.g. org.dsi.ifc.carkombi.DSICarKombiListener
    method: str
    ts: int                       # milliseconds (HMI uptime clock)
    args: List[Value]
    raw: str = ""

    @property
    def iface_short(self) -> str:
        """Interface without package, e.g. ``DSICarKombiListener``."""
        return self.interface.rsplit(".", 1)[-1]

    @property
    def key(self) -> str:
        """``<interface-short>#<method>`` - the key used by ha_sensors.map."""
        return f"{self.iface_short}#{self.method}"

    @property
    def is_update(self) -> bool:
        return self.method.startswith("update")

    @property
    def validity(self) -> Optional[int]:
        """Trailing ``int:<n>`` of an update (1 = valid, 2 = not available), else None."""
        if self.is_update and len(self.args) >= 2 and isinstance(self.args[-1], Scalar) \
                and self.args[-1].type == "int":
            return self.args[-1].value
        return None


# --------------------------------------------------------------------------- values

def _bare(tok: str) -> Union[int, float, str, None]:
    if tok == "$":
        return None
    try:
        return int(tok)
    except ValueError:
        pass
    try:
        return float(tok)
    except ValueError:
        return tok


_INT_TYPES = {"int", "long", "short", "byte", "char", "boolean"}


def _typed(text: str) -> Scalar:
    if ":" not in text:
        raise ParseError(f"expected type:value, got {text[:60]!r}")
    typ, val = text.split(":", 1)
    if typ in _INT_TYPES:
        try:
            return Scalar(typ, int(val), val)
        except ValueError as exc:
            raise ParseError(f"bad {typ} value {val[:40]!r}") from exc
    if typ in ("float", "double"):
        try:
            return Scalar(typ, float(val), val)
        except ValueError as exc:
            raise ParseError(f"bad {typ} value {val[:40]!r}") from exc
    if typ == "java.lang.String":
        try:
            dec = base64.b64decode(val, validate=True).decode("utf-8", "replace")
        except (binascii.Error, ValueError):
            dec = val            # not base64: keep as is
        return Scalar(typ, dec, val)
    return Scalar(typ, _bare(val), val)


class _Reader:
    __slots__ = ("s", "i")

    def __init__(self, s: str):
        self.s = s
        self.i = 0

    def peek(self) -> str:
        return self.s[self.i] if self.i < len(self.s) else ""

    def token(self) -> str:
        """Read up to the next ':' or '}' (not consumed)."""
        s, i = self.s, self.i
        j = i
        n = len(s)
        while j < n and s[j] not in ":}{":
            j += 1
        self.i = j
        return s[i:j]

    def block(self) -> Union[Struct, Array]:
        if self.peek() != "{":
            raise ParseError(f"expected '{{' at {self.i}")
        self.i += 1
        head = self.token()
        if not head:
            raise ParseError(f"empty type name at {self.i}")
        items: list = []
        while True:
            c = self.peek()
            if c == "}":
                self.i += 1
                break
            if c != ":":
                raise ParseError(f"expected ':' or '}}' at {self.i}, got {c!r}")
            self.i += 1
            if self.peek() == "{":
                items.append(self.block())
            else:
                items.append(_bare(self.token()))
        if head.endswith("[]"):
            return Array(head[:-2], items)
        return Struct(head, items)


def parse_value(text: str) -> Value:
    """Parse one argument (the text between two '|')."""
    text = text.strip()
    if text == "$":
        return None
    if text.startswith("{"):
        r = _Reader(text)
        v = r.block()
        if r.i != len(text):
            raise ParseError(f"trailing data after block: {text[r.i:r.i + 40]!r}")
        return v
    return _typed(text)


def _split_top(s: str) -> List[str]:
    """Split on '|' at brace depth 0."""
    out, depth, start = [], 0, 0
    for i, c in enumerate(s):
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                raise ParseError("unbalanced '}'")
        elif c == "|" and depth == 0:
            out.append(s[start:i])
            start = i + 1
    if depth != 0:
        raise ParseError("unbalanced '{' (truncated line?)")
    out.append(s[start:])
    return out


def parse_args(text: str) -> List[Value]:
    if text == "":
        return []
    return [parse_value(p) for p in _split_top(text)]


def parse_line(line: str) -> Optional[TraceLine]:
    """Parse one trace line. Returns None for non-trace lines (banner, empty).

    Raises ParseError for a line that looks like a trace line but is malformed.
    """
    line = line.rstrip("\r\n")
    if not line or "#" not in line:
        return None
    head, sep, rest = line.partition("|")
    parts = head.split("#")
    if len(parts) != 4 or not parts[0].isdigit():
        return None
    n_s, iface, method, ts_s = parts
    if not ts_s.isdigit() or not iface or not method:
        raise ParseError(f"bad header {head[:80]!r}")
    args = parse_args(rest) if sep else []
    return TraceLine(int(n_s), iface, method, int(ts_s), args, line)


def iter_lines(lines, strict: bool = False) -> Iterator[TraceLine]:
    """Yield TraceLine objects; malformed lines are skipped unless strict."""
    for ln in lines:
        try:
            t = parse_line(ln)
        except ParseError:
            if strict:
                raise
            continue
        if t is not None:
            yield t


def iter_file(path: str, strict: bool = False) -> Iterator[TraceLine]:
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        yield from iter_lines(fh, strict=strict)


# --------------------------------------------------------------------------- helpers

def resolve_path(value: Value, path: str) -> Value:
    """Follow a dot separated index path (``"0.1"``) into Struct/Array values.

    ``""`` or ``"-"`` returns the value itself. Raises KeyError when the path
    does not exist (wrong shape or value not available).
    """
    if path in ("", "-"):
        return value
    cur = value
    for part in path.split("."):
        idx = int(part)
        if isinstance(cur, Struct):
            seq = cur.fields
        elif isinstance(cur, Array):
            seq = cur.items
        else:
            raise KeyError(path)
        if not 0 <= idx < len(seq):
            raise KeyError(path)
        cur = seq[idx]
    return cur


def leaf_value(v: Value):
    """Unwrap a Scalar to its python value; other values unchanged."""
    return v.value if isinstance(v, Scalar) else v


def float_bits(i: int) -> float:
    """Java Float.intBitsToFloat."""
    return struct.unpack("<f", struct.pack("<I", int(i) & 0xFFFFFFFF))[0]


def double_bits(i: int) -> float:
    """Java Double.longBitsToDouble."""
    return struct.unpack("<d", struct.pack("<Q", int(i) & 0xFFFFFFFFFFFFFFFF))[0]


def format_value(v: Value, full: bool = False) -> str:
    """Text form in trace syntax. Short class names unless ``full`` (then the
    output is identical to the traced text, which the tests check)."""
    if v is None:
        return "$"
    if isinstance(v, Scalar):
        return f"{v.type}:{v.raw if v.raw else v.value}"
    if isinstance(v, Struct):
        inner = ":".join(format_value(f, full) for f in v.fields)
        return "{" + (v.cls if full else v.name) + (":" + inner if v.fields else "") + "}"
    if isinstance(v, Array):
        inner = ":".join(format_value(f, full) for f in v.items)
        et = v.elem_type if full else v.elem_type.rsplit(".", 1)[-1]
        return "{" + et + "[]" + (":" + inner if v.items else "") + "}"
    return str(v)


def mask_line(t: TraceLine) -> TraceLine:
    """Return a copy with the payload of sensitive methods (VIN) replaced."""
    if t.method not in SENSITIVE_METHODS:
        return t
    masked = []
    for a in t.args[:-1] if len(t.args) > 1 else t.args:
        masked.append(Scalar("masked", "<masked>", "<masked>"))
    if len(t.args) > 1:
        masked.append(t.args[-1])
    head = t.raw.split("|", 1)[0]
    raw = head + "|" + "|".join(format_value(a) for a in masked)
    return TraceLine(t.n, t.interface, t.method, t.ts, masked, raw)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Pretty-print a DSITracer capture (VIN masked).")
    ap.add_argument("capture")
    ap.add_argument("--updates", action="store_true", help="only update* lines")
    ap.add_argument("--grep", help="substring filter on interface#method")
    a = ap.parse_args(argv)
    bad = 0
    with open(a.capture, "r", encoding="utf-8", errors="replace", newline="") as fh:
        for ln in fh:
            try:
                t = parse_line(ln)
            except ParseError as exc:
                bad += 1
                print(f"!! {exc}", file=sys.stderr)
                continue
            if t is None:
                continue
            t = mask_line(t)
            if a.updates and not t.is_update:
                continue
            if a.grep and a.grep not in t.key:
                continue
            print(f"{t.ts:>9} {t.n:>3} {t.key} " + " | ".join(format_value(x) for x in t.args))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
