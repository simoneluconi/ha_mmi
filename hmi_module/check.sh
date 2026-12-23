#!/bin/sh
# Offline check of the HMI module (no unit, no network, no stock code: only the stubs):
#   1. compiles src/ against the K3346 stubs (stubs_k3346.py) -> type check of the design;
#   2. checks the bytecode for what the unit's J9 cannot run (StringBuilder, invokedynamic,
#      boxing helpers, class literals);
#   3. runs tests/HamibFilesTest.java (settings.conf writer, status line, off switches, firmware
#      guard and mode decision);
#   4. runs tests/ActivatorSwitchTest.java once per scenario: the real Activator + HaCarUi on the
#      stubs, with /ifs/lsd.jxe, the off files and hmi.conf created in the container -> which
#      bank and factory the Activator gets (stock or ours) and the "start" log line; also with
#      HaCarUi*.class deleted (any Throwable -> stock classes);
#   5. runs tests/local/hamib/hmi/HaCarUiTest.java: the log lines of mode=probe,
#      mode=on with row_style=checkbox (the row, settings.conf toggling, the status
#      text, target selection, no file read / no timer while the row is not shown) and
#      row_style=submenu (the entry row, screen 600068 rebuilt from the stock layout,
#      every other screen id delegated to the stock factory, the page's rows, option toggles,
#      status and message rows, no work while the page is hidden, the fallbacks; 0.5: the text
#      model ids in the screen's view table so the stock builder adds each row's label, the
#      model update reaching the label while shown (stand-in of ModelEventPropagator), the
#      read-back check and its direct-update fallback, the AdBlue list icon removed, the
#      breadcrumb condition 601056 kept, empty message rows hidden, the one read when the entry
#      row is shown, messages.log appearing while the page is open and on reopen);
#   6. 0.6 (popups and position): tests/local/hamib/hmi/HaFeaturesTest.java on the pure classes
#      (HamibFiles + HaMsgWatch, compiled alone: new lines only, the 5 s rate limit with "(+N)",
#      the off cases, the hmi.conf switches popups=off / gps=off, the int -> degrees scale, the
#      location line, the atomic writer, removeOrEmpty), HaFeaturesUi.java inside HaCarUiTest
#      (the stock popup 600298 adapted, the worker's popups, the DSINavigation subscription and
#      its release, the 5 s writer, send_location=0) and a bytecode scan that the DSI listener
#      methods call nothing but HaGps.onPosition / onAsyncException, which call nothing at all
#      (no I/O, no log, no lock but their own).
#   7. 0.7 (focus cursor, in HaCarUiTest): the stock 600068 list has no role-1 child; our page
#      gets one FocusCursorController in role 1, built as in 600003 / 600053 (renderer
#      FocusCursorRendererHigh, kzb 25/25, bounds 0/0/100/100, colours 1/2/4/0), after glass plate
#      and scrollbar; every row focusable, Attivo first; the focus log (full line once per visit,
#      "moved" only on a change, no job while hidden); hmi.conf cursor=off = no cursor; a list that
#      already has a cursor keeps it; the switch scenarios with cursor on / off (hmi.conf).
#   8. 0.8 (extra DSI subscriptions): HaFeaturesTest (hmi.conf extra=off, the value texts of
#      /tmp/hamib_extra); a bytecode scan that the four generated listeners call nothing but
#      HaExtra.on*, which call nothing but HaExtra.cv / none and allocate nothing; HaExtraUi inside
#      HaCarUiTest (the trackers and setNotification(int[]) with the planned attributes only while
#      ignition=1 and the daemon enabled, the listeners without I/O, the file's format, atomic and
#      change-only writer, the log, asyncException, release on ignition off / daemon disabled, the
#      next cycle, the instance filter, extra=off); the switch scenarios extra=off.
#   9. 0.9 (engine sampler): HaFeaturesTest (engine=off, engine_period); HaExtra.onHigh in the
#      bytecode scan of step 8; HaEngineUi inside HaCarUiTest (ATTR 14 only in short windows with
#      the same listener, at most 1500 ms, one per period, the last value of a window, running /
#      stopped thresholds with hysteresis, unknown after 3 empty windows, the prompt write, the
#      view option gate, release on ignition off and asyncException, the page shown,
#      engine_period, engine=off); the switch scenarios engine=off and engine_period.
#  10. 1.0 (host of the page): HamibFilesTest (hmi.conf host=auto|auxheat|adblue|<unknown>);
#      submenuAuxheat inside HaCarUiTest (the default host auxheat: the entry row fires 600153,
#      screen 600140 rebuilt from a stand-in of CarScreenBag2.cAROPTAUXHEATTIMER2MAIN, every other
#      id delegated to the stock factory, 600068 included and untouched; the timer row
#      AuxHeaterProgrammingWidgetController and the disclaimer 600731 removed with their views,
#      the stock cursor kept, breadcrumb 602339 -> 601836, scrollbar and glass plate with the
#      600068 bounds, the rows live while shown; host=adblue and row_style=checkbox leave 600140
#      stock; not buildable / failing change; cursor=off; the log lines name the host); the switch
#      scenarios host=auto / auxheat / adblue / unknown and checkbox + host. The BACK path (CarSMM
#      tables of another bundle) is not modelled by the stubs.
# Runs javac/java in a public JDK image (default eclipse-temurin:21-jdk; any JDK 11+ image
# whose javac accepts --release 8 works, set JDK_IMAGE to use another one), as root (to create
# /ifs and /mnt/ota in the throw-away container) and with --network none. Needs Docker and a
# host Python 3 (for stubs_k3346.py; PYTHON overrides the interpreter).
# This is NOT the build for the car: that is build.sh (JDK 8, class version 46, compiled
# against the user's own jxe2jar conversion of the K3346 lsd.jxe, linkage audit).
#
#   sh hmi_module/check.sh
#   JDK_IMAGE=eclipse-temurin:25-jdk sh hmi_module/check.sh
#
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
IMG=${JDK_IMAGE:-eclipse-temurin:21-jdk}
# (python3 may be a non-working Store alias on Windows: test that it really runs)
PY=${PYTHON:-}
if [ -z "$PY" ]; then
    for p in python3 python; do
        if "$p" -c 'import sys' >/dev/null 2>&1; then PY=$p; break; fi
    done
