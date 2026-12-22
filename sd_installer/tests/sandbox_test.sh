#!/bin/sh
# Runs the SD installer against a sandbox copy of the head unit's file tree.
#
#   sh sd_installer/tests/sandbox_test.sh [shell]        (default shell: mksh, ksh, else bash)
#
# By default the unit files are synthetic stand-ins written by this script (no Audi files are
# shipped in this repository). To test against copies of your own unit's files, point these
# variables at them (they are copied into the sandbox, never modified):
#   UNIT_LSD_SH       lsd.sh as found on the unit (before hamib)
#   UNIT_LSD_SH_REF   optional: the same lsd.sh with the hamib line added by hand
#   UNIT_TRACE_ORIG   traceConfig.properties as shipped
#   UNIT_TRACE_REF    optional: the same file edited by hand for hamib (expected result)
#   UNIT_USBL_MAIN    usblauncher.lua      UNIT_USBL_OTG  usblauncher_otg.lua
#   UNIT_USBL_REF     optional: usblauncher.lua patched by hand with the 0b95:772b rule
# Needs: a POSIX shell, awk, sed, grep, cksum. Exit status = number of failed checks.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
SH=${1:-}
if [ -z "$SH" ]; then
    for s in mksh ksh bash; do command -v $s >/dev/null 2>&1 && { SH=$(command -v $s); break; }; done
fi
SB=$(mktemp -d "${TMPDIR:-/tmp}/ha_mmi_sb.XXXXXX")
# (busybox ash is not usable here: it runs its own mount/... applets instead of the shims)
case $SH in */*) ;; *) SH=$(command -v "$SH") ;; esac
[ -x "$SH" ] || { echo "shell not found" >&2; exit 99; }
SYNTAX_SH=$SH
case $SH in */dash|*/ash) for s in mksh ksh bash; do command -v $s >/dev/null 2>&1 && { SYNTAX_SH=$(command -v $s); break; }; done ;; esac

U=$SB/unit
C=$SB/card
SHIMS=$SB/shims
PASS=0
FAILN=0
ok() { PASS=$((PASS + 1)); echo "  ok   $1"; }
bad() { FAILN=$((FAILN + 1)); echo "  FAIL $1"; }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }
same() { cmp -s "$1" "$2"; }

echo "shell: $SH (ksh -n shim: $SYNTAX_SH), sandbox: $SB"

# ------------------------------------------------------------------ shims for QNX tools
mkdir -p "$SHIMS"
for t in mount sloginfo usb ifconfig netstat; do
    printf '#!/bin/sh\necho "[shim] %s $*" >> "%s/shim.log"\nexit 0\n' "$t" "$SB" > "$SHIMS/$t"
done
# a "running hamib" is simulated by the file fake_running: pidin lists it, slay ends it
printf '#!/bin/sh\n[ -f "%s/fake_running" ] && echo " 4711 ./hamib -c /mnt/ota/app/hamib/hamib.conf"\nexit 0\n' "$SB" > "$SHIMS/pidin"
printf '#!/bin/sh\n[ -f "%s/fake_running" ] || exit 1\nrm -f "%s/fake_running"\nexit 0\n' "$SB" "$SB" > "$SHIMS/slay"
printf '#!/bin/sh\necho "[shim] on $*" >> "%s/shim.log"; exit 1\n' "$SB" > "$SHIMS/on"
printf '#!/bin/sh\n[ "$1" = -n ] && shift\nexec "%s" -n "$@"\n' "$SYNTAX_SH" > "$SHIMS/ksh"
# SANDBOX_TOOLS=busybox: use busybox awk/sed/grep, closer to a small embedded userland.
for t in sed grep; do
    if [ "${SANDBOX_TOOLS:-}" = busybox ]; then ln -s "$(command -v busybox)" "$SHIMS/$t"
    else ln -s "$(command -v $t)" "$SHIMS/$t"; fi
done
# awk behaves like the unit's: an input file that does not exist aborts it (exit 134, core dump
# on the MMI). Every such call is logged and fails the run (check at the end).
if [ "${SANDBOX_TOOLS:-}" = busybox ]; then REAL_AWK="$(command -v busybox) awk"; else REAL_AWK=$(command -v awk); fi
cat > "$SHIMS/awk" <<EOF
#!/bin/sh
p=0; s=0
for a in "\$@"; do
    if [ \$s = 1 ]; then s=0; continue; fi
    case "\$a" in
        -v|-F) s=1; continue ;;
        -f) s=1; p=1; continue ;;
        -v*|-F*) continue ;;
        -f*) p=1; continue ;;
        -) continue ;;
    esac
    if [ \$p = 0 ]; then p=1; continue; fi
    case "\$a" in *=*) continue ;; esac
    if [ ! -e "\$a" ]; then echo "awk on a missing file: \$a" >> "$SB/awk_missing.log"; exit 134; fi
