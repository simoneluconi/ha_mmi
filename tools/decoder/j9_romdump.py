#!/usr/bin/env python3
"""Dump field layouts, constants and interface methods of classes in an IBM J9
``rom.classes`` image (the inside of the MHI2 ``lsd.jxe``). Standard library only.

This is how the DSI field names and enum values in README.md were obtained: the
DSITracer prints struct fields in Java declaration order, which is the order of
the ROM fields.

    python -I j9_romdump.py <lsd.jxe|rom.classes> org/dsi/ifc/carkombi/ [more prefixes]

Output per class: ``== name extends super``, then ``[static] <sig> <name> [= const]``,
and for interfaces whose name starts with DSI or ends in Listener, ``method name(sig)``.
Layout notes follow J9 ROM class format (self-relative pointers, J9UTF8 strings).
"""
import struct
import sys
import zipfile


def load(path):
    with open(path, "rb") as fh:
        head = fh.read(4)
    if head == b"PK\x03\x04":
        with zipfile.ZipFile(path) as z:
            return z.read("rom.classes")
    with open(path, "rb") as fh:
        return fh.read()


class Rom:
    def __init__(self, data):
        self.d = data

    def u32(self, p):
        return struct.unpack_from("<I", self.d, p)[0]

    def i32(self, p):
        return struct.unpack_from("<i", self.d, p)[0]

    def srp(self, p):
        return p + self.i32(p)

    def utf8(self, p, depth=0):
        n = struct.unpack_from("<H", self.d, p)[0]
        b = self.d[p + 2:p + 2 + n]
        if n and all(32 <= c < 127 for c in b):
            return b.decode("ascii")
        if depth < 3:                       # SRP table fallback
            q = p
            for _ in range(8):
                r = self.i32(q)
                if r == 0:
                    break
                t = q + r
                if 0 <= t < len(self.d):
                    try:
                        s = self.utf8(t, depth + 1)
                        if s:
                            return s
                    except struct.error:
                        pass
                q += 8
        return ""

    def classes(self):
        count, toc = self.u32(12), self.srp(20)
        out = {}
        for k in range(count):
            e = toc + 8 * k
            out[self.utf8(self.srp(e))] = self.srp(e + 4)
        return out

    def fields(self, c):
        fc, p = self.u32(c + 36), self.srp(c + 40)
        for _ in range(fc):
            name, sig, fl = self.utf8(self.srp(p)), self.utf8(self.srp(p + 4)), self.u32(p + 8)
            p += 12
            cv = None
            if fl & 0x400000:
                cv = self.u32(p)
                p += 4
                if fl & 0x40000:
                    cv |= self.u32(p) << 32
                    p += 4
            if fl & 0x40000000:
                p += 4
            if cv is not None and sig in ("I", "B", "S"):
                cv = struct.unpack("<i", struct.pack("<I", cv & 0xFFFFFFFF))[0]
            yield bool(fl & 0x8), sig, name, cv

    def methods(self, c):
        mc, mp = self.u32(c + 28), self.srp(c + 32)
        for _ in range(mc):
            name, sig, mod = self.utf8(self.srp(mp)), self.utf8(self.srp(mp + 4)), self.u32(mp + 8)
            if mod & 0x100:                 # native: different layout, stop
                return
            q = mp + 20 + struct.unpack_from("<H", self.d, mp + 14)[0] * 4
            if mod & 0x02000000:
                q += 4
            q = (q + 3) & ~3
            if mod & 0x20000:
                cc, tc = struct.unpack_from("<HH", self.d, q)
                q += 4 + 16 * cc + 4 * tc
            if mod & 0x00400000:
                q += 4
            yield name, sig
            mp = q


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    rom = Rom(load(argv[1]))
    cls = rom.classes()
    for name in sorted(cls):
        if not any(name.startswith(p) for p in argv[2:]):
            continue
        c = cls[name]
        print(f"== {name} extends {rom.utf8(rom.srp(c + 12))}")
        for static, sig, fname, cv in rom.fields(c):
            print(f"   {'static ' if static else ''}{sig} {fname}" + (f" = {cv}" if cv is not None else ""))
        short = name.rsplit("/", 1)[-1]
        if short.startswith("DSI") or short.endswith("Listener"):
            for mname, msig in rom.methods(c):
                print(f"   method {mname}{msig}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
