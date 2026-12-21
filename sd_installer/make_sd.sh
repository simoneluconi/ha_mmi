#!/bin/sh
# Assemble the SD card folder and zip from the repository:
#   sh sd_installer/make_sd.sh [--static] [path/to/hamib]
# Binary: the argument, else daemon/out/hamib-dyn (`make qnx-dynamic` in daemon/: linked
# against the unit's libc.so.3/libsocket.so.3, no QNX code inside; the one for releases), or
# with --static daemon/out/hamib (`make qnx`: embeds QNX libc code, for own use only).
# Output: dist/hamib, dist/sd_installer/ (unzip-ready card layout), dist/sd_installer.zip.
# Never copies a hamib.conf (the user creates it on the card from hamib.conf.example).
set -eu
cd "$(dirname "$0")/.."
BIN=daemon/out/hamib-dyn
HOW="make qnx-dynamic"
if [ "${1:-}" = "--static" ]; then
    BIN=daemon/out/hamib
    HOW="make qnx"
    shift
    echo "note: static binary (contains QNX libc code): do not publish it" >&2
fi
BIN=${1:-$BIN}
[ -s "$BIN" ] || { echo "binary $BIN not found: build it first (cd daemon && $HOW)" >&2; exit 1; }
# A QNX ARM binary starts with the ELF magic; refuse a host build by mistake.
if command -v od >/dev/null 2>&1; then
    m=$(od -A n -t x1 -N 20 "$BIN" | tr -d ' \n')
    case $m in
        7f454c46010101*2800) ;;    # ELF, 32-bit, little endian, ..., e_machine 0x28 = ARM
        7f454c46*) echo "warning: $BIN is an ELF but not 32-bit ARM; is it a host build?" >&2 ;;
        *) echo "$BIN is not an ELF binary" >&2; exit 1 ;;
    esac
fi

OUT=dist/sd_installer
rm -rf "$OUT" dist/sd_installer.zip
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
chmod 755 "$OUT/mod/"*.sh "$OUT/ha_mmi/scripts/"*.sh "$OUT/hamib/hamib" "$OUT/hamib/start.sh"

# The unit's ksh needs LF line endings.
for f in "$OUT/mod/"*.sh "$OUT/ha_mmi/scripts/"*.sh "$OUT/hamib/start.sh" "$OUT/hamib/ha_sensors.map"; do
    if grep -q "$(printf '\r')" "$f"; then echo "$f has CR line endings" >&2; exit 1; fi
done

# (python3 may be a non-working Store alias on Windows: test that it really runs)
PY=
for p in python3 python; do
    if "$p" -c 'import zipfile' >/dev/null 2>&1; then PY=$p; break; fi
done
[ -n "$PY" ] || { echo "python3 is needed to write the zip" >&2; exit 1; }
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
