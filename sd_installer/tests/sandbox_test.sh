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
printf '#!/bin/sh\nexit 0\n' > "$SHIMS/pidin"
printf '#!/bin/sh\nexit 1\n' > "$SHIMS/slay"
printf '#!/bin/sh\necho "[shim] on $*" >> "%s/shim.log"; exit 1\n' "$SB" > "$SHIMS/on"
printf '#!/bin/sh\n[ "$1" = -n ] && shift\nexec "%s" -n "$@"\n' "$SYNTAX_SH" > "$SHIMS/ksh"
# SANDBOX_TOOLS=busybox: use busybox awk/sed/grep, closer to a small embedded userland.
for t in awk sed grep; do
    if [ "${SANDBOX_TOOLS:-}" = busybox ]; then ln -s "$(command -v busybox)" "$SHIMS/$t"
    else ln -s "$(command -v $t)" "$SHIMS/$t"; fi
done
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
mkdir -p "$L" "$U/mnt/ota/app" "$U/mnt/system/etc" "$U/tmp" \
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

run() {    # run ACTION [launcher]: run the installer, output in $SB/out.txt
    printf '%s\n# test\n' "$1" > "$C/ha_mmi/action.txt"
    launcher=${2:-command.sh}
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
cp "$L/lsd.sh" "$SB/lsd.after"; cp "$L/traceConfig.properties" "$SB/trace.after"

echo "== install again (idempotent)"
run install
check "re-install: ALL OK" '[ $RESULT = ok ]'
check "re-install: lsd.sh unchanged" 'same $L/lsd.sh $SB/lsd.after'
check "re-install: traceConfig unchanged" 'same $L/traceConfig.properties $SB/trace.after'
check "re-install: backups still the originals" 'same $L/lsd.sh.pre_hamib $SB/lsd.orig && same $L/traceConfig.properties.orig $SB/trace.orig'
check "re-install: reports already present" 'grep -q "already present" $SB/out.txt && grep -q "already set up" $SB/out.txt'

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
run uninstall
check "uninstall again: ALL OK (nothing to do)" '[ $RESULT = ok ]'
check "uninstall again: unit unchanged" 'same $L/lsd.sh $SB/lsd.orig && same $L/traceConfig.properties $SB/trace.orig'
run install
check "install after uninstall: ALL OK" '[ $RESULT = ok ]'
check "install after uninstall: same result as the first install" 'same $L/lsd.sh $SB/lsd.after && same $L/traceConfig.properties $SB/trace.after'
run uninstall
check "second uninstall: back to original" '[ $RESULT = ok ] && same $L/lsd.sh $SB/lsd.orig && same $L/traceConfig.properties $SB/trace.orig'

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
check "no hamib.conf: unit untouched" 'same $L/lsd.sh $SB/lsd.orig && same $L/traceConfig.properties $SB/trace.orig && [ ! -d $D ]'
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

echo ""
echo "passed: $PASS, failed: $FAILN"
[ "$FAILN" = 0 ] && rm -rf "$SB" || echo "sandbox kept: $SB"
exit "$FAILN"
