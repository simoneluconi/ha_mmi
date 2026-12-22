# ha_mmi SD installer: shared helpers. Sourced by main.sh (not run on its own).
#
# Written for the QNX 6.5 /bin/ksh (pdksh) of the Audi MHI2: POSIX subset only, no "local",
# no arrays, no [[ ]]. Tools used: awk, sed (in /mnt/app/armle/usr/bin), grep, cp, mv, rm,
# mkdir, chmod, ls, mount, pidin, slay, ksh, sync. NOT available on the unit: wc, tr, date,
# tar, which, curl, wget, nc, openssl, reboot. Never pipe data into a backgrounded command,
# never rename() across /tmp (= /dev/shmem): work files live on the SD card.

HA_MMI_VERSION=0.2.0

# Every unit path goes through $R so the scripts can run against a sandbox copy of the unit
# (tests/sandbox_test.sh sets HA_MMI_ROOT). On the unit R is empty.
R=${HA_MMI_ROOT:-}

LSD_DIR=$R/mnt/app/eso/hmi/lsd
LSD=$LSD_DIR/lsd.sh
LSD_BAK=$LSD.pre_hamib
TRC=$LSD_DIR/traceConfig.properties
TRC_BAK=$TRC.orig
TRACER_ON=$LSD_DIR/dsitracer_activated
DST=$R/mnt/ota/app/hamib
STATE=$DST/install.state

# HMI module (hmi_module/ in the repository, docs/HMI_MODULE.md): HamibMenu.jar in the HMI's
# jar folder, which lsd.sh puts on the boot class path ahead of /ifs/lsd.jxe ("find jars/
# -name '*.jar'": HamibMenu.jar.new and the sibling folder jars_off/ are not on it).
JARS_DIR=$LSD_DIR/jars
JARS_OFF=$LSD_DIR/jars_off
HMI_JAR=$JARS_DIR/HamibMenu.jar
HMI_JXE=$R/ifs/lsd.jxe
HMI_JXE_SIZE=58131096    # K3346: the only firmware the module is built and audited for
HMI_CONF=$DST/hmi.conf
HMI_OFF=$DST/hmi_off
HMI_LOG=$R/tmp/hamib_hmi.log
# media checked by the module at the MMI start for a hamib_hmi_off file
HMI_OFF_MEDIA="/fs/sda0 /fs/sda1 /fs/sdb0 /fs/sdb1 /fs/usb0 /fs/usb1"

# The autostart line added to lsd.sh. It names the real unit path, never $R.
HAMIB_START=/mnt/ota/app/hamib/start.sh
HAMIB_LINE="[ -x $HAMIB_START ] && $HAMIB_START </dev/null >/dev/null 2>&1 &  # hamib (ha_mmi installer), off: touch /mnt/ota/app/hamib/off"

# DSITracer interfaces whose "=full" line is uncommented in traceConfig.properties
# (space separated: it is handed to awk with -v, which must not contain newlines).
TRACE_KEYS="org.dsi.ifc.caraircondition.DSICarAirCondition"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCooler"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carcomfort.DSICarComfort"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.cardriverassistance.DSICarDriverAssistance"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.cardrivingcharacteristics.DSICarDrivingCharacteristics"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.careco.DSICarEco"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carkombi.DSICarKombi"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carlight.DSICarLight"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carparkingsystem.DSICarParkingSystem"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carseat.DSICarSeat"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.carvehiclestates.DSICarVehicleStates"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.generalvehiclestates.DSIGeneralVehicleStates"
TRACE_KEYS="$TRACE_KEYS org.dsi.ifc.powermanagement.DSIPowerManagement"

FAILS=0
FIRST_FAIL=
APP_RW=0
SYS_RW=0
OTA_RW=0

# ---------------------------------------------------------------- output

# say: GEM console + card log. log: card log only.
say() { echo "$*"; echo "$*" >> "$LOG"; }
log() { echo "$*" >> "$LOG"; }
fail() {
    FAILS=$((FAILS + 1))
    [ -z "$FIRST_FAIL" ] && FIRST_FAIL="$*"
    say "FAILED: $*"
}
# run_log <cmd...>: run a command, its output to the card log only.
run_log() { echo "\$ $*" >> "$LOG"; "$@" >> "$LOG" 2>&1; }

# ---------------------------------------------------------------- files

# The unit's awk aborts with a core dump ("Malloc Check Failed") when an input file does not
# exist, so every awk that reads a file checks it first.

count_lines() { [ -f "$1" ] || { echo 0; return 1; }; awk 'END { print NR }' "$1"; }

# same_text A B: 0 if both text files have exactly the same lines.
same_text() {
    [ -f "$1" ] && [ -f "$2" ] || return 1
    awk 'FILENAME == ARGV[1] { a[FNR] = $0; n = FNR; next }
         { m = FNR; if (!(FNR in a) || a[FNR] != $0) d = 1 }
         END { exit !(d == 0 && m == n) }' "$1" "$2"
}

