#!/bin/sh
# Cross-builds hamib for QNX 6.5 armle-v7 (MHI2, Tegra 3) in the Docker image of
# luka-dev/qnx65-armv7-toolchain, GCC 8.5 variant (same image as mmi-wireless-aa):
#   git clone https://github.com/luka-dev/qnx65-armv7-toolchain
#   docker build --platform=linux/amd64 --target env-8.5 -t qnx65-armv7-toolchain:8.5 .
# Usage: sh scripts/build_qnx.sh [static|dynamic]
#   static  (default) out/hamib: static, stripped (embeds QNX libc/libsocket code: not for
#           redistribution, kept for testing)
#   dynamic out/hamib-dyn: stripped, uses the unit's /proc/boot/libc.so.3 and libsocket.so.3
#           (the release binary; contains no QNX libc code, see THIRD_PARTY.md)
# Override the image with QNX_IMAGE=...
set -eu
cd "$(dirname "$0")/.."
IMG=${QNX_IMAGE:-qnx65-armv7-toolchain:8.5}
case "${1:-static}" in
static) GOAL=qnx-binary BIN=out/hamib ;;
dynamic) GOAL=qnx-dyn-binary BIN=out/hamib-dyn ;;
*) echo "usage: $0 [static|dynamic]" >&2; exit 2 ;;
esac
if ! docker image inspect "$IMG" >/dev/null 2>&1; then
    echo "docker image $IMG not found; build it first (see the comment at the top of $0)" >&2
    exit 1
fi
# Git Bash on Windows would rewrite the container paths below.
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd):/src" -w /src "$IMG" \
    sh -c "make -j\"\$(nproc)\" TARGET=qnx CROSS=arm-unknown-nto-qnx6.5.0eabi- $GOAL &&
           arm-unknown-nto-qnx6.5.0eabi-readelf -h -l -d $BIN |
               grep -E 'Machine|Flags|Type:|interpreter|NEEDED' ;
           ls -l $BIN"
