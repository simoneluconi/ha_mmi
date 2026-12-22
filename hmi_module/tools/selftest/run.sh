#!/bin/sh
# Self-test of tools/linkage_audit.py: classes compiled against deliberately wrong stubs
# (selftest/stubs) with a modern target must be rejected by the audit against the real K3346 jar,
# one error per kind. Proves that "0 errors" on HamibMenu.jar means something.
#
#   STOCK_JAR=<jxe2jar conversion of the K3346 lsd.jxe> sh hmi_module/tools/selftest/run.sh
#
# JDK 8 in Docker (eclipse-temurin:8-jdk, --network none), host Python for the audit.
#
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
TOOLS=$(cd "$HERE/.." && pwd)
IMG=${JDK8_IMAGE:-eclipse-temurin:8-jdk}
PY=${PYTHON:-}
if [ -z "$PY" ]; then
    for p in python3 python; do
        if "$p" -c 'import sys' >/dev/null 2>&1; then PY=$p; break; fi
    done
fi
[ -n "$PY" ] || { echo "ERROR: python3 not found (set PYTHON)"; exit 1; }
STOCK_JAR=${STOCK_JAR:?set STOCK_JAR to the jxe2jar conversion of the K3346 lsd.jxe}
winpath() { cygpath -w "$1" 2>/dev/null || echo "$1"; }
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
cp "$HERE/stubs/Stubs.java" "$HERE/src/Bad.java" "$T/"

MSYS_NO_PATHCONV=1 docker run --rm --network none --entrypoint sh -v "$(winpath "$T"):/w" "$IMG" -c '
set -e
cd /w
split() { awk -v d="$2" "/^\/\/@ /{f=d\"/\"\$2; c=f; sub(/\/[^\/]*$/,\"\",c); system(\"mkdir -p \" c); next} f{print > f}" "$1"; }
split Stubs.java stubs
split Bad.java src
find stubs src -name "*.java" > srcs
mkdir cls out
javac -nowarn -d cls @srcs
cd cls && cp -R --parents de/audi/tghu/car/hmi/Activator.class selftest ../out/
'
"$PY" -I "$TOOLS/make_jar.py" "$(winpath "$T/out")" "$(winpath "$T/bad.jar")" \
    "de/audi/tghu/car/hmi/Activator.class" "selftest/*.class" > /dev/null
set +e
"$PY" -I "$TOOLS/linkage_audit.py" "$(winpath "$T/bad.jar")" "$(winpath "$STOCK_JAR")" --j9 --versions 46 \
    --no-stock-callers > "$T/audit.txt"
rc=$?
set -e
cat "$T/audit.txt"
fail=0
[ "$rc" = 1 ] || { echo "SELFTEST FAIL: audit exit code $rc, want 1"; fail=1; }
for want in \
    "ERROR REPLACED de/audi/tghu/car/hmi/Activator method public getConditionBank" \
    "implements de/audi/atip/hmi/HMIBundle but is not public" \
    "WARNING REPLACED de/audi/tghu/car/hmi/Activator: private field dropped" \
    "ERROR OVERRIDE selftest/Bad.setLanguage" \
    "ERROR MISSING selftest/Bad.createScreen(II)Lde/audi/atip/hmi/view/Screen; --invokevirtual--> selftest/Bad.hamibNoSuchMethod" \
    "ERROR STATIC invokestatic" \
    "ERROR ACCESS de/audi/atip/hmi/view/AbstractScreenFactory.getFramework" \
    "class version 52" \
    "StackMapTable attribute" \
    "uses java/lang/StringBuilder" \
    "boxing java/lang/Integer.valueOf(I)" \
    "(class literal)"; do
  if grep -qF "$want" "$T/audit.txt"; then
    echo "selftest ok: $want"
  else
    echo "SELFTEST FAIL: not reported: $want"; fail=1
  fi
done
[ "$fail" = 0 ] && echo "linkage_audit selftest: all expected errors reported"
exit "$fail"