fi
[ -n "$PY" ] || { echo "ERROR: python3 not found (set PYTHON)"; exit 1; }
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
"$PY" -I "$HERE/stubs_k3346.py" "$T/stubs" >/dev/null
cp -R "$HERE/src" "$HERE/tests" "$T/"
echo "JDK image: $IMG"
MSYS_NO_PATHCONV=1 docker run --rm --network none -u 0 --entrypoint sh \
    -e HOST_IDS="$(id -u):$(id -g)" -v "$(cygpath -w "$T" 2>/dev/null || echo "$T"):/w" "$IMG" -c '
set -e
# the files written as root go back to the caller, so the host can delete the work folder
trap "chown -R \"\$HOST_IDS\" /w 2>/dev/null || true" EXIT
cd /w
java -version 2>&1 | head -1
find src stubs -name "*.java" > srcs
javac --release 8 -nowarn -Xlint:-options -encoding UTF-8 -d cls @srcs
echo "compile: ok ($(find cls -name "*.class" | wc -l) classes incl. stubs)"
bad=""
for c in $(cd cls && find local de/audi/tghu/car/hmi/Activator.class -name "*.class"); do
  out=$(javap -c -p -v "cls/$c" | grep -E "StringBuilder|invokedynamic|InvokeDynamic|java/lang/(Integer|Boolean|Long)\.valueOf|ldc[_w]* +#[0-9]+ +// class" || true)
  [ -z "$out" ] || bad="$bad\n$c:\n$out"
done
if [ -n "$bad" ]; then printf "J9-incompatible bytecode:%b\n" "$bad"; exit 1; fi
echo "bytecode scan: ok (no StringBuilder / invokedynamic / boxing / class literals)"
mkdir tcls
javac --release 8 -nowarn -Xlint:-options -d tcls src/local/hamib/hmi/HamibFiles.java tests/HamibFilesTest.java
java -cp tcls HamibFilesTest
# 0.6 pure logic: compiled with HamibFiles + HaMsgWatch ONLY (proves they need no stock class)
mkdir fcls
javac --release 8 -nowarn -Xlint:-options -encoding UTF-8 -d fcls src/local/hamib/hmi/HamibFiles.java \
    src/local/hamib/hmi/HaMsgWatch.java tests/local/hamib/hmi/HaFeaturesTest.java
java -cp fcls local.hamib.hmi.HaFeaturesTest
# 0.6: the DSI listener does no work on the DSI thread. HaNavListener may only call
# HaGps.onPosition / onAsyncException (and Object.<init>); those two call nothing at all.
javap -c -p -cp cls local.hamib.hmi.HaNavListener > navl.txt
bad=$(grep -E "invoke" navl.txt | grep -v -E "local/hamib/hmi/HaGps\.(onPosition|onAsyncException)|java/lang/Object.\"<init>\"" || true)
[ -z "$bad" ] || { printf "DSI listener calls more than HaGps:\n%s\n" "$bad"; exit 1; }
n=$(grep -c "public void " navl.txt)
javap -c -p -cp cls local.hamib.hmi.HaGps > gps.txt
for m in onPosition onAsyncException; do
  body=$(sed -n "/ static void $m(/,/^\$/p" gps.txt)
  [ -n "$body" ] || { echo "HaGps.$m not found"; exit 1; }
  if printf "%s\n" "$body" | grep -q -E "invoke|new |anewarray"; then
    printf "HaGps.%s calls or allocates on the DSI thread:\n%s\n" "$m" "$body"; exit 1
  fi
