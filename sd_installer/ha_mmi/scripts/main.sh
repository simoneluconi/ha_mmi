#!/bin/ksh
# ha_mmi SD installer for the Audi MHI2 head unit: dispatcher and core actions.
#
# Started by <card>/mod/command.sh or <card>/mod/custom.sh (M.I.B. green menu), with the card
# root as $1. The action is the first word in <card>/ha_mmi/action.txt (default: install):
#
#   install     copy hamib to /mnt/ota/app/hamib, enable the DSITracer, add the lsd.sh autostart,
#               and (firmware K3346 only) put the HMI module HamibMenu.jar into the HMI's jars/
#   uninstall   remove all of it and restore the backups (the module jar goes to jars_off/)
#   status      read-only diagnosis -> <card>/ha_mmi/status.txt
#   disable     create /mnt/ota/app/hamib/off and stop hamib
#   enable      remove /mnt/ota/app/hamib/off
#   hmi_off     create /mnt/ota/app/hamib/hmi_off: stock Car menu from the next MMI start
#   hmi_on      remove /mnt/ota/app/hamib/hmi_off
#   check       one test push to Home Assistant (needs the car's data connection)
#   extras (see docs/EXTRAS.md): usb_eth_install, usb_eth_restore, diag, ssh_harden, ssh_unharden
#
# Options are "key=value" lines in action.txt: hmi_module=no makes install skip the module.
#
# Everything is logged to <card>/ha_mmi/log.txt; the last console line is "ALL OK" or
# "FAILED: ...". Every step checks its result and can be repeated safely.

PATH=${HA_MMI_PATH_PREFIX:+$HA_MMI_PATH_PREFIX:}/proc/boot:/bin:/usr/bin:/usr/sbin:/sbin:/mnt/app/armle/bin:/mnt/app/armle/usr/bin:/mnt/app/armle/sbin:/mnt/app/armle/usr/sbin
export PATH
unset LD_PRELOAD

CARD=${1:-}
# Set when the RCC forwarded us to the MMX: written to the card's result marker at the end.
RESULT_TOKEN=${2:-}
SCRIPTS=${0%/*}
[ "$SCRIPTS" = "$0" ] && SCRIPTS=.
[ -n "$CARD" ] || CARD=${SCRIPTS%/ha_mmi/scripts}

# The HMI files and /mnt/ota live on the MMX. M.I.B. may run us on the RCC: forward.
# (HA_MMI_FORCE_FORWARD: tests/sandbox_test.sh exercises this path with a fake "on".)
if [ -n "${HA_MMI_FORCE_FORWARD:-}" ] ||
   { [ -z "${HA_MMI_ROOT:-}" ] && [ ! -d /mnt/app/eso/hmi/lsd ] && [ -d /net/mmx/mnt/app/eso/hmi/lsd ]; }; then
    echo "ha_mmi: forwarding to the MMX"
    # The MMX run writes "<token> <rc>" to ha_mmi/.result on the card when it has printed its
    # final ALL OK / FAILED line. No marker with our token = it never got that far (on -f
    # failed, ksh missing, killed ...): then this line is the final one.
    tok=$$.${RANDOM:-0}
    rm -f "$CARD/ha_mmi/.result" 2>/dev/null
    on -f mmx /bin/ksh "$0" "$CARD" "$tok"
    rc=$?
    got=
    [ -f "$CARD/ha_mmi/.result" ] && got=$(awk 'NR == 1 { print $1; exit }' "$CARD/ha_mmi/.result" 2>/dev/null)
    if [ "$got" != "$tok" ]; then
        echo "FAILED: could not run on the MMX (on -f mmx: rc $rc, no result from the MMX run)"
        [ "$rc" = 0 ] && rc=1
    fi
    exit $rc
fi

# result_exit RC: leave the marker for a forwarding RCC run, then exit.
result_exit() {
    if [ -n "$RESULT_TOKEN" ] && [ -n "${OUT:-}" ]; then
        echo "$RESULT_TOKEN $1" > "$OUT/.result" 2>/dev/null
        sync
    fi
    exit "$1"
}

# ---------------------------------------------------------------- the card
can_write() { : > "$1/ha_mmi/.write_test" 2>/dev/null && rm -f "$1/ha_mmi/.write_test"; }
if ! can_write "$CARD"; then
    for m in "$CARD" /fs/sda0 /fs/sdb0 /fs/sda1 /fs/sdb1 /net/mmx/fs/sda0 /net/mmx/fs/sdb0 /net/mmx/fs/sda1 /net/mmx/fs/sdb1; do
        [ -f "$m/ha_mmi/scripts/main.sh" ] || continue
        mount -uw "$m" 2>/dev/null
        if can_write "$m"; then CARD=$m; break; fi
    done
fi
if ! can_write "$CARD"; then
    echo "FAILED: the SD card ($CARD) is not writable"
    exit 1
fi

OUT=$CARD/ha_mmi
WORK=$OUT/work
LOG=$OUT/log.txt
mkdir -p "$WORK" "$OUT/backup" || { echo "FAILED: cannot create $WORK"; exit 1; }

. "$OUT/scripts/lib.sh" || { echo "FAILED: $OUT/scripts/lib.sh missing"; result_exit 1; }
. "$OUT/scripts/extras.sh" || { echo "FAILED: $OUT/scripts/extras.sh missing"; result_exit 1; }

# Run counter instead of a timestamp (the unit has no date command and its clock says 1970).
RUN=
[ -f "$OUT/.runs" ] && RUN=$(awk '{ print $1 + 1; exit }' "$OUT/.runs" 2>/dev/null)
[ -n "$RUN" ] || RUN=1
echo "$RUN" > "$OUT/.runs"

# The action is the first word of the first line that is not a comment and not an option.
ACTION=
if [ -f "$OUT/action.txt" ]; then
    ACTION=$(awk '{ sub(/\r$/, ""); sub(/#.*/, "") } NF && !/=/ { print $1; exit }' "$OUT/action.txt")