done
exec $REAL_AWK "\$@"
EOF
chmod 755 "$SHIMS"/*

# ------------------------------------------------------------------ synthetic unit files
mk_lsd() {
cat <<'EOF'
#!/bin/sh

##
## Path setup:
##
waitfor /tmp/SmartphoneStarted 20

# Synthetic stand-in for the unit's lsd.sh (structure only).
export MOUNT_APP_DIR=/mnt/app
export BASE_DIR=$MOUNT_APP_DIR/eso/hmi
DEV_ACTIVATED=$BASE_DIR/lsd/development_activated
if [ -f $DEV_ACTIVATED ]; then
	echo "development mode"
fi
echo "starting the HMI"
EOF
}
mk_trace() {
    echo "# Synthetic stand-in for traceConfig.properties (structure only)."
    echo "# 'use.appender' is to define the active appenders."
    echo "use.appender=client"
    echo "activate.extension=ctrl"
    for k in caraircondition.DSICarAirCondition carauxheatercooler.DSICarAuxHeaterCooler \
             carcomfort.DSICarComfort cardriverassistance.DSICarDriverAssistance \
             cardrivingcharacteristics.DSICarDrivingCharacteristics careco.DSICarEco \
             carhybrid.DSICarHybrid carkombi.DSICarKombi carlight.DSICarLight \
             carparkingsystem.DSICarParkingSystem carseat.DSICarSeat \
             carvehiclestates.DSICarVehicleStates generalvehiclestates.DSIGeneralVehicleStates \
             powermanagement.DSIPowerManagement navigation.DSINavigation; do
        echo "#org.dsi.ifc.$k=small"
        echo "#org.dsi.ifc.$k=full"
    done
    echo "appender.telnet.port=1798"
}
mk_usbl() {
cat <<'EOF'
-- Synthetic stand-in for usblauncher.lua (structure only).
device(0x2001, 0x3c05) {
    driver"/etc/scripts/extnet.sh -oname=en,lan=0 /lib/dll/devnp-asix.so /dev/io-net/en0";
    removal"ifconfig en0 destroy";
};

device(0x2001, 0x1a02) {
    driver"/etc/scripts/extnet.sh -oname=en,lan=0,phy_88772=0 /lib/dll/devnp-asix.so /dev/io-net/en0";
    removal"ifconfig en0 destroy";
};

-- ASIX AX88178
device(0x0b95, 0x1780) {
    driver"/etc/scripts/extnet.sh -oname=en,lan=0 /lib/dll/devnp-asix.so /dev/io-net/en0";
    removal"ifconfig en0 destroy";
};
EOF
}
mk_sshd_config() {
cat <<'EOF'
# Synthetic stand-in for the M.I.B. sshd_config (structure only).
Protocol 2
HostKey /mnt/app/eso/hmi/engdefs/scripts/ssh/etc/ssh_host_rsa_key
PermitRootLogin yes
PubkeyAuthentication yes
AuthorizedKeysFile	.ssh/authorized_keys
#PasswordAuthentication yes
PermitEmptyPasswords yes
#ChallengeResponseAuthentication yes
UsePrivilegeSeparation no
EOF
}

L=$U/mnt/app/eso/hmi/lsd
J=$L/jars
JXE_K3346=58131096
# mkjxe SIZE: a sparse stand-in for /ifs/lsd.jxe of SIZE bytes (only its size matters)
mkjxe() { rm -f "$U/ifs/lsd.jxe"; dd if=/dev/zero of="$U/ifs/lsd.jxe" bs=1 count=0 seek="$1" 2>/dev/null; }
mkdir -p "$L" "$J" "$U/ifs" "$U/fs/sda0" "$U/mnt/ota/app" "$U/mnt/system/etc" "$U/tmp" \
         "$U/mnt/app/eso/hmi/engdefs/scripts/ssh/etc" "$U/mnt/app/eso/hmi/engdefs/scripts/ssh/usr/sbin" \
         "$U/mnt/app/root/.ssh"
if [ -n "${UNIT_LSD_SH:-}" ]; then cp "$UNIT_LSD_SH" "$SB/lsd.orig"; else mk_lsd > "$SB/lsd.orig"; fi
if [ -n "${UNIT_TRACE_ORIG:-}" ]; then cp "$UNIT_TRACE_ORIG" "$SB/trace.orig"; else mk_trace > "$SB/trace.orig"; fi
if [ -n "${UNIT_USBL_MAIN:-}" ]; then cp "$UNIT_USBL_MAIN" "$SB/usbl.orig"; else mk_usbl > "$SB/usbl.orig"; fi
if [ -n "${UNIT_USBL_OTG:-}" ]; then cp "$UNIT_USBL_OTG" "$SB/usbl_otg.orig"; else mk_usbl > "$SB/usbl_otg.orig"; fi
mk_sshd_config > "$SB/sshd.orig"
chmod 755 "$SB/lsd.orig"

# fake sshd: "-t -f FILE" accepts only known keywords (like a real sshd -t)
cat > "$U/mnt/app/eso/hmi/engdefs/scripts/ssh/usr/sbin/sshd" <<'EOF'
#!/bin/sh
[ "$1" = -t ] && [ "$2" = -f ] || exit 2
awk 'BEGIN { split("protocol hostkey permitrootlogin pubkeyauthentication authorizedkeysfile passwordauthentication permitemptypasswords challengeresponseauthentication useprivilegeseparation", k, " "); for (i in k) ok[k[i]] = 1 }
     /^[ \t]*(#|$)/ { next }
     { w = tolower($1); if (!(w in ok)) { print FILENAME ": line " NR ": Bad configuration option: " $1; bad = 1 } }
     END { exit bad ? 255 : 0 }' "$3"
EOF
chmod 755 "$U/mnt/app/eso/hmi/engdefs/scripts/ssh/usr/sbin/sshd"

reset_unit() {
    cp "$SB/lsd.orig" "$L/lsd.sh"; chmod 755 "$L/lsd.sh"
    cp "$SB/trace.orig" "$L/traceConfig.properties"
    rm -f "$L/dsitracer_activated" "$L/lsd.sh.pre_hamib" "$L/traceConfig.properties.orig"
    rm -rf "$U/mnt/ota/app/hamib"
    cp "$SB/usbl.orig" "$U/mnt/system/etc/usblauncher.lua"
    cp "$SB/usbl_otg.orig" "$U/mnt/system/etc/usblauncher_otg.lua"
    rm -f "$U/mnt/system/etc/"*.stock
    cp "$SB/sshd.orig" "$U/mnt/app/eso/hmi/engdefs/scripts/ssh/etc/sshd_config"
    rm -f "$U/mnt/app/eso/hmi/engdefs/scripts/ssh/etc/sshd_config.orig" "$U/mnt/app/root/.ssh/authorized_keys"
    # the HMI: a stock jar that must never be touched, no module, the K3346 firmware size
    rm -rf "$J" "$L/jars_off"; mkdir -p "$J"
    printf 'stand-in for a stock jar\n' > "$J/StockStandIn.jar"
    rm -f "$U/tmp/hamib_hmi.log" "$U/fs/sda0/hamib_hmi_off" "$SB/shim.log"
    mkjxe $JXE_K3346
}

# ------------------------------------------------------------------ the card
mkdir -p "$C/mod" "$C/ha_mmi/scripts" "$C/hamib"
cp "$REPO/sd_installer/mod/"*.sh "$C/mod/"
cp "$REPO/sd_installer/ha_mmi/scripts/"*.sh "$C/ha_mmi/scripts/"
cp "$REPO/sd_installer/ha_mmi/usb_eth_ids.txt" "$C/ha_mmi/"
cp "$REPO/daemon/deploy/start.sh" "$REPO/daemon/conf/ha_sensors.map" "$REPO/sd_installer/hamib/hamib.conf.example" "$C/hamib/"
printf '#!/bin/sh\n[ "$1" = --version ] && { echo "hamib 0.0-sandbox"; exit 0; }\n[ "$3" = check ] && { echo "HTTP 200"; exit 0; }\nexit 0\n' > "$C/hamib/hamib"
# a filled-in config, with Windows line endings on purpose
printf 'push_url=https://ha.test.invalid/api/ha_mmi/push\r\ncar_token=sandbox-token-0123456789abcdefghij\r\ncar_id=a4b9\r\n' > "$C/hamib/hamib.conf"
# stand-ins for two builds of the HMI module jar (only the bytes matter to the installer)
printf 'PK\003\004 sandbox stand-in for HamibMenu.jar, build 1\n' > "$SB/jar1"
printf 'PK\003\004 sandbox stand-in for HamibMenu.jar, build 2 (longer)\n' > "$SB/jar2"
cp "$SB/jar1" "$C/hamib/HamibMenu.jar"

run() {    # run ACTION [launcher]: run the installer, output in $SB/out.txt
    printf '%s\n# test\n' "$1" > "$C/ha_mmi/action.txt"
    run_as_is "${2:-}"
}
run_as_is() {    # run_as_is [launcher]: run with the action.txt already on the card
    launcher=${1:-command.sh}
    ( cd "$SB" && HA_MMI_ROOT=$U HA_MMI_PATH_PREFIX=$SHIMS HA_MMI_KSH=$SH VOLUME=$C \
        "$SH" "$C/mod/$launcher" ) > "$SB/out.txt" 2>&1
    last=$(awk 'NF { l = $0 } END { print l }' "$SB/out.txt")
    case $last in
        "ALL OK"*) RESULT=ok ;;
        *) RESULT=failed ;;
    esac
}
show() { sed 's/^/      | /' "$SB/out.txt"; }
D=$U/mnt/ota/app/hamib
LINE_PAT=/mnt/ota/app/hamib/start.sh

# ================================================================== install
echo "== install on a clean unit"
reset_unit
run install; show
check "install: ALL OK" '[ $RESULT = ok ]'
check "binary, start.sh, map, conf installed" '[ -x $D/hamib ] && [ -x $D/start.sh ] && [ -f $D/ha_sensors.map ] && [ -f $D/hamib.conf ]'
check "hamib.conf mode 600, CR stripped" '[ "$(ls -l $D/hamib.conf | cut -c1-10)" = "-rw-------" ] && ! grep -q "$(printf "\r")" $D/hamib.conf'
check "install with no hamib running: no restart attempt" '! grep -q "started again" $SB/out.txt'
check "start.sh identical to the repo copy" 'same $D/start.sh "$REPO/daemon/deploy/start.sh"'
check "tracer marker created" '[ -f $L/dsitracer_activated ] && [ ! -s $L/dsitracer_activated ]'
check "traceConfig backup .orig == original" 'same $L/traceConfig.properties.orig $SB/trace.orig'
check "traceConfig: appender=telnet" 'grep -qx "use.appender=telnet" $L/traceConfig.properties'
check "traceConfig: 13 interfaces =full" '[ $(grep -c "^org\.dsi\.ifc\..*=full$" $L/traceConfig.properties) = 13 ]'
check "traceConfig: exactly 14 lines changed" '[ $(diff $SB/trace.orig $L/traceConfig.properties | grep -c "^>") = 14 ]'
check "traceConfig: =small lines untouched" '! grep -q "^org.*=small" $L/traceConfig.properties'
if [ -n "${UNIT_TRACE_REF:-}" ]; then
    check "traceConfig equals the hand-edited reference" 'same $L/traceConfig.properties "$UNIT_TRACE_REF"'
fi
check "lsd.sh backup == original" 'same $L/lsd.sh.pre_hamib $SB/lsd.orig'
check "lsd.sh: one hamib line" '[ $(grep -c $LINE_PAT $L/lsd.sh) = 1 ]'
check "lsd.sh: original + 1 line" '[ $(diff $SB/lsd.orig $L/lsd.sh | grep -c "^>") = 1 ] && [ $(diff $SB/lsd.orig $L/lsd.sh | grep -c "^<") = 0 ]'
check "lsd.sh: line right after the path-setup block / waitfor" 'awk "/^waitfor/ { w = NR } /start.sh/ { s = NR } END { exit !(s == w + 1) }" $L/lsd.sh'
check "lsd.sh: still executable and ksh -n clean" '[ -x $L/lsd.sh ] && "$SYNTAX_SH" -n $L/lsd.sh'
if [ -n "${UNIT_LSD_SH_REF:-}" ]; then
    check "lsd.sh equals the hand-made reference (comment aside)" \
        '[ "$(sed "s/ *#.*hamib.*//" $L/lsd.sh)" = "$(sed "s/ *#.*hamib.*//" "$UNIT_LSD_SH_REF")" ]'
