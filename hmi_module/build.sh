#!/bin/sh
# Build HamibMenu.jar for the K3346 unit and verify it. Nothing is installed.
#
#   STOCK_JAR=<lsd.jar> [JCL_REF=<jcl.jar>] sh hmi_module/build.sh
#
# STOCK_JAR  jxe2jar (github.com/luka-dev/jxe2jar) conversion of YOUR OWN unit's K3346
#            /ifs/lsd.jxe (58131096 bytes): "python src/jxe2jar.py lsd.jxe lsd.jar". It is
#            Audi/Harman code: keep it outside any repository, never ship or publish it. This
#            repository contains no stock class and no part of it.
# JCL_REF    optional: a complete jclFoundation11 class library jar, used by the audit only as a
#            second reference for java.* classes that lsd.jxe does not contain (the jar is
#            compiled against lsd.jar alone, so every java.* use must already be there).
#
# Steps (JDK 8 in Docker eclipse-temurin:8-jdk, --network none; host Python for the rest):
#   1. javac 1.8 -source 1.2 -target 1.2 -bootclasspath $STOCK_JAR: class version 46, no
#      StackMapTable, and the java.* API is the one in the unit's lsd.jxe, nothing from the JDK;
#   2. javap -v -c -p of every class: version 46, no StackMapTable, no StringBuilder,
#      invokedynamic, boxing valueOf, class literals (ldc class / class$ / Class.forName);
#   3. build/HamibMenu.jar = only de/audi/tghu/car/hmi/Activator.class + local/hamib/hmi/*.class,
#      reproducible (tools/make_jar.py: sorted, stored, fixed timestamps, no manifest);
#   4. tools/linkage_audit.py --j9 --versions 46 against $STOCK_JAR (and $JCL_REF);
#   5. sha256 of the jar and of every entry -> build/HamibMenu.jar.sha256.
# Exit code != 0 if any step fails; the jar is then removed. OUT_DIR overrides build/
# (hmi_module/build/ is git-ignored: the jar is attached to releases, never committed).
#
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$HERE
OUT=${OUT_DIR:-$ROOT/build}
IMG=${JDK8_IMAGE:-eclipse-temurin:8-jdk}
# (python3 may be a non-working Store alias on Windows: test that it really runs)
PY=${PYTHON:-}
if [ -z "$PY" ]; then
    for p in python3 python; do
        if "$p" -c 'import sys' >/dev/null 2>&1; then PY=$p; break; fi
    done
fi
[ -n "$PY" ] || { echo "ERROR: python3 not found (set PYTHON)"; exit 1; }
STOCK_JAR=${STOCK_JAR:?set STOCK_JAR to the jxe2jar conversion of the K3346 lsd.jxe}
JCL_REF=${JCL_REF:-}
[ -f "$STOCK_JAR" ] || { echo "ERROR: STOCK_JAR $STOCK_JAR not found"; exit 1; }
winpath() { cygpath -w "$1" 2>/dev/null || echo "$1"; }

T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$OUT" "$T/stock"
cp -R "$HERE/src" "$T/"
STOCK_DIR=$(cd "$(dirname "$STOCK_JAR")" && pwd)
STOCK_NAME=$(basename "$STOCK_JAR")

echo "== 1-2. compile (JDK 8, -source 1.2 -target 1.2, bootclasspath = K3346 lsd.jar) and javap checks"
MSYS_NO_PATHCONV=1 docker run --rm --network none --entrypoint sh \
    -v "$(winpath "$T"):/w" -v "$(winpath "$STOCK_DIR"):/stock:ro" -e STOCK="/stock/$STOCK_NAME" "$IMG" -c '
set -e
cd /w
find src -name "*.java" | sort > srcs
javac -version 2>&1
mkdir cls
if ! javac -source 1.2 -target 1.2 -nowarn -encoding UTF-8 -bootclasspath "$STOCK" -d cls @srcs > javac.log 2>&1; then
  cat javac.log; echo "ERROR: compile failed"; exit 1
fi
grep -v -E "^warning: \[options\]|^[0-9]+ warnings?$" javac.log || true
bad=""
: > javap.txt
for c in $(cd cls && find . -name "*.class" | sed "s|^\./||" | sort); do
  v=$(javap -v "cls/$c" | sed -n "s/^ *major version: //p")
  out=$(javap -v -c -p "cls/$c")
  printf "%s\n" "$out" >> javap.txt
  echo "  $c: class version $v"
  [ "$v" = 46 ] || bad="$bad\n$c: class version $v, not 46"
  hit=$(printf "%s\n" "$out" | grep -E "StackMapTable|StringBuilder|invokedynamic|InvokeDynamic|MethodHandle|java/lang/(Integer|Boolean|Long|Short|Byte|Character|Float|Double)\.valueOf:\([IZJSBCFD]\)|ldc[_w]* +#[0-9]+ +// class|class\\\$|java/lang/Class\.forName|Signature: #|RuntimeVisibleAnnotations" || true)
  [ -z "$hit" ] || bad="$bad\n$c:\n$hit"
done
if [ -n "$bad" ]; then printf "J9-incompatible classes:%b\n" "$bad"; exit 1; fi
echo "javap: every class is version 46; no StackMapTable / StringBuilder / invokedynamic / boxing valueOf / class literals / generics or annotation attributes"
'

echo "== 3. jar"
rm -f "$OUT/HamibMenu.jar" "$OUT/HamibMenu.jar.sha256"
"$PY" -I "$ROOT/tools/make_jar.py" "$(winpath "$T/cls")" "$(winpath "$T/HamibMenu.jar")" \
    "de/audi/tghu/car/hmi/Activator.class" "local/hamib/hmi/*.class" > "$T/sha256.txt"

echo "== 4. linkage audit + J9 check against $STOCK_NAME${JCL_REF:+ (+ $(basename "$JCL_REF"))}"
set -- "$(winpath "$T/HamibMenu.jar")" "$(winpath "$STOCK_JAR")"
[ -z "$JCL_REF" ] || set -- "$@" "$(winpath "$JCL_REF")" --ref-label "jclFoundation11 reference"
"$PY" -I "$ROOT/tools/linkage_audit.py" "$@" --j9 --versions 46 --report "$(winpath "$OUT/linkage_audit.txt")"

cp "$T/HamibMenu.jar" "$OUT/HamibMenu.jar"
cp "$T/sha256.txt" "$OUT/HamibMenu.jar.sha256"
echo "== 5. $OUT/HamibMenu.jar ($(wc -c < "$OUT/HamibMenu.jar") bytes)"
cat "$OUT/HamibMenu.jar.sha256"