fi
[ -n "$ACTION" ] || ACTION=install

# action_opt KEY: value of a "KEY=value" option line in action.txt (blanks removed), or empty.
action_opt() {
    [ -f "$OUT/action.txt" ] || return 0
    awk -v k="$1" '{ sub(/\r$/, ""); sub(/#.*/, ""); gsub(/[ \t]/, "") }
         index($0, k "=") == 1 { print substr($0, length(k) + 2); exit }' "$OUT/action.txt"
}

log ""
log "================ run $RUN: action=$ACTION, installer $HA_MMI_VERSION, card=$CARD"
run_log uname -a
say "ha_mmi $HA_MMI_VERSION: $ACTION (log: ha_mmi/log.txt)"

find_cksum
log "cksum: ${CKSUM:-none, size comparison only}"

trap 'mounts_restore' EXIT

# ================================================================ install

# check_conf FILE: 0 if push_url and car_token look filled in.
check_conf() {
    cc_url=$(conf_get "$1" push_url)
    cc_tok=$(conf_get "$1" car_token)
    case $cc_url in
        https://*/*) ;;
        *) fail "push_url in $2 must be https://<your-ha>/api/ha_mmi/push (is: '$cc_url')"; return 1 ;;
    esac
    case $cc_url in
        *example.com*|*example.org*|*"<"*) fail "push_url in $2 is still the example; set your own address"; return 1 ;;
    esac
    case $cc_tok in
        ""|PASTE_*|*" "*) fail "car_token in $2 is empty or still the placeholder; paste the token from Home Assistant"; return 1 ;;
    esac
    if [ ${#cc_tok} -lt 20 ]; then
        fail "car_token in $2 is too short (${#cc_tok} characters); copy the whole token"
        return 1
    fi
    log "$2: push_url=$cc_url, car_id=$(conf_get "$1" car_id), car_token=<${#cc_tok} characters>"
    return 0
}

preflight_install() {
    say "1/5 checking unit and card"
    for f in "$LSD" "$TRC"; do
        [ -f "$f" ] || { fail "$f not found: is this an Audi MHI2 unit?"; return 1; }
    done
    for t in awk sed ksh grep; do
        ok=0
        for d in /proc/boot /bin /usr/bin /mnt/app/armle/usr/bin ${HA_MMI_PATH_PREFIX:-}; do
            [ -x "$d/$t" ] && ok=1
        done
        [ "$ok" = 1 ] || { fail "tool $t not found on the unit"; return 1; }
    done
    head1=$(awk 'NR == 1 { print; exit }' "$LSD")
    case $head1 in
        "#!"*) ;;
        *) fail "$LSD does not start with #!: unexpected file, not touching it"; return 1 ;;
    esac
    if ! ksh -n "$LSD" >> "$LOG" 2>&1; then
        fail "the unit's own $LSD does not pass ksh -n; not touching it"
        return 1
    fi
    for f in hamib ha_sensors.map start.sh; do
        [ -s "$CARD/hamib/$f" ] || { fail "card file hamib/$f missing (unzip the whole sd_installer.zip)"; return 1; }
    done
    if [ -f "$CARD/hamib/hamib.conf" ]; then
        check_conf "$CARD/hamib/hamib.conf" "hamib/hamib.conf on the card" || return 1
    elif [ -f "$DST/hamib.conf" ]; then
        say "no hamib.conf on the card: keeping the one already on the unit"
        check_conf "$DST/hamib.conf" "$DST/hamib.conf" || return 1
    else
        fail "hamib/hamib.conf missing on the card: copy hamib.conf.example to hamib.conf and fill it in"
        return 1
    fi
    return 0
}

# put_file SRC DSTFILE MODE text|bin: copy via DSTFILE.new + mv (same file system), verify.
put_file() {
    pf_new=$2.new
    rm -f "$pf_new"
    if [ "$4" = text ]; then
        strip_cr "$1" "$WORK/put.tmp" || return 1
        if [ -f "$2" ] && same_text "$WORK/put.tmp" "$2"; then
            chmod "$3" "$2"; log "unchanged: $2"; return 0
        fi
        cp "$WORK/put.tmp" "$pf_new" || return 1
        same_text "$WORK/put.tmp" "$pf_new" || { rm -f "$pf_new"; return 1; }
    else
        if [ -f "$2" ] && same_file "$1" "$2"; then
            chmod "$3" "$2"; log "unchanged: $2"; return 0
        fi
        cp "$1" "$pf_new" || return 1
        same_file "$1" "$pf_new" || { rm -f "$pf_new"; return 1; }
    fi
    chmod "$3" "$pf_new" || return 1
    mv -f "$pf_new" "$2" || return 1
    log "installed: $2 (mode $3)"
    return 0
}