fi
check "log written to the card" '[ -s $C/ha_mmi/log.txt ]'
check "module: jar in jars/ equals the card's" 'same $J/HamibMenu.jar $SB/jar1'
check "module: reported with its cksum" 'grep -q "installed: jars/HamibMenu.jar (cksum " $SB/out.txt'
check "module: no temporary file left, stock jar untouched" '[ ! -f $J/HamibMenu.jar.new ] && [ "$(cat $J/StockStandIn.jar)" = "stand-in for a stock jar" ] && [ $(ls $J | grep -c .) = 2 ]'
check "module: hmi.conf = mode=on + row_style=submenu" '[ "$(cat $D/hmi.conf)" = "$(printf "mode=on\nrow_style=submenu")" ]'
check "module: /mnt/app remounted read-write, then read-only" 'grep -q "mount -uw /mnt/app" $SB/shim.log && [ "$(grep "/mnt/app" $SB/shim.log | tail -1)" = "[shim] mount -ur /mnt/app" ]'
check "module: no previous jar, so no copy kept" '[ ! -d $L/jars_off ]'
check "module: step 5/5 in the output" 'grep -q "^5/5 HMI module" $SB/out.txt'
cp "$L/lsd.sh" "$SB/lsd.after"; cp "$L/traceConfig.properties" "$SB/trace.after"