# diff_lines A B: number of line positions that differ (plus the length difference).
diff_lines() {
    [ -f "$1" ] && [ -f "$2" ] || { echo 999999; return 1; }
    awk 'FILENAME == ARGV[1] { a[FNR] = $0; n = FNR; next }
         { m = FNR; if (!(FNR in a) || a[FNR] != $0) d++ }
         END { if (n > m) d += n - m; print d + 0 }' "$1" "$2"
}

CKSUM=
find_cksum() {
    for c in /net/rcc/usr/bin/cksum /usr/bin/cksum /bin/cksum /mnt/app/armle/usr/bin/cksum \
             /net/rcc/bin/cksum /proc/boot/cksum; do
        if [ -x "$c" ]; then CKSUM=$c; return 0; fi
    done
    CKSUM=
}

# size_of FILE: byte size from ls -l (no wc on the unit).
size_of() { ls -l "$1" 2>/dev/null | awk '{ print $5; exit }'; }

# cksum_of FILE: "cksum <crc> <size>" (POSIX cksum), or "<size> bytes" without cksum.
cksum_of() {
    if [ -n "$CKSUM" ]; then
        co=$("$CKSUM" < "$1" 2>/dev/null | awk '{ print $1, $2 }')
        [ -n "$co" ] && { echo "cksum $co"; return 0; }
    fi
    echo "$(size_of "$1") bytes"
}

# same_file A B: 0 if both files have the same content (cksum + size; size only without cksum).
same_file() {
    [ -f "$1" ] && [ -f "$2" ] || return 1
    if [ -n "$CKSUM" ]; then
        sf_a=$("$CKSUM" < "$1" 2>/dev/null | awk '{ print $1, $2 }')
        sf_b=$("$CKSUM" < "$2" 2>/dev/null | awk '{ print $1, $2 }')
        [ -n "$sf_a" ] && [ "$sf_a" = "$sf_b" ]
        return $?
    fi
    [ "$(size_of "$1")" = "$(size_of "$2")" ] && [ -n "$(size_of "$1")" ]
}

# strip_cr SRC DST: copy a text file without CR (files edited on Windows).
strip_cr() { [ -f "$1" ] || return 1; awk '{ sub(/\r$/, ""); print }' "$1" > "$2"; }

# conf_get FILE KEY: value of the first "KEY=value" line (CR stripped).
conf_get() {
    [ -f "$1" ] || return 0
    awk -v k="$2" '{ sub(/\r$/, "") } index($0, k "=") == 1 { print substr($0, length(k) + 2); exit }' "$1"
}

# write_in_place NEW TARGET: replace TARGET's content with NEW's, keeping TARGET's inode,
# owner and permissions (cat >, not mv). Verifies the result.
write_in_place() {
    cat "$1" > "$2" || return 1
    sync
    same_text "$1" "$2"
}

# ---------------------------------------------------------------- mounts

mount_rw() {    # mount_rw /mnt/app|/mnt/system|/mnt/ota
    case $1 in
        /mnt/app) [ "$APP_RW" = 1 ] && return 0 ;;
        /mnt/system) [ "$SYS_RW" = 1 ] && return 0 ;;
        /mnt/ota) [ "$OTA_RW" = 1 ] && return 0 ;;
    esac
    if mount -uw "$1" >> "$LOG" 2>&1; then
        log "mounted $1 read-write"
        case $1 in
            /mnt/app) APP_RW=1 ;;
            /mnt/system) SYS_RW=1 ;;
            /mnt/ota) OTA_RW=1 ;;
        esac
        return 0
    fi
    return 1
}

mounts_restore() {
    sync
    if [ "$APP_RW" = 1 ]; then mount -ur /mnt/app >> "$LOG" 2>&1 && log "mounted /mnt/app read-only"; APP_RW=0; fi
    if [ "$SYS_RW" = 1 ]; then mount -ur /mnt/system >> "$LOG" 2>&1 && log "mounted /mnt/system read-only"; SYS_RW=0; fi
    if [ "$OTA_RW" = 1 ]; then mount -ur /mnt/ota >> "$LOG" 2>&1 && log "mounted /mnt/ota read-only"; OTA_RW=0; fi
}

# ---------------------------------------------------------------- processes

hamib_running() { pidin ar 2>/dev/null | grep "[h]amib -c" > /dev/null; }

# hamib_start: start the installed daemon detached, through its start.sh (which honours the off
# switches); 0 when it runs a few seconds later.
hamib_start() {
    [ -x "$DST/start.sh" ] || return 1
    log "starting hamib again"
    ( /bin/sh "$DST/start.sh" ) < /dev/null > /dev/null 2>&1 &
    hs_i=0
    while ! hamib_running && [ $hs_i -lt 5 ]; do sleep 1; hs_i=$((hs_i + 1)); done
    hamib_running
}

hamib_stop() {
    hamib_running || return 0
    log "stopping the running hamib"
    slay -f hamib >> "$LOG" 2>&1
    hs_i=0
    while hamib_running && [ $hs_i -lt 10 ]; do sleep 1; hs_i=$((hs_i + 1)); done
    hamib_running && { slay -f -s KILL hamib >> "$LOG" 2>&1; sleep 1; }
    ! hamib_running
}