install_daemon() {
    say "2/5 daemon files -> /mnt/ota/app/hamib"
    if ! mkdir -p "$DST" 2>> "$LOG" || ! : > "$DST/.write_test" 2>> "$LOG"; then
        mount_rw /mnt/ota
        mkdir -p "$DST" && : > "$DST/.write_test" || { fail "cannot write to $DST"; return 1; }
    fi
    rm -f "$DST/.write_test"
    hamib_running && HAMIB_WAS_RUNNING=1
    hamib_stop || { fail "cannot stop the running hamib"; return 1; }
    put_file "$CARD/hamib/hamib" "$DST/hamib" 755 bin || { fail "copying hamib"; return 1; }
    put_file "$CARD/hamib/start.sh" "$DST/start.sh" 755 text || { fail "copying start.sh"; return 1; }
    put_file "$CARD/hamib/ha_sensors.map" "$DST/ha_sensors.map" 644 text || { fail "copying ha_sensors.map"; return 1; }
    if [ -f "$CARD/hamib/hamib.conf" ]; then
        if [ -f "$DST/hamib.conf" ] && [ ! -f "$DST/hamib.conf.bak" ]; then
            strip_cr "$CARD/hamib/hamib.conf" "$WORK/conf.tmp"
            same_text "$WORK/conf.tmp" "$DST/hamib.conf" || cp "$DST/hamib.conf" "$DST/hamib.conf.bak"
        fi
        put_file "$CARD/hamib/hamib.conf" "$DST/hamib.conf" 600 text || { fail "copying hamib.conf"; return 1; }
    fi
    chmod 600 "$DST/hamib.conf" "$DST/hamib.conf.bak" 2>/dev/null
    v=$("$DST/hamib" --version 2>&1 | awk 'NR == 1')
    case $v in
        hamib*) say "   $v" ;;
        *) fail "the installed binary does not run ($DST/hamib --version: '$v')"; return 1 ;;
    esac
    if [ -f "$DST/off" ]; then
        say "   note: hamib is disabled (off switch present); use the enable action to turn it on"
    fi
    return 0
}

# patch_trace IN OUT REPORT: use.appender=telnet and uncomment the =full lines of TRACE_KEYS.
patch_trace() {
    awk -v keys="$TRACE_KEYS" -v rep="$3" '
    BEGIN { n = split(keys, K, " "); for (i = 1; i <= n; i++) want[K[i] "=full"] = 1 }
    {
        line = $0; cr = ""
        if (sub(/\r$/, "", line)) cr = "\r"
    }
    line ~ /^use\.appender=/ {
        app++
        v = substr(line, 14)
        if (("," v ",") ~ /,telnet,/) { print; next }
        old = v; print "use.appender=telnet" cr; chg++; next
    }
    substr(line, 1, 1) == "#" && (substr(line, 2) in want) && !(substr(line, 2) in seen) {
        seen[substr(line, 2)] = 1; print substr(line, 2) cr; chg++; next
    }
    (line in want) { seen[line] = 1 }
    { print }
    END {
        print "appender_lines=" app + 0 > rep
        print "changes=" chg + 0 > rep
        print "old_appender=" old > rep
        for (k in want) if (!(k in seen)) print "missing=" k > rep
    }' "$1" > "$2"
}

# trace_ok FILE: 0 if FILE has the appender and every =full line active.
trace_ok() {
    awk -v keys="$TRACE_KEYS" '
    BEGIN { n = split(keys, K, " "); for (i = 1; i <= n; i++) want[K[i] "=full"] = 1 }
    { sub(/\r$/, "") }
    /^use\.appender=/ { if (("," substr($0, 14) ",") ~ /,telnet,/) app = 1 }
    ($0 in want) { seen[$0] = 1 }
    END { for (k in want) if (!(k in seen)) exit 1; exit !app }' "$1"
}

install_tracer() {
    say "3/5 DSITracer (traceConfig.properties, patched in place)"
    patch_trace "$TRC" "$WORK/trace.new" "$WORK/trace.rep" || { fail "awk failed on $TRC"; return 1; }
    cat "$WORK/trace.rep" >> "$LOG"
    apps=$(conf_get "$WORK/trace.rep" appender_lines)
    chg=$(conf_get "$WORK/trace.rep" changes)
    if [ "$apps" != 1 ]; then
        fail "traceConfig.properties has $apps active use.appender lines (expected 1); not touching it"
        return 1
    fi
    if grep "^missing=" "$WORK/trace.rep" > /dev/null; then
        fail "traceConfig.properties lacks lines for: $(awk -F= '/^missing=/ { printf "%s ", $2 }' "$WORK/trace.rep")"
        return 1
    fi
    if [ "$(count_lines "$TRC")" != "$(count_lines "$WORK/trace.new")" ] ||
       [ "$(diff_lines "$TRC" "$WORK/trace.new")" != "$chg" ] || ! trace_ok "$WORK/trace.new"; then
        fail "the patched traceConfig.properties does not check out (see $WORK/trace.new)"
        return 1
    fi
    if [ "$chg" = 0 ] && [ -f "$TRACER_ON" ]; then
        say "   already set up (tracer on, telnet appender, 13 interfaces)"
        return 0
    fi
    mount_rw /mnt/app || { fail "cannot remount /mnt/app read-write"; return 1; }
    if [ ! -f "$TRACER_ON" ]; then
        : > "$TRACER_ON" || { fail "cannot create $TRACER_ON"; return 1; }
        echo "tracer_marker_created=1" >> "$STATE"
        say "   created dsitracer_activated"
    fi
    if [ "$chg" != 0 ]; then
        if [ ! -f "$TRC_BAK" ]; then
            cp "$TRC" "$TRC_BAK" && same_text "$TRC" "$TRC_BAK" || { fail "cannot save $TRC_BAK"; return 1; }
            say "   backup: traceConfig.properties.orig"
        fi
        cp "$TRC" "$OUT/backup/traceConfig.properties.before_run$RUN" 2>/dev/null
        if ! write_in_place "$WORK/trace.new" "$TRC"; then
            write_in_place "$TRC_BAK" "$TRC"
            fail "writing traceConfig.properties failed; the backup was put back"
            return 1
        fi
        say "   $chg line(s) changed: use.appender=telnet, =full interfaces on"
    fi
    return 0
}