echo "== install again (idempotent)"
: > "$SB/fake_running"
run install
check "install over a running hamib: stopped, then started again (or told it starts with the MMI)" '[ $RESULT = ok ] && grep -q "hamib started again\|hamib not started again" $SB/out.txt'
rm -f "$SB/fake_running"
run install
check "re-install: ALL OK" '[ $RESULT = ok ]'
check "re-install: lsd.sh unchanged" 'same $L/lsd.sh $SB/lsd.after'
check "re-install: traceConfig unchanged" 'same $L/traceConfig.properties $SB/trace.after'
check "re-install: backups still the originals" 'same $L/lsd.sh.pre_hamib $SB/lsd.orig && same $L/traceConfig.properties.orig $SB/trace.orig'
check "re-install: reports already present" 'grep -q "already present" $SB/out.txt && grep -q "already set up" $SB/out.txt'
check "re-install: module already installed, jar unchanged, no copy" 'grep -q "HamibMenu.jar already installed" $SB/out.txt && same $J/HamibMenu.jar $SB/jar1 && [ ! -d $L/jars_off ]'

echo "== module update: your hmi.conf is kept, the previous jar is kept"
printf 'mode=on\nrow_style=checkbox\npopups=off\n' > "$D/hmi.conf"; cp "$D/hmi.conf" "$SB/hmi.mine"
cp "$SB/jar2" "$C/hamib/HamibMenu.jar"
run install
check "update: ALL OK" '[ $RESULT = ok ]'
check "update: the new jar is installed" 'same $J/HamibMenu.jar $SB/jar2'
check "update: previous jar in jars_off/HamibMenu.jar.prev and on the card" 'same $L/jars_off/HamibMenu.jar.prev $SB/jar1 && same "$(ls $C/ha_mmi/backup/HamibMenu.jar.before_run* | tail -1)" $SB/jar1'
check "update: hmi.conf not changed, reported" 'same $D/hmi.conf $SB/hmi.mine && grep -q "hmi.conf kept (your settings): mode=on row_style=checkbox popups=off" $SB/out.txt'
check "update: only HamibMenu.jar and the stock jar in jars/" '[ "$(ls $J | sort | tr "\n" " ")" = "HamibMenu.jar StockStandIn.jar " ]'
cp "$SB/jar1" "$C/hamib/HamibMenu.jar"
run install
check "back to build 1: installed, build 2 kept as .prev" '[ $RESULT = ok ] && same $J/HamibMenu.jar $SB/jar1 && same $L/jars_off/HamibMenu.jar.prev $SB/jar2'
printf 'mode=on\nrow_style=submenu\n' > "$D/hmi.conf"

echo "== install through mod/custom.sh"
run install custom.sh
check "custom.sh launcher: ALL OK" '[ $RESULT = ok ]'

echo "== the launcher is safe to source"
printf 'status\n' > "$C/ha_mmi/action.txt"
( cd "$SB" && HA_MMI_ROOT=$U HA_MMI_PATH_PREFIX=$SHIMS HA_MMI_KSH=$SH VOLUME=$C \
    "$SH" -c ". \"$C/mod/command.sh\"; echo CALLER-CONTINUES" ) > "$SB/out.txt" 2>&1