done
echo "DSI listener scan: ok ($n methods; only HaGps.onPosition / onAsyncException, which call and allocate nothing)"
# 0.8: the four generated listeners may only call HaExtra.on* (and Object.<init>); the on* methods
# may only call HaExtra.cv / HaExtra.none, and none of them calls anything else or allocates.
total=0
for L in HaVsListener HaEcoListener HaAuxListener HaKombiListener; do
  javap -c -p -cp cls "local.hamib.hmi.$L" > xl.txt
  bad=$(grep -E "invoke" xl.txt | grep -v -E "local/hamib/hmi/HaExtra\.on[A-Za-z]+:|java/lang/Object.\"<init>\"" || true)
  [ -z "$bad" ] || { printf "%s calls more than HaExtra.on*:\n%s\n" "$L" "$bad"; exit 1; }
  total=$((total + $(grep -c "^  public " xl.txt)))
done
javap -c -p -cp cls local.hamib.hmi.HaExtra > extra.txt
for m in onInfoView onScr onMidView onHighView onHigh onBcmeView onBcme onSsView onSs onAuxView onBcView onAsync cv none; do
  body=$(sed -n "/ static void $m(/,/^\$/p" extra.txt)
  [ -n "$body" ] || { echo "HaExtra.$m not found"; exit 1; }
  if printf "%s\n" "$body" | grep -q -E "new |newarray|anewarray|multianewarray"; then
    printf "HaExtra.%s allocates on the DSI thread:\n%s\n" "$m" "$body"; exit 1
  fi
  calls=$(printf "%s\n" "$body" | grep -E "invoke" | grep -v -E "// Method (local/hamib/hmi/HaExtra\.)?(cv|none):" || true)
  case $m in cv|none) calls=$(printf "%s\n" "$body" | grep -E "invoke" || true) ;; esac
  [ -z "$calls" ] || { printf "HaExtra.%s calls on the DSI thread:\n%s\n" "$m" "$calls"; exit 1; }
done
echo "0.8 DSI listener scan: ok ($total methods in 4 generated listeners call only HaExtra.on*; on* call only cv/none; nothing allocates or does I/O)"

mkdir scls
javac --release 8 -nowarn -Xlint:-options -encoding UTF-8 -cp cls -d scls tests/ActivatorSwitchTest.java \
    tests/local/hamib/hmi/HaCarUiTest.java tests/local/hamib/hmi/HaFeaturesUi.java tests/local/hamib/hmi/HaExtraUi.java \
    tests/local/hamib/hmi/HaEngineUi.java