install_autostart() {
    say "4/5 autostart line in lsd.sh"
    n=$(grep -c "$HAMIB_START" "$LSD")
    if [ "$n" = 1 ]; then
        say "   already present (line $(grep -n "$HAMIB_START" "$LSD" | awk -F: '{ print $1 }'))"
        lsd_backup_if_missing || return 1
        return 0
    fi
    # remove any duplicate (n > 1) first, then insert exactly one line
    awk -v pat="$HAMIB_START" 'index($0, pat) == 0' "$LSD" > "$WORK/lsd.clean"
    awk -v line="$HAMIB_LINE" '
    { a[NR] = $0 }
    END {
        for (i = 1; i <= NR; i++) if (a[i] ~ /^##[ \t]*Path setup:/) { p = i; break }
        if (p) {
            j = p
            while (j < NR && a[j + 1] ~ /^##/) j++
            while (j < NR && a[j + 1] ~ /^waitfor[ \t]/) j++    # a pack-added waitfor stays first
            at = j
        } else if (a[1] ~ /^#!/) at = 1
        else exit 3
        for (i = 1; i <= NR; i++) { print a[i]; if (i == at) print line }
    }' "$WORK/lsd.clean" > "$WORK/lsd.new"
    rc=$?
    [ "$rc" = 0 ] || { fail "no place to insert the line in lsd.sh (awk rc $rc)"; return 1; }
    if [ "$(count_lines "$WORK/lsd.new")" != "$(($(count_lines "$WORK/lsd.clean") + 1))" ] ||
       [ "$(grep -c "$HAMIB_START" "$WORK/lsd.new")" != 1 ]; then
        fail "the new lsd.sh does not check out (see $WORK/lsd.new)"
        return 1
    fi
    if ! ksh -n "$WORK/lsd.new" >> "$LOG" 2>&1; then
        fail "the new lsd.sh fails ksh -n; lsd.sh not changed"
        return 1
    fi
    mount_rw /mnt/app || { fail "cannot remount /mnt/app read-write"; return 1; }
    if [ "$n" = 0 ]; then
        if [ ! -f "$LSD_BAK" ]; then
            cp "$LSD" "$LSD_BAK" && same_text "$LSD" "$LSD_BAK" || { fail "cannot save $LSD_BAK"; return 1; }
            say "   backup: lsd.sh.pre_hamib"
        fi
    else
        lsd_backup_if_missing || return 1
    fi
    cp "$LSD" "$OUT/backup/lsd.sh.before_run$RUN" 2>/dev/null
    if ! write_in_place "$WORK/lsd.new" "$LSD"; then
        write_in_place "$WORK/lsd.clean" "$LSD"
        fail "writing lsd.sh failed; restored the previous content"
        return 1
    fi
    say "   added at line $(grep -n "$HAMIB_START" "$LSD" | awk -F: '{ print $1 }')"
    return 0
}

# A unit set up by hand may have the line but no backup: the backup is lsd.sh without our line.
lsd_backup_if_missing() {
    [ -f "$LSD_BAK" ] && return 0
    awk -v pat="$HAMIB_START" 'index($0, pat) == 0' "$LSD" > "$WORK/lsd.pre"
    mount_rw /mnt/app || { fail "cannot remount /mnt/app read-write"; return 1; }
    cp "$WORK/lsd.pre" "$LSD_BAK" && chmod 755 "$LSD_BAK" || { fail "cannot save $LSD_BAK"; return 1; }
    say "   backup created: lsd.sh.pre_hamib (lsd.sh without the hamib line)"
    return 0
}

# ---------------------------------------------------------------- HMI module

HMI_CARD_JAR=$CARD/hamib/HamibMenu.jar

# hmi_settings: the active lines of hmi.conf on one line ("mode=on row_style=submenu").
hmi_settings() {
    [ -f "$HMI_CONF" ] || return 0
    awk '{ sub(/\r$/, ""); sub(/#.*/, ""); gsub(/[ \t]/, "") } $0 != "" { printf "%s%s", s, $0; s = " " }' "$HMI_CONF" 2>/dev/null
}

# hmi_left_note: after a skip, say what stays on the unit from an earlier install.
hmi_left_note() {
    [ -f "$HMI_JAR" ] || return 0
    say "   note: HamibMenu.jar from an earlier install stays in jars/ ($(cksum_of "$HMI_JAR"));"
    say "   the uninstall action removes it, hmi_off switches it off"
}

install_hmi() {
    say "5/5 HMI module (Home Assistant menu in the car)"
    ih_opt=$(action_opt hmi_module)
    case $ih_opt in
        no|off|0|false)
            say "   skipped: hmi_module=$ih_opt in ha_mmi/action.txt"
            hmi_left_note
            return 0 ;;
    esac
    if [ ! -s "$HMI_CARD_JAR" ]; then
        say "   skipped: hamib/HamibMenu.jar is not on the card (the bridge works without it)"
        hmi_left_note
        return 0
    fi
    ih_jxe=$(size_of "$HMI_JXE")
    log "firmware guard: /ifs/lsd.jxe ${ih_jxe:-missing}, module built for $HMI_JXE_SIZE"
    if [ "$ih_jxe" != "$HMI_JXE_SIZE" ]; then
        say "   skipped: this firmware is not K3346, the only one the module is built for"
        say "   (/ifs/lsd.jxe: ${ih_jxe:-missing}${ih_jxe:+ bytes}, expected $HMI_JXE_SIZE); the bridge works without it"
        hmi_left_note
        return 0
    fi
    [ -d "$JARS_DIR" ] || { fail "$JARS_DIR not found: unexpected HMI layout, module not installed"; return 1; }
    if [ -f "$HMI_JAR" ] && same_file "$HMI_CARD_JAR" "$HMI_JAR"; then
        say "   HamibMenu.jar already installed ($(cksum_of "$HMI_JAR"))"
    else
        mount_rw /mnt/app || { fail "cannot remount /mnt/app read-write"; return 1; }
        if [ -f "$HMI_JAR" ]; then
            cp "$HMI_JAR" "$OUT/backup/HamibMenu.jar.before_run$RUN" 2>/dev/null
            if ! mkdir -p "$JARS_OFF" || ! cp "$HMI_JAR" "$JARS_OFF/HamibMenu.jar.prev" ||
               ! same_file "$HMI_JAR" "$JARS_OFF/HamibMenu.jar.prev"; then
                fail "cannot keep a copy of the previous HamibMenu.jar in $JARS_OFF; not replaced"
                return 1
            fi
            say "   previous jar kept: jars_off/HamibMenu.jar.prev ($(cksum_of "$JARS_OFF/HamibMenu.jar.prev"))"
        fi
        put_file "$HMI_CARD_JAR" "$HMI_JAR" 644 bin || { fail "copying HamibMenu.jar to $JARS_DIR"; return 1; }
        same_file "$HMI_CARD_JAR" "$HMI_JAR" || { fail "HamibMenu.jar in $JARS_DIR differs from the card's copy"; return 1; }
        say "   installed: jars/HamibMenu.jar ($(cksum_of "$HMI_JAR"))"
    fi
    if [ -f "$HMI_CONF" ]; then
        say "   hmi.conf kept (your settings): $(hmi_settings)"
    else
        printf 'mode=on\nrow_style=submenu\n' > "$HMI_CONF" 2>> "$LOG" &&
            [ "$(conf_get "$HMI_CONF" mode)" = on ] || { fail "cannot write $HMI_CONF"; return 1; }
        say "   hmi.conf written: mode=on row_style=submenu"
    fi
    [ -f "$HMI_OFF" ] && say "   note: the module is switched off (hmi_off file); the hmi_on action turns it on"
    return 0
}

# do_install: the steps, then hamib is started again if the install stopped a running one
# (the bridge keeps working until the MMI restarts; a new HMI module needs the restart).
do_install() {
    HAMIB_WAS_RUNNING=
    do_install_steps
    di_rc=$?
    if [ -n "$HAMIB_WAS_RUNNING" ] && ! hamib_running; then
        if hamib_start; then say "   hamib started again"; else say "   hamib not started again: it starts at the next MMI start"; fi
    fi
    return $di_rc
}

do_install_steps() {
    preflight_install || return 1
    install_daemon || return 1
    if [ ! -f "$STATE" ]; then
        echo "installer=$HA_MMI_VERSION" > "$STATE"
        # The tracer marker already there: keep it at uninstall, unless this unit was set up
        # by hand for hamib (marker + patched traceConfig + our lsd.sh line).
        if [ -f "$TRACER_ON" ]; then
            if trace_ok "$TRC" && grep "$HAMIB_START" "$LSD" > /dev/null; then
                echo "tracer_marker_created=1" >> "$STATE"
            else
                echo "tracer_marker_created=0" >> "$STATE"
            fi
        fi
    fi
    install_tracer || return 1
    install_autostart || return 1
    install_hmi || return 1
    sync
    return 0
}

# ================================================================ uninstall

do_uninstall() {
    for f in "$LSD" "$TRC"; do
        [ -f "$f" ] || { fail "$f not found: is this an Audi MHI2 unit?"; return 1; }
    done
    say "1/5 stopping hamib"
    hamib_stop || fail "cannot stop hamib (continuing)"
    created=
    [ -f "$STATE" ] && created=$(conf_get "$STATE" tracer_marker_created)

    say "2/5 removing the lsd.sh line"
    n=$(grep -c "$HAMIB_START" "$LSD")
    if [ "$n" = 0 ]; then
        say "   not present"
    else
        awk -v pat="$HAMIB_START" 'index($0, pat) == 0' "$LSD" > "$WORK/lsd.new"
        if [ "$(count_lines "$WORK/lsd.new")" != "$(($(count_lines "$LSD") - n))" ] ||
           ! ksh -n "$WORK/lsd.new" >> "$LOG" 2>&1; then
            fail "lsd.sh without the line does not check out; lsd.sh not changed"
        elif mount_rw /mnt/app; then
            cp "$LSD" "$OUT/backup/lsd.sh.before_run$RUN" 2>/dev/null
            if write_in_place "$WORK/lsd.new" "$LSD"; then
                say "   removed ($n line)"
            else
                fail "writing lsd.sh failed"
            fi
        else
            fail "cannot remount /mnt/app read-write"
        fi
    fi
    if [ -f "$LSD_BAK" ] && [ "$(grep -c "$HAMIB_START" "$LSD")" = 0 ]; then
        if same_text "$LSD" "$LSD_BAK"; then
            mount_rw /mnt/app && rm -f "$LSD_BAK" && log "lsd.sh equals lsd.sh.pre_hamib: backup removed"
        else
            say "   lsd.sh differs from lsd.sh.pre_hamib (changed by something else since): backup kept"
        fi
    fi

    say "3/5 DSITracer back to the original"
    if [ -f "$TRC_BAK" ]; then
        if same_text "$TRC" "$TRC_BAK"; then
            mount_rw /mnt/app && rm -f "$TRC_BAK"
            say "   already original"
        elif mount_rw /mnt/app && write_in_place "$TRC_BAK" "$TRC"; then
            rm -f "$TRC_BAK"
            say "   traceConfig.properties restored from .orig"
        else
            fail "restoring traceConfig.properties from .orig"
        fi
    elif trace_ok "$TRC"; then
        # No backup (set up by hand): re-comment our lines, appender back to the stock "client".
        awk -v keys="$TRACE_KEYS" '
        BEGIN { n = split(keys, K, " "); for (i = 1; i <= n; i++) want[K[i] "=full"] = 1 }
        { line = $0; cr = ""; if (sub(/\r$/, "", line)) cr = "\r" }
        line == "use.appender=telnet" { print "use.appender=client" cr; next }
        (line in want) { print "#" line cr; next }
        { print }' "$TRC" > "$WORK/trace.undo"
        if [ "$(count_lines "$TRC")" = "$(count_lines "$WORK/trace.undo")" ] &&
           mount_rw /mnt/app && write_in_place "$WORK/trace.undo" "$TRC"; then
            say "   no .orig backup: lines re-commented, use.appender=client"
        else
            fail "undoing the traceConfig.properties changes"
        fi
    else
        say "   nothing to undo"
    fi
    if [ -f "$TRACER_ON" ]; then
        if [ "$created" = 0 ]; then
            say "   dsitracer_activated kept (it existed before the install)"
        elif mount_rw /mnt/app && rm -f "$TRACER_ON"; then
            say "   dsitracer_activated removed"
        else
            fail "removing $TRACER_ON"
        fi
    fi

    say "4/5 HMI module out of the HMI's jars/ folder"
    if [ -f "$HMI_JAR" ]; then
        # moved, not deleted: jars_off/ is not on the class path, the stock Car menu is back
        # from the next MMI start, and the jar can be put back by hand
        if mount_rw /mnt/app && mkdir -p "$JARS_OFF" && mv -f "$HMI_JAR" "$JARS_OFF/HamibMenu.jar" &&
           [ ! -f "$HMI_JAR" ]; then
            say "   HamibMenu.jar moved to jars_off/ (stock Car menu from the next MMI start)"
        else
            fail "moving $HMI_JAR out of jars/"
        fi
    else
        say "   not installed"
    fi
    [ -f "$HMI_CONF" ] && log "hmi.conf ($(hmi_settings)) goes with $DST"

    say "5/5 removing /mnt/ota/app/hamib (with hmi.conf)"
    if [ -d "$DST" ]; then
        rm -rf "$DST" 2>> "$LOG" || { mount_rw /mnt/ota && rm -rf "$DST"; }
        if [ -d "$DST" ]; then fail "cannot remove $DST"; else say "   removed"; fi
    else
        say "   not present"
    fi
    sync
    [ "$FAILS" = 0 ]
}

# ================================================================ status / enable / disable / check

S=$OUT/status.txt
sec() { echo "" >> "$S"; echo "===== $1" >> "$S"; }
srun() { echo "\$ $*" >> "$S"; "$@" >> "$S" 2>&1; }

do_status() {
    : > "$S"
    echo "ha_mmi status, installer $HA_MMI_VERSION, run $RUN" >> "$S"
    srun uname -a
    sec "daemon files"
    srun ls -l "$DST"
    [ -x "$DST/hamib" ] && srun "$DST/hamib" --version
    if [ -f "$DST/hamib.conf" ]; then
        sec "hamib.conf (token hidden)"
        awk '{ sub(/\r$/, "") } /^car_token=/ { print "car_token=<" length(substr($0, 11)) " characters>"; next } { print }' "$DST/hamib.conf" >> "$S"
    fi
    sec "autostart (lsd.sh)"
    grep -n "$HAMIB_START" "$LSD" >> "$S" 2>&1 || echo "no hamib line in lsd.sh" >> "$S"
    srun ls -l "$LSD" "$LSD_BAK"
    sec "DSITracer"
    srun ls -l "$TRACER_ON" "$TRC" "$TRC_BAK"
    grep -n "^use.appender" "$TRC" >> "$S" 2>&1
    for k in $TRACE_KEYS; do
        if grep "^$k=full" "$TRC" > /dev/null; then echo "on   $k" >> "$S"; else echo "OFF  $k" >> "$S"; fi
    done
    sec "off switches"
    [ -f "$DST/off" ] && echo "$DST/off present: hamib DISABLED" >> "$S"
    for c in /fs/sda0 /fs/sda1 /fs/sdb0 /fs/sdb1 /fs/usb0; do
        [ -f "$R$c/hamib_off" ] && echo "$c/hamib_off present: hamib DISABLED while this medium is inserted" >> "$S"
    done
    sec "HMI module"
    st_jxe=$(size_of "$HMI_JXE")
    st_fw=no
    [ "$st_jxe" = "$HMI_JXE_SIZE" ] && st_fw=yes
    echo "/ifs/lsd.jxe: ${st_jxe:-missing}${st_jxe:+ bytes}; module built for $HMI_JXE_SIZE (K3346): match $st_fw" >> "$S"
    srun ls -l "$HMI_JAR" "$JARS_OFF"
    st_hmi=no
    if [ -f "$HMI_JAR" ]; then
        st_hmi="yes ($(cksum_of "$HMI_JAR"))"
        echo "HamibMenu.jar: $(cksum_of "$HMI_JAR")" >> "$S"
    fi
    if [ -f "$HMI_CONF" ]; then
        echo "hmi.conf:" >> "$S"
        awk '{ sub(/\r$/, ""); print "    " $0 }' "$HMI_CONF" >> "$S"
    else
        echo "no hmi.conf (the module then only logs: mode probe)" >> "$S"
    fi
    st_off=
    [ -f "$HMI_OFF" ] && { echo "$HMI_OFF present: module OFF (stock Car menu)" >> "$S"; st_off=" (hmi_off)"; }
    for c in $HMI_OFF_MEDIA; do
        [ -f "$R$c/hamib_hmi_off" ] && echo "$c/hamib_hmi_off present: module OFF when this medium is in at the MMI start" >> "$S"
    done
    # the first line of the log says what the module decided at the MMI start
    st_start=
    [ -f "$HMI_LOG" ] && st_start=$(awk '/ start, hmi / { sub(/\r$/, ""); print; exit }' "$HMI_LOG" 2>/dev/null)
    [ -n "$st_start" ] || { [ -f "$HMI_LOG.1" ] && st_start=$(awk '/ start, hmi / { sub(/\r$/, ""); print; exit }' "$HMI_LOG.1" 2>/dev/null); }
    echo "start line: ${st_start:-none in $HMI_LOG (module not loaded since the MMI start, or log rotated)}" >> "$S"
    sec "$HMI_LOG (last 40 lines, positions hidden)"
    # the module logs the position it writes; the card gets no coordinates
    if [ -f "$HMI_LOG" ]; then
        awk '{ sub(/\r$/, ""); sub(/ lat=.*/, " lat=<hidden>"); a[NR % 40] = $0 }
             END { s = NR > 40 ? NR - 39 : 1; for (i = s; i <= NR; i++) print a[i % 40] }' "$HMI_LOG" >> "$S" 2>&1
    else
        echo "no $HMI_LOG" >> "$S"
    fi
    sec "process"
    pidin ar 2>/dev/null | grep "[h]amib" >> "$S" 2>&1 || echo "hamib not running" >> "$S"
    sec "/tmp/hamib_status"
    cat "$R/tmp/hamib_status" >> "$S" 2>&1
    sec "/tmp/hamib.log (last 80 lines)"
    if [ -f "$R/tmp/hamib.log" ]; then
        awk '{ a[NR % 80] = $0 } END { s = NR > 80 ? NR - 79 : 1; for (i = s; i <= NR; i++) print a[i % 80] }' "$R/tmp/hamib.log" >> "$S" 2>&1
    else
        echo "no /tmp/hamib.log" >> "$S"
    fi
    sec "network"
    srun ifconfig -a
    srun netstat -rn
    echo "\$ netstat -an | grep LISTEN" >> "$S"
    netstat -an 2>&1 | grep -i listen >> "$S"
    sec "end"
    sync

    inst=no; run=no; st=
    [ -x "$DST/hamib" ] && [ "$(grep -c "$HAMIB_START" "$LSD")" -ge 1 ] && trace_ok "$TRC" && inst=yes
    hamib_running && run=yes
    [ -f "$R/tmp/hamib_status" ] && st=$(conf_get "$R/tmp/hamib_status" state)
    say "installed: $inst, running: $run, state: ${st:-unknown}"
    [ -f "$DST/off" ] && say "hamib is DISABLED (off switch)"
    st_conf=$(hmi_settings)
    say "hmi module: $st_hmi$st_off, firmware K3346: $st_fw, hmi.conf: ${st_conf:-none}"
    [ -n "$st_start" ] && say "hmi log: ${st_start#* }"
    say "details: ha_mmi/status.txt"
    return 0
}

do_disable() {
    [ -d "$DST" ] || { fail "hamib is not installed ($DST missing)"; return 1; }
    if [ ! -f "$DST/off" ]; then
        : > "$DST/off" 2>> "$LOG" || { mount_rw /mnt/ota && : > "$DST/off"; }
    fi
    [ -f "$DST/off" ] || { fail "cannot create $DST/off"; return 1; }
    say "off switch set: hamib will not start"
    hamib_stop || { fail "cannot stop the running hamib"; return 1; }
    say "hamib is not running"
    return 0
}

do_enable() {
    [ -d "$DST" ] || { fail "hamib is not installed ($DST missing)"; return 1; }
    if [ -f "$DST/off" ]; then
        rm -f "$DST/off" 2>> "$LOG" || { mount_rw /mnt/ota && rm -f "$DST/off"; }
    fi
    [ -f "$DST/off" ] && { fail "cannot remove $DST/off"; return 1; }
    say "off switch removed: hamib starts with the next MMI start"
    [ -f "$CARD/hamib_off" ] && say "note: this card has a hamib_off file, which also blocks hamib while inserted"
    return 0
}

do_hmi_off() {
    [ -d "$DST" ] || { fail "hamib is not installed ($DST missing)"; return 1; }
    if [ ! -f "$HMI_OFF" ]; then
        : > "$HMI_OFF" 2>> "$LOG" || { mount_rw /mnt/ota && : > "$HMI_OFF"; }
    fi
    [ -f "$HMI_OFF" ] || { fail "cannot create $HMI_OFF"; return 1; }
    say "HMI module off switch set: stock Car menu from the next MMI start (the jar stays installed)"
    [ -f "$HMI_JAR" ] || say "note: HamibMenu.jar is not installed anyway"
    return 0
}

do_hmi_on() {
    [ -d "$DST" ] || { fail "hamib is not installed ($DST missing)"; return 1; }
    if [ -f "$HMI_OFF" ]; then
        rm -f "$HMI_OFF" 2>> "$LOG" || { mount_rw /mnt/ota && rm -f "$HMI_OFF"; }
    fi
    [ -f "$HMI_OFF" ] && { fail "cannot remove $HMI_OFF"; return 1; }
    say "HMI module off switch removed: the module runs from the next MMI start"
    if [ ! -f "$HMI_CONF" ]; then
        printf 'mode=on\nrow_style=submenu\n' > "$HMI_CONF" 2>> "$LOG" || { fail "cannot write $HMI_CONF"; return 1; }
        say "hmi.conf written: mode=on row_style=submenu"
    elif [ "$(conf_get "$HMI_CONF" mode)" != on ]; then
        say "note: hmi.conf has no mode=on ($(hmi_settings)): the module adds no menu"
    fi
    [ -f "$HMI_JAR" ] || say "note: HamibMenu.jar is not installed: run the install action"
    for c in $HMI_OFF_MEDIA; do
        [ -f "$R$c/hamib_hmi_off" ] && say "note: $c/hamib_hmi_off also keeps the module off while that medium is in"
    done
    return 0
}

do_check() {
    [ -x "$DST/hamib" ] || { fail "hamib is not installed"; return 1; }
    say "one test push to Home Assistant (up to ~30 s)..."
    "$DST/hamib" -c "$DST/hamib.conf" check > "$OUT/check.txt" 2>&1
    rc=$?
    awk '{ sub(/\r$/, "") } NR <= 6' "$OUT/check.txt" | while read -r l; do say "   $l"; done
    [ "$rc" = 0 ] || { fail "test push failed (rc $rc), see ha_mmi/check.txt"; return 1; }
    say "test push accepted"
    return 0
}

# ================================================================ dispatch

case $ACTION in
    install)         do_install ;;
    uninstall)       do_uninstall ;;
    status)          do_status ;;
    disable)         do_disable ;;
    enable)          do_enable ;;
    hmi_off)         do_hmi_off ;;
    hmi_on)          do_hmi_on ;;
    check)           do_check ;;
    usb_eth_install) do_usb_eth_install ;;
    usb_eth_restore) do_usb_eth_restore ;;
    diag)            do_diag ;;
    ssh_harden)      do_ssh_harden ;;
    ssh_unharden)    do_ssh_unharden ;;
    *)               fail "unknown action '$ACTION' in ha_mmi/action.txt" ;;
esac

mounts_restore
rm -f "$WORK"/*.tmp
sync
if [ "$FAILS" = 0 ]; then
    case $ACTION in
        install|uninstall|usb_eth_install|usb_eth_restore)
            say "ALL OK. Now restart the MMI: both rocker switches up + press the rotary knob." ;;
        enable|disable|hmi_on|hmi_off)
            say "ALL OK. The change applies from the next MMI start (or restart it now: both rocker switches up + press the rotary knob)." ;;
        *)
            say "ALL OK." ;;
    esac
    result_exit 0
fi
say "($FAILS problem(s); details in ha_mmi/log.txt. Nothing was left half-written.)"
say "FAILED: $FIRST_FAIL"
result_exit 1