check "sourced command.sh returns to the caller" 'grep -q CALLER-CONTINUES $SB/out.txt'

echo "== status / disable / enable / check"
run status
check "status: ALL OK" '[ $RESULT = ok ]'
check "status: installed yes" 'grep -q "installed: yes" $SB/out.txt'
check "status.txt hides the token" '[ -s $C/ha_mmi/status.txt ] && ! grep -q sandbox-token $C/ha_mmi/status.txt && grep -q "car_token=<" $C/ha_mmi/status.txt'
run disable
check "disable: off file" '[ $RESULT = ok ] && [ -f $D/off ]'
run status
check "status reports disabled" 'grep -q DISABLED $SB/out.txt'
run enable
check "enable: off file removed" '[ $RESULT = ok ] && [ ! -f $D/off ]'
run check
check "check: ALL OK with the fake binary" '[ $RESULT = ok ]'
run frobnicate
check "unknown action fails" '[ $RESULT = failed ] && grep -q "unknown action" $SB/out.txt'

echo "== HMI module: status / hmi_off / hmi_on"
# a log as the module writes it at the MMI start (uptime in ms, then the decision)
printf '49648 start, hmi 0.8 (K3346), mode on (hmi.conf), target_screen 600003, target_drawer -1, row_style submenu\n51000 submenu row added\n' > "$U/tmp/hamib_hmi.log"
# a position line, with made-up coordinates: they must not reach the card
printf '52000 gps: location written (1): lat=12.345678 lon=-98.765432 alt=1 speed=0.0\n' >> "$U/tmp/hamib_hmi.log"
run status
check "status: module installed with cksum, firmware match, hmi.conf" \
    'grep -q "^hmi module: yes (cksum [0-9]* [0-9]*), firmware K3346: yes, hmi.conf: mode=on row_style=submenu" $SB/out.txt'
check "status: start line of the module log on the console" 'grep -q "^hmi log: start, hmi 0.8 (K3346), mode on (hmi.conf)" $SB/out.txt'
check "status.txt: HMI module section, cksum, lsd.jxe size, start line" \
    'grep -q "===== HMI module" $C/ha_mmi/status.txt && grep -q "^HamibMenu.jar: cksum " $C/ha_mmi/status.txt && grep -q "lsd.jxe: $JXE_K3346 bytes.*match yes" $C/ha_mmi/status.txt && grep -q "^start line: 49648 start, hmi 0.8" $C/ha_mmi/status.txt'
check "status.txt: module log copied, coordinates hidden" \
    'grep -q "^51000 submenu row added" $C/ha_mmi/status.txt && grep -q "^52000 gps: location written (1): lat=<hidden>$" $C/ha_mmi/status.txt && ! grep -q "12.345678\|98.765432" $C/ha_mmi/status.txt'
run hmi_off
check "hmi_off: ALL OK, hmi_off file, jar still installed" '[ $RESULT = ok ] && [ -f $D/hmi_off ] && same $J/HamibMenu.jar $SB/jar1'
check "hmi_off: tells when it applies" 'grep -q "next MMI start" $SB/out.txt'
run hmi_off
check "hmi_off again: ALL OK" '[ $RESULT = ok ] && [ -f $D/hmi_off ]'
run status
check "status: module switched off" 'grep -q "^hmi module: yes (cksum .*) (hmi_off)" $SB/out.txt && grep -q "module OFF (stock Car menu)" $C/ha_mmi/status.txt'
run install
check "install keeps the user's hmi_off and says so" '[ $RESULT = ok ] && [ -f $D/hmi_off ] && grep -q "switched off (hmi_off file)" $SB/out.txt'
: > "$U/fs/sda0/hamib_hmi_off"
run hmi_on
check "hmi_on: ALL OK, hmi_off file removed, jar untouched" '[ $RESULT = ok ] && [ ! -f $D/hmi_off ] && same $J/HamibMenu.jar $SB/jar1'
check "hmi_on: warns about hamib_hmi_off on a medium" 'grep -q "/fs/sda0/hamib_hmi_off also keeps the module off" $SB/out.txt'
run status
check "status.txt lists hamib_hmi_off on a medium" 'grep -q "/fs/sda0/hamib_hmi_off present" $C/ha_mmi/status.txt'
rm -f "$U/fs/sda0/hamib_hmi_off"
printf 'mode=off\n' > "$D/hmi.conf"
run hmi_on
check "hmi_on with mode=off: note, hmi.conf not changed" '[ $RESULT = ok ] && grep -q "hmi.conf has no mode=on (mode=off)" $SB/out.txt && [ "$(cat $D/hmi.conf)" = "mode=off" ]'
rm -f "$D/hmi.conf"
run hmi_on
check "hmi_on without hmi.conf: writes mode=on + row_style=submenu" '[ $RESULT = ok ] && [ "$(cat $D/hmi.conf)" = "$(printf "mode=on\nrow_style=submenu")" ]'
rm -f "$U/tmp/hamib_hmi.log"
run status
check "status without a module log: says so" 'grep -q "^start line: none in" $C/ha_mmi/status.txt && ! grep -q "^hmi log:" $SB/out.txt'

