#!/bin/sh
# Host build + tests in the gcc:14 Docker image (for Windows hosts without make/gcc).
# Usage: sh scripts/docker_test.sh [make target...]   (default: test)
set -eu
cd "$(dirname "$0")/.."
IMG=${HOST_IMAGE:-gcc:14}
[ $# -eq 0 ] && set -- test
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd):/src" -w /src "$IMG" \
    sh -c "make -j\"\$(nproc)\" $*"
