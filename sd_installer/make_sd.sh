#!/bin/sh
# Assemble the SD card folder and zip from the repository:
#   sh sd_installer/make_sd.sh [--static] [--hmi-jar path/to/HamibMenu.jar | --no-hmi] [path/to/hamib]
# Binary: the argument, else daemon/out/hamib-dyn (`make qnx-dynamic` in daemon/: linked
# against the unit's libc.so.3/libsocket.so.3, no QNX code inside; the one for releases), or
# with --static daemon/out/hamib (`make qnx`: embeds QNX libc code, for own use only).
# HMI module: --hmi-jar, else hmi_module/build/HamibMenu.jar (hmi_module/build.sh; it needs
# your own converted lsd.jar, see hmi_module/README.md), or a release's HamibMenu.jar.
# --no-hmi makes a card without the module (install then skips it). Paths are relative to
# the repository root.
# Output: dist/hamib, dist/HamibMenu.jar, dist/sd_installer/ (unzip-ready card layout),
# dist/sd_installer.zip. Never copies a hamib.conf (the user creates it on the card from
# hamib.conf.example). The built jar is never committed: releases attach it.
set -eu
cd "$(dirname "$0")/.."
BIN=
STATIC=0
HMI_JAR=hmi_module/build/HamibMenu.jar
NO_HMI=0
while [ $# -gt 0 ]; do
    case $1 in
        --static) STATIC=1 ;;
        --hmi-jar) [ $# -ge 2 ] || { echo "--hmi-jar needs a path" >&2; exit 2; }; shift; HMI_JAR=$1 ;;
        --no-hmi) NO_HMI=1 ;;
        -*) echo "unknown option $1" >&2; exit 2 ;;
        *) BIN=$1 ;;
    esac
    shift
done
HOW="make qnx-dynamic"
DEF_BIN=daemon/out/hamib-dyn
if [ "$STATIC" = 1 ]; then
    DEF_BIN=daemon/out/hamib
    HOW="make qnx"
    echo "note: static binary (contains QNX libc code): do not publish it" >&2
fi
BIN=${BIN:-$DEF_BIN}
[ -s "$BIN" ] || { echo "binary $BIN not found: build it first (cd daemon && $HOW)" >&2; exit 1; }
if [ "$NO_HMI" = 0 ] && [ ! -s "$HMI_JAR" ]; then
    echo "HMI module $HMI_JAR not found: build it (sh hmi_module/build.sh), pass --hmi-jar" >&2
    echo "with a release's HamibMenu.jar, or --no-hmi for a card without the module" >&2
    exit 1
fi
# A QNX ARM binary starts with the ELF magic; refuse a host build by mistake.
if command -v od >/dev/null 2>&1; then
    m=$(od -A n -t x1 -N 20 "$BIN" | tr -d ' \n')
    case $m in
        7f454c46010101*2800) ;;    # ELF, 32-bit, little endian, ..., e_machine 0x28 = ARM
        7f454c46*) echo "warning: $BIN is an ELF but not 32-bit ARM; is it a host build?" >&2 ;;
        *) echo "$BIN is not an ELF binary" >&2; exit 1 ;;
    esac
fi

# (python3 may be a non-working Store alias on Windows: test that it really runs)
PY=
for p in python3 python; do
    if "$p" -c 'import zipfile' >/dev/null 2>&1; then PY=$p; break; fi
done
[ -n "$PY" ] || { echo "python3 is needed to check the jar and write the zip" >&2; exit 1; }

# The module jar holds exactly the replaced Activator and our own classes (hmi_module/build.sh).
if [ "$NO_HMI" = 0 ]; then
    "$PY" - "$HMI_JAR" <<'EOF' || exit 1
import sys, zipfile
p = sys.argv[1]
try:
    names = zipfile.ZipFile(p).namelist()
except Exception as e:
    sys.exit("%s is not a jar: %s" % (p, e))
need = {"de/audi/tghu/car/hmi/Activator.class", "local/hamib/hmi/HaCarUi.class"}
other = [n for n in names if n != "de/audi/tghu/car/hmi/Activator.class" and not n.startswith("local/hamib/hmi/")]
if not need.issubset(names) or other:
    sys.exit("%s is not a HamibMenu.jar from hmi_module/build.sh (missing %s, unexpected %s)"
             % (p, sorted(need - set(names)), other[:5]))
print("HMI module: %s, %d classes" % (p, len(names)))
EOF
fi

OUT=dist/sd_installer
rm -rf "$OUT" dist/sd_installer.zip dist/HamibMenu.jar
mkdir -p "$OUT/mod" "$OUT/ha_mmi/scripts" "$OUT/hamib"
cp sd_installer/README.txt "$OUT/"
cp sd_installer/mod/command.sh sd_installer/mod/custom.sh "$OUT/mod/"
cp sd_installer/ha_mmi/action.txt sd_installer/ha_mmi/usb_eth_ids.txt "$OUT/ha_mmi/"
cp sd_installer/ha_mmi/scripts/main.sh sd_installer/ha_mmi/scripts/lib.sh \
   sd_installer/ha_mmi/scripts/extras.sh "$OUT/ha_mmi/scripts/"
cp sd_installer/hamib/hamib.conf.example "$OUT/hamib/"
cp daemon/deploy/start.sh daemon/conf/ha_sensors.map "$OUT/hamib/"
cp "$BIN" "$OUT/hamib/hamib"
[ "$BIN" = dist/hamib ] || cp "$BIN" dist/hamib
if [ "$NO_HMI" = 0 ]; then
    cp "$HMI_JAR" "$OUT/hamib/HamibMenu.jar"
    cp "$HMI_JAR" dist/HamibMenu.jar
    command -v cksum >/dev/null 2>&1 && echo "HamibMenu.jar cksum (as the status action shows it): $(cksum < dist/HamibMenu.jar)"
else
    echo "note: card without the HMI module (--no-hmi)"
fi
chmod 755 "$OUT/mod/"*.sh "$OUT/ha_mmi/scripts/"*.sh "$OUT/hamib/hamib" "$OUT/hamib/start.sh"

# The unit's ksh needs LF line endings.
for f in "$OUT/mod/"*.sh "$OUT/ha_mmi/scripts/"*.sh "$OUT/hamib/start.sh" "$OUT/hamib/ha_sensors.map"; do
    if grep -q "$(printf '\r')" "$f"; then echo "$f has CR line endings" >&2; exit 1; fi
done

"$PY" - "$OUT" dist/sd_installer.zip <<'EOF'
import os, sys, zipfile
src, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk(src):
        dirs.sort()
        for name in sorted(files):
            p = os.path.join(root, name)
            arc = os.path.relpath(p, src).replace(os.sep, "/")
            zi = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
            zi.external_attr = (0o755 if arc.endswith((".sh", "hamib/hamib")) else 0o644) << 16
            zi.compress_type = zipfile.ZIP_DEFLATED
            with open(p, "rb") as fh:
                z.writestr(zi, fh.read())
print("wrote", dst)
EOF
echo "card folder: $OUT"
ls -l dist