# ================================================================== RCC -> MMX hand-over
echo "== forwarding to the MMX (on -f mmx)"
lastline() { awk 'NF { l = $0 } END { print l }' "$SB/out.txt"; }
run_fwd() {    # run_fwd ACTION: as run, but through the RCC -> MMX forwarding path
    printf '%s\n' "$1" > "$C/ha_mmi/action.txt"
    ( cd "$SB" && HA_MMI_FORCE_FORWARD=1 HA_MMI_ROOT=$U HA_MMI_PATH_PREFIX=$SHIMS HA_MMI_KSH=$SH \
        VOLUME=$C "$SH" "$C/mod/command.sh" ) > "$SB/out.txt" 2>&1
}
cp "$SHIMS/on" "$SB/on.fail"
# a working "on -f mmx /bin/ksh SCRIPT ARGS": runs SCRIPT with our shell, as the MMX would
printf '#!/bin/sh\n[ "$1" = -f ] || exit 2\nshift 3\nunset HA_MMI_FORCE_FORWARD\nexec "$HA_MMI_KSH" "$@"\n' > "$SHIMS/on"
chmod 755 "$SHIMS/on"
run_fwd status
check "forwarded run: the MMX result is the final line (ALL OK)" '[ "$(lastline)" = "ALL OK." ] && grep -q "forwarding to the MMX" $SB/out.txt'
check "forwarded run: result marker written by the MMX run" 'awk "{ exit !(\$2 == 0) }" $C/ha_mmi/.result'
run_fwd frobnicate
check "forwarded run that fails: its own FAILED line is the final one" \
    'lastline | grep -q "^FAILED: unknown action" && ! grep -q "could not run on the MMX" $SB/out.txt'
# "on" fails without running anything (rc 1, like a missing node): a stale marker must not count
cp "$SB/on.fail" "$SHIMS/on"
run_fwd status
check "hand-over failed (rc 1): final line FAILED: could not run on the MMX" \
    'lastline | grep -q "^FAILED: could not run on the MMX (on -f mmx: rc 1"'
# "on" runs the script, but it dies before printing its result
printf '#!/bin/sh\necho "ha_mmi 0.x: status (log: ha_mmi/log.txt)"\nexit 1\n' > "$SHIMS/on"
run_fwd status
check "MMX run died early: final line FAILED: could not run on the MMX" \
    'lastline | grep -q "^FAILED: could not run on the MMX"'
cp "$SB/on.fail" "$SHIMS/on"
rm -f "$C/ha_mmi/.result"

# ================================================================== uninstall
echo "== uninstall"
run uninstall; show
check "uninstall: ALL OK" '[ $RESULT = ok ]'
check "lsd.sh == original" 'same $L/lsd.sh $SB/lsd.orig'
check "lsd.sh still executable" '[ -x $L/lsd.sh ]'
check "traceConfig == original" 'same $L/traceConfig.properties $SB/trace.orig'
check "tracer marker removed" '[ ! -f $L/dsitracer_activated ]'
check "no backups left" '[ ! -f $L/lsd.sh.pre_hamib ] && [ ! -f $L/traceConfig.properties.orig ]'
check "/mnt/ota/app/hamib removed" '[ ! -d $D ]'
check "module: jar moved out of jars/ to jars_off/" '[ ! -f $J/HamibMenu.jar ] && same $L/jars_off/HamibMenu.jar $SB/jar1 && grep -q "HamibMenu.jar moved to jars_off/" $SB/out.txt'
check "module: hmi.conf gone, stock jar untouched" '[ ! -f $D/hmi.conf ] && [ "$(ls $J)" = StockStandIn.jar ]'
run uninstall
check "uninstall again: ALL OK (nothing to do)" '[ $RESULT = ok ]'
check "uninstall again: unit unchanged" 'same $L/lsd.sh $SB/lsd.orig && same $L/traceConfig.properties $SB/trace.orig'
check "uninstall again: module not installed" 'grep -A1 "^4/5 HMI module" $SB/out.txt | grep -q "not installed"'
run install
check "install after uninstall: ALL OK" '[ $RESULT = ok ]'
check "install after uninstall: same result as the first install" 'same $L/lsd.sh $SB/lsd.after && same $L/traceConfig.properties $SB/trace.after'
check "install after uninstall: module back, fresh hmi.conf" 'same $J/HamibMenu.jar $SB/jar1 && [ "$(cat $D/hmi.conf)" = "$(printf "mode=on\nrow_style=submenu")" ]'
run uninstall
check "second uninstall: back to original" '[ $RESULT = ok ] && same $L/lsd.sh $SB/lsd.orig && same $L/traceConfig.properties $SB/trace.orig && [ ! -f $J/HamibMenu.jar ]'

