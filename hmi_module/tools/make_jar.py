#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a reproducible jar (zip) from a directory of .class files.

    python3 -I make_jar.py CLASSES_DIR OUT.jar PATTERN [PATTERN ...]

Only files whose path (relative, with "/") matches one of the fnmatch PATTERNs go in, and every
.class file in CLASSES_DIR must match one: anything else is an error, so the jar holds exactly
what the build means it to. No manifest, no directory entries, entries sorted by name, stored
(not compressed), every timestamp 1980-01-01 00:00, fixed permissions: the same classes give
the same bytes on any machine. Prints "<sha256>  <entry>" for each entry, then the jar's.
"""
import fnmatch
import hashlib
import os
import sys
import zipfile


def main(argv):
    if len(argv) < 4:
        print(__doc__)
        return 2
    src, out, patterns = argv[1], argv[2], argv[3:]
    files = []
    for base, _dirs, names in os.walk(src):
        for n in names:
            rel = os.path.relpath(os.path.join(base, n), src).replace(os.sep, "/")
            files.append(rel)
    files.sort()
    keep, stray = [], []
    for rel in files:
        if any(fnmatch.fnmatchcase(rel, p) for p in patterns):
            keep.append(rel)
        else:
            stray.append(rel)
    if stray:
        print("ERROR: files outside the jar's patterns: %s" % ", ".join(stray))
        return 1
    if not keep:
        print("ERROR: nothing to put in the jar")
        return 1
    tmp = out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for rel in keep:
            zi = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED
            zi.external_attr = 0o644 << 16
            zi.create_system = 3
            with open(os.path.join(src, rel), "rb") as fh:
                z.writestr(zi, fh.read())
    os.replace(tmp, out)
    for rel in keep:
        with open(os.path.join(src, rel), "rb") as fh:
            print("%s  %s" % (hashlib.sha256(fh.read()).hexdigest(), rel))
    with open(out, "rb") as fh:
        print("%s  %s" % (hashlib.sha256(fh.read()).hexdigest(), os.path.basename(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