n=0
VM=""
sw() {
  n=$((n + 1))
  java $VM -Dhamib.hmi.log=/tmp/sw.log -cp "$CP" ActivatorSwitchTest "$@"
  rm -f /tmp/sw.log
}
CP=cls:scls
rm -rf /ifs /mnt/ota/app/hamib /fs/sda0
sw stock stock "start, hmi 1.0 (K3346), mode off (firmware guard: /ifs/lsd.jxe -1 bytes, built for 58131096)"
mkdir -p /ifs /mnt/ota/app/hamib /fs/sda0
truncate -s 58131095 /ifs/lsd.jxe
sw stock stock "mode off (firmware guard: /ifs/lsd.jxe 58131095 bytes, built for 58131096)"
printf "mode=on\n" > /mnt/ota/app/hamib/hmi.conf
sw stock stock "mode off (firmware guard: /ifs/lsd.jxe 58131095 bytes, built for 58131096)"
rm /mnt/ota/app/hamib/hmi.conf
truncate -s 58131096 /ifs/lsd.jxe
sw stock ours "start, hmi 1.0 (K3346), mode probe (default, hmi.conf mode=none)"
touch /mnt/ota/app/hamib/hmi_off
printf "mode=on\n" > /mnt/ota/app/hamib/hmi.conf
sw stock stock "mode off (off file /mnt/ota/app/hamib/hmi_off)"
rm /mnt/ota/app/hamib/hmi_off
touch /fs/sda0/hamib_hmi_off
sw stock stock "mode off (off file /fs/sda0/hamib_hmi_off)"
rm /fs/sda0/hamib_hmi_off
printf "mode=off\ntarget_screen=600123\n" > /mnt/ota/app/hamib/hmi.conf
sw stock stock "mode off (hmi.conf)"
printf "mode=probe\n" > /mnt/ota/app/hamib/hmi.conf
sw stock ours "mode probe (hmi.conf)"
printf "mode=on\ntarget_screen=600123\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "mode on (hmi.conf), target_screen 600123, target_drawer -1, row_style checkbox (submenu needs target_screen 600003)"
printf "mode=on\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "mode on (hmi.conf), target_screen 600003, target_drawer -1, row_style submenu, popups on, gps on, extra on, engine on, cursor on, host auxheat (auto): event 600153 -> state 600166 -> screen 600140"
# 1.0: hmi.conf host= (auto / auxheat = the parking-heater timer 2 page, adblue = the 0.4..0.9 host)
printf "mode=on\nhost=auto\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "cursor on, host auxheat (auto): event 600153 -> state 600166 -> screen 600140"
printf "mode=on\nhost=auxheat\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "cursor on, host auxheat (hmi.conf): event 600153 -> state 600166 -> screen 600140"
printf "mode=on\nhost=adblue\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "cursor on, host adblue (hmi.conf): event 600019 -> state 600044 -> screen 600068"
printf "mode=on\nhost=hybrid\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "cursor on, host auxheat (auto, hmi.conf host=hybrid unknown): event 600153 -> state 600166 -> screen 600140"
printf "mode=on\nrow_style=checkbox\nhost=adblue\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "target_screen 600003, target_drawer -1, row_style checkbox, popups on, gps on, extra on, engine on
"
printf "mode=on\ncursor=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups on, gps on, extra on, engine on, cursor off (hmi.conf)"
printf "mode=on\nextra=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups on, gps on, extra off (hmi.conf), engine off (extra off), cursor on"
printf "mode=on\npopups=off\ngps=off\nextra=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups off (hmi.conf), gps off (hmi.conf), extra off (hmi.conf), engine off (extra off), cursor on"
printf "mode=on\nengine=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups on, gps on, extra on, engine off (hmi.conf), cursor on"
printf "mode=on\nengine_period=10\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups on, gps on, extra on, engine on (every 10 s), cursor on"
printf "mode=on\nengine_period=1\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups on, gps on, extra on, engine on, cursor on"
printf "mode=on\npopups=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups off (hmi.conf), gps on"
printf "mode=on\ngps=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style submenu, popups on, gps off (hmi.conf)"
printf "mode=on\nrow_style=checkbox\npopups=off\ngps=off\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "row_style checkbox, popups off (hmi.conf), gps off (hmi.conf)"
printf "mode=on\nrow_style=checkbox\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "mode on (hmi.conf), target_screen 600003, target_drawer -1, row_style checkbox"
printf "mode=on\nrow_style=submenu\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "mode on (hmi.conf), target_screen 600003, target_drawer -1, row_style submenu"
printf "mode=on\ntarget_drawer=600042\n" > /mnt/ota/app/hamib/hmi.conf
sw ours ours "mode on (hmi.conf), target_screen -1, target_drawer 600042, row_style checkbox (submenu needs target_screen 600003)"
printf "mode=off\nrow_style=submenu\n" > /mnt/ota/app/hamib/hmi.conf
sw stock stock "mode off (hmi.conf)"
# any Throwable -> stock: our classes missing (NoClassDefFoundError in the Activator)
mkdir broken && cp -R cls/. broken/ && rm -f broken/local/hamib/hmi/HaCarUi*.class
CP=broken:scls
sw stock stock ""
# ... or only the factory subclass missing (thrown inside HaCarUi.newFactory), probe mode.
# Without verification, like the unit (lsd.sh runs J9 with -noverify: classes resolve lazily);
# the HotSpot verifier would reject all of HaCarUi up front (also stock, but no log line).
mkdir broken2 && cp -R cls/. broken2/ && rm -f "broken2/local/hamib/hmi/HaCarUi\$Factory.class"
printf "mode=probe\n" > /mnt/ota/app/hamib/hmi.conf
CP=broken2:scls
VM="-XX:+UnlockDiagnosticVMOptions -XX:-BytecodeVerificationRemote -XX:-BytecodeVerificationLocal"
sw stock stock "mode probe (hmi.conf)"
VM=""
echo "switch scenarios: $n passed"
java -Dhamib.hmi.log=/tmp/probe.log -cp cls:scls local.hamib.hmi.HaCarUiTest
'