# ================================================================== HMI module: when it is skipped
echo "== module skipped: firmware is not K3346"
reset_unit
mkjxe $((JXE_K3346 - 1))
run install; show
check "other firmware: ALL OK" '[ $RESULT = ok ]'
check "other firmware: says why, with the size" 'grep -q "skipped: this firmware is not K3346" $SB/out.txt && grep -q "lsd.jxe: $((JXE_K3346 - 1)) bytes, expected $JXE_K3346" $SB/out.txt'
check "other firmware: no jar, no hmi.conf, no /mnt/app jar change" '[ ! -f $J/HamibMenu.jar ] && [ ! -f $D/hmi.conf ] && [ "$(ls $J)" = StockStandIn.jar ]'
check "other firmware: the bridge is installed" 'same $L/lsd.sh $SB/lsd.after && same $L/traceConfig.properties $SB/trace.after && [ -x $D/hamib ]'
run status
check "other firmware: status says no match" 'grep -q "^hmi module: no, firmware K3346: no, hmi.conf: none" $SB/out.txt'
rm -f "$U/ifs/lsd.jxe"
run install
check "no /ifs/lsd.jxe: skipped (missing), ALL OK" '[ $RESULT = ok ] && grep -q "lsd.jxe: missing, expected" $SB/out.txt && [ ! -f $J/HamibMenu.jar ]'
# a module from an earlier install stays (it keeps the stock menu on another firmware by itself)
cp "$SB/jar1" "$J/HamibMenu.jar"
mkjxe 1000
run install
check "other firmware with an earlier jar: jar left as is, with a note" '[ $RESULT = ok ] && same $J/HamibMenu.jar $SB/jar1 && grep -q "from an earlier install stays in jars/" $SB/out.txt'
run uninstall
check "other firmware: uninstall still moves the jar out" '[ $RESULT = ok ] && [ ! -f $J/HamibMenu.jar ] && same $L/jars_off/HamibMenu.jar $SB/jar1'

echo "== module skipped: hmi_module=no in action.txt"
reset_unit
printf 'install\nhmi_module=no\n' > "$C/ha_mmi/action.txt"
run_as_is
check "hmi_module=no: ALL OK, skipped, no jar, no hmi.conf" '[ $RESULT = ok ] && grep -q "skipped: hmi_module=no" $SB/out.txt && [ ! -f $J/HamibMenu.jar ] && [ ! -f $D/hmi.conf ]'
check "hmi_module=no: the bridge is installed" 'same $L/lsd.sh $SB/lsd.after && [ -x $D/hamib ]'
# the option may come first, with blanks and CR line endings; the action is still found
printf '# my card\r\nhmi_module = no\r\ninstall  # comment\r\n' > "$C/ha_mmi/action.txt"
run_as_is
check "option before the action, CRLF: action install, module skipped" '[ $RESULT = ok ] && grep -q ": install (log" $SB/out.txt && grep -q "skipped: hmi_module=no" $SB/out.txt'
printf 'install\nhmi_module=yes\n' > "$C/ha_mmi/action.txt"
run_as_is
check "hmi_module=yes: installed" '[ $RESULT = ok ] && same $J/HamibMenu.jar $SB/jar1'

echo "== module skipped: no jar on the card"
reset_unit
mv "$C/hamib/HamibMenu.jar" "$SB/jar.keep"
run install
check "no jar on the card: ALL OK, skipped with a message" '[ $RESULT = ok ] && grep -q "skipped: hamib/HamibMenu.jar is not on the card" $SB/out.txt && [ ! -f $J/HamibMenu.jar ]'
mv "$SB/jar.keep" "$C/hamib/HamibMenu.jar"
run uninstall

# ================================================================== unit set up by hand
echo "== unit set up by hand (line + tracer present, no backups)"
reset_unit
awk -v l="[ -x /mnt/ota/app/hamib/start.sh ] && /mnt/ota/app/hamib/start.sh </dev/null >/dev/null 2>&1 &  # hamib, by hand" \
    '{ print } /^waitfor/ { print l }' "$SB/lsd.orig" > "$L/lsd.sh"
cp "$SB/trace.after" "$L/traceConfig.properties"
: > "$L/dsitracer_activated"
cp "$L/lsd.sh" "$SB/lsd.hand"
run install
check "hand setup: install ALL OK" '[ $RESULT = ok ]'
check "hand setup: lsd.sh not changed" 'same $L/lsd.sh $SB/lsd.hand'
check "hand setup: lsd.sh.pre_hamib == original" 'same $L/lsd.sh.pre_hamib $SB/lsd.orig'
run uninstall
check "hand setup: uninstall ALL OK" '[ $RESULT = ok ]'
check "hand setup: lsd.sh == original" 'same $L/lsd.sh $SB/lsd.orig'
check "hand setup: traceConfig == original (reverse patch)" 'same $L/traceConfig.properties $SB/trace.orig'
check "hand setup: marker removed" '[ ! -f $L/dsitracer_activated ]'

echo "== tracer already active before the install (marker kept at uninstall)"
reset_unit
: > "$L/dsitracer_activated"
run install
run uninstall
check "pre-existing marker kept" '[ $RESULT = ok ] && [ -f $L/dsitracer_activated ]'

echo "== duplicate lines are reduced to one"
reset_unit
awk -v l="[ -x /mnt/ota/app/hamib/start.sh ] && /mnt/ota/app/hamib/start.sh &" '{ print } NR == 1 { print l; print l }' "$SB/lsd.orig" > "$L/lsd.sh"
run install
check "duplicates: ALL OK, one line" '[ $RESULT = ok ] && [ $(grep -c $LINE_PAT $L/lsd.sh) = 1 ]'

# ================================================================== refusals
echo "== refusals leave the unit untouched"
reset_unit
mv "$C/hamib/hamib.conf" "$SB/conf.keep"
run install
check "no hamib.conf: FAILED" '[ $RESULT = failed ] && grep -q "hamib.conf missing" $SB/out.txt'
check "no hamib.conf: unit untouched" 'same $L/lsd.sh $SB/lsd.orig && same $L/traceConfig.properties $SB/trace.orig && [ ! -d $D ] && [ ! -f $J/HamibMenu.jar ]'
cp "$C/hamib/hamib.conf.example" "$C/hamib/hamib.conf"
run install
check "example config: FAILED" '[ $RESULT = failed ] && [ ! -d $D ]'
mv "$SB/conf.keep" "$C/hamib/hamib.conf"

