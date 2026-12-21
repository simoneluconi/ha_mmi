#!/bin/sh
# Copy a DSITracer capture with the VIN removed.
#   sh scripts/mask_capture.sh <capture.txt> <out.txt>
# The payload of updateVINData / updateVIN* is replaced by base64("MASKED").
# tests/e2e.py re-checks every fixture: no java.lang.String may decode to a VIN-like value.
set -eu
[ $# -eq 2 ] || { echo "usage: $0 <capture> <out>" >&2; exit 2; }
sed -E 's/(#updateVIN[A-Za-z]*#[0-9]+\|)[^|]*/\1java.lang.String:TUFTS0VE/' "$1" > "$2"
if grep -Eq '#updateVIN[A-Za-z]*#[0-9]+\|java\.lang\.String:([^T]|T[^U])' "$2"; then
    echo "$0: VIN masking failed for $1" >&2
    rm -f "$2"
    exit 1
fi