reset_unit
printf 'if [ 1 = 1 ]; then\n' >> "$L/lsd.sh"; cp "$L/lsd.sh" "$SB/lsd.broken"
run install
check "broken lsd.sh: FAILED" '[ $RESULT = failed ]'
check "broken lsd.sh: not changed" 'same $L/lsd.sh $SB/lsd.broken'

reset_unit
grep -v "DSIPowerManagement=full" "$SB/trace.orig" > "$L/traceConfig.properties"; cp "$L/traceConfig.properties" "$SB/trace.short"
run install
check "traceConfig without a needed line: FAILED" '[ $RESULT = failed ] && grep -q "lacks lines" $SB/out.txt'
check "traceConfig without a needed line: not changed" 'same $L/traceConfig.properties $SB/trace.short && [ ! -f $L/traceConfig.properties.orig ]'
check "... and lsd.sh not changed" 'same $L/lsd.sh $SB/lsd.orig'
check "... and no module installed" '[ ! -f $J/HamibMenu.jar ]'

# ================================================================== extras
echo "== extras: usb_eth"
reset_unit
run usb_eth_install; show
check "usb_eth_install: ALL OK" '[ $RESULT = ok ]'
check "usblauncher.lua has the 0b95:772b rule" 'grep -q "device(0x0b95, 0x772b)" $U/mnt/system/etc/usblauncher.lua'
check "usblauncher.lua.stock == original" 'same $U/mnt/system/etc/usblauncher.lua.stock $SB/usbl.orig'
check "rule inserted before the AX88178 anchor" 'awk "/0x0b95, 0x772b/ { r = NR } /^-- ASIX AX88178/ { a = NR } END { exit !(r && a && r < a) }" $U/mnt/system/etc/usblauncher.lua'
if [ -n "${UNIT_USBL_REF:-}" ]; then
    check "usblauncher.lua equals the hand-patched reference (comment aside)" \
        '[ "$(grep -v "ha_mmi usb_eth" $U/mnt/system/etc/usblauncher.lua | sed "s/\r$//")" = "$(grep -v "added by usb_eth" "$UNIT_USBL_REF" | sed "s/\r$//")" ]'
fi
cp "$U/mnt/system/etc/usblauncher.lua" "$SB/usbl.after"
run usb_eth_install
check "usb_eth_install again: unchanged" '[ $RESULT = ok ] && same $U/mnt/system/etc/usblauncher.lua $SB/usbl.after'
printf '0b95:772c\n' > "$C/ha_mmi/usb_eth_ids.txt"
run usb_eth_install
check "unsupported ID refused" '[ $RESULT = failed ] && grep -q "not in the AX88772 family" $SB/out.txt'
cp "$REPO/sd_installer/ha_mmi/usb_eth_ids.txt" "$C/ha_mmi/"
run usb_eth_restore
check "usb_eth_restore: originals back" '[ $RESULT = ok ] && same $U/mnt/system/etc/usblauncher.lua $SB/usbl.orig && same $U/mnt/system/etc/usblauncher_otg.lua $SB/usbl_otg.orig'
run usb_eth_restore
check "usb_eth_restore again: ALL OK" '[ $RESULT = ok ]'

echo "== extras: diag"
run diag
check "diag: ALL OK, diag.txt written" '[ $RESULT = ok ] && [ -s $C/ha_mmi/diag.txt ]'

echo "== extras: ssh_harden"
SSHC=$U/mnt/app/eso/hmi/engdefs/scripts/ssh/etc/sshd_config
run ssh_harden
check "ssh_harden without a key: FAILED, unchanged" '[ $RESULT = failed ] && same $SSHC $SB/sshd.orig'
echo "ssh-ed25519 AAAATESTKEYONLY test" > "$U/mnt/app/root/.ssh/authorized_keys"
run ssh_harden; show
check "ssh_harden: ALL OK" '[ $RESULT = ok ]'
check "sshd_config: key-only block first" 'grep -qx "PasswordAuthentication no" $SSHC && grep -qx "PermitEmptyPasswords no" $SSHC && grep -qx "ChallengeResponseAuthentication no" $SSHC'
check "sshd_config: old PermitEmptyPasswords yes commented" 'grep -q "^#ha_mmi# PermitEmptyPasswords yes" $SSHC && ! grep -q "^PermitEmptyPasswords yes" $SSHC'
check "sshd_config.orig == original" 'same $SSHC.orig $SB/sshd.orig'
cp "$SSHC" "$SB/sshd.after"
run ssh_harden
check "ssh_harden again: unchanged" '[ $RESULT = ok ] && same $SSHC $SB/sshd.after'
run ssh_unharden
check "ssh_unharden: original back, no .orig left" '[ $RESULT = ok ] && same $SSHC $SB/sshd.orig && [ ! -f $SSHC.orig ]'
echo "BogusOption yes" >> "$SSHC"; cp "$SSHC" "$SB/sshd.bogus"
run ssh_harden
check "ssh_harden on a config sshd -t rejects: FAILED, unchanged" '[ $RESULT = failed ] && same $SSHC $SB/sshd.bogus'

check "no awk call on a missing file (the unit's awk aborts)" '[ ! -s $SB/awk_missing.log ] || { sort -u $SB/awk_missing.log; false; }'

echo ""
echo "passed: $PASS, failed: $FAILN"
[ "$FAILN" = 0 ] && rm -rf "$SB" || echo "sandbox kept: $SB"
exit "$FAILN"
