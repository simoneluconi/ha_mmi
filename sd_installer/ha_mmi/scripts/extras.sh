# ha_mmi SD installer: optional extras (docs/EXTRAS.md). Sourced by main.sh.
#
#   usb_eth_install   teach usblauncher an ASIX AX88772-family USB Ethernet adapter
#   usb_eth_restore   put the usblauncher configs back (.stock copies)
#   diag              read-only USB / network diagnosis -> <card>/ha_mmi/diag.txt
#   ssh_harden        make the M.I.B. sshd key-only (PasswordAuthentication no, ...)
#   ssh_unharden      undo ssh_harden

# ================================================================ USB Ethernet

USBL_MAIN=$R/mnt/system/etc/usblauncher.lua
USBL_OTG=$R/mnt/system/etc/usblauncher_otg.lua
USB_IDS_FILE=$CARD/ha_mmi/usb_eth_ids.txt
# IDs the stock devnp-asix.so lists as AX88772 family (its own device table), which the stock
# 2001:1a02 rule (phy_88772=0 ...) fits. 0b95:772b is tested; the others are untested.
USB_ALLOWED="0b95:772b 0b95:7720 0b95:772a"

# usb_ids: the requested VID:PID list (lowercase), default 0b95:772b.
usb_ids() {
    ui=
    if [ -f "$USB_IDS_FILE" ]; then
        ui=$(awk '{ sub(/\r$/, ""); sub(/#.*/, ""); $0 = tolower($0) }
                  $1 ~ /^[0-9a-f][0-9a-f][0-9a-f][0-9a-f]:[0-9a-f][0-9a-f][0-9a-f][0-9a-f]$/ { printf "%s ", $1 }' "$USB_IDS_FILE")
    fi
    [ -n "$ui" ] || ui="0b95:772b"
    echo "$ui"
}

# usb_rule_present FILE VID PID
usb_rule_present() { grep -i "device(0x$2, *0x$3)" "$1" > /dev/null; }

# usb_patch_one FILE: add one device() block per missing ID before "-- ASIX AX88178".
usb_patch_one() {
    F=$1
    NAME=${F##*/}
    if [ ! -f "$F" ]; then
        say "   $NAME: not on this unit, skipped"
        return 2
    fi
    missing=
    for id in $IDS; do
        usb_rule_present "$F" "${id%%:*}" "${id##*:}" && { say "   $NAME: rule for $id already present"; continue; }
        missing="$missing $id"
    done
    [ -n "$missing" ] || return 0
    anchors=$(grep -c '^-- ASIX AX88178' "$F")
    if [ "$anchors" != 1 ]; then
        say "   $NAME: anchor '-- ASIX AX88178' found $anchors times (need 1), skipped"
        return 2
    fi
    if ! grep 'device(0x2001, 0x1a02)' "$F" > /dev/null; then
        say "   $NAME: stock 2001:1a02 rule not found (template), skipped"
        return 2
    fi
    # The template: the stock 2001:1a02 block, from its device( line to the first "};".
    awk '/^device\(0x2001, 0x1a02\)/ { on = 1 } on { print } on && /^};/ { exit }' "$F" > "$WORK/usb_tpl.lua"
    tl=$(count_lines "$WORK/usb_tpl.lua")
    if [ "$tl" -lt 3 ] || [ "$tl" -gt 12 ] || ! grep 'devnp-asix.so' "$WORK/usb_tpl.lua" > /dev/null; then
        fail "$NAME: the 2001:1a02 template block looks wrong ($tl lines)"
        return 1
    fi
    : > "$WORK/usb_block.lua"
    for id in $missing; do
        v=${id%%:*}; p=${id##*:}
        echo "-- ha_mmi usb_eth: $id (copy of the stock 2001:1a02 AX88772B rule)" >> "$WORK/usb_block.lua"
        sed "s/device(0x2001, 0x1a02)/device(0x$v, 0x$p)/" "$WORK/usb_tpl.lua" >> "$WORK/usb_block.lua"
        echo "" >> "$WORK/usb_block.lua"
    done
    awk -v blk="$WORK/usb_block.lua" '
        /^-- ASIX AX88178/ { while ((getline l < blk) > 0) print l }
        { print }' "$F" > "$WORK/$NAME.new"
    L0=$(count_lines "$F"); LB=$(count_lines "$WORK/usb_block.lua"); L1=$(count_lines "$WORK/$NAME.new")
    D0=$(grep -c '^device(' "$F"); D1=$(grep -c '^device(' "$WORK/$NAME.new")
    nm=0; for id in $missing; do nm=$((nm + 1)); done
    log "$NAME: lines $L0 + $LB = $L1? device() rules $D0 + $nm = $D1?"
    if [ $((L0 + LB)) -ne "$L1" ] || [ $((D0 + nm)) -ne "$D1" ]; then
        fail "$NAME: the new file does not check out (see $WORK/$NAME.new)"
        return 1
    fi
    for id in $missing; do
        usb_rule_present "$WORK/$NAME.new" "${id%%:*}" "${id##*:}" || { fail "$NAME: rule $id missing in the new file"; return 1; }
    done
    mount_rw /mnt/system || { fail "cannot remount /mnt/system read-write"; return 1; }
    if [ ! -f "$F.stock" ]; then
        cp "$F" "$F.stock" && same_text "$F" "$F.stock" || { fail "cannot save $F.stock"; return 1; }
        say "   $NAME: backup $NAME.stock"
    fi
    cp "$F" "$OUT/backup/$NAME.before_run$RUN" 2>/dev/null
    if ! write_in_place "$WORK/$NAME.new" "$F"; then
        write_in_place "$F.stock" "$F"
        fail "$NAME: writing failed, the stock copy was put back"
        return 1
    fi
    say "   $NAME: added$missing"
    return 0
}

do_usb_eth_install() {
    IDS=
    for id in $(usb_ids); do
        case " $USB_ALLOWED " in
            *" $id "*) IDS="$IDS $id" ;;
            *) fail "$id is not in the AX88772 family of the stock driver (allowed: $USB_ALLOWED)" ;;
        esac
    done
    [ "$FAILS" = 0 ] || return 1
    say "USB Ethernet rules for:$IDS"
    usb_patch_one "$USBL_MAIN"; rc_main=$?
    usb_patch_one "$USBL_OTG"
    [ "$FAILS" = 0 ] || return 1
    [ "$rc_main" = 0 ] || { fail "usblauncher.lua (the main instance, where the adapter shows up) was not patched"; return 1; }
    say "   then: plug the adapter in; the MMI takes 172.16.250.248/24, give the PC 172.16.250.1/24"
    return 0
}

do_usb_eth_restore() {
    for F in "$USBL_MAIN" "$USBL_OTG"; do
        NAME=${F##*/}
        if [ ! -f "$F.stock" ]; then
            say "   $NAME: no .stock copy, nothing to restore"
            continue
        fi
        if same_text "$F" "$F.stock"; then
            mount_rw /mnt/system && rm -f "$F.stock"
            say "   $NAME: already the stock file"
            continue
        fi
        mount_rw /mnt/system || { fail "cannot remount /mnt/system read-write"; return 1; }
        cp "$F" "$OUT/backup/$NAME.before_run$RUN" 2>/dev/null
        if write_in_place "$F.stock" "$F"; then
            rm -f "$F.stock"
            say "   $NAME: restored"
        else
            fail "$NAME: restoring the stock copy failed"
        fi
    done
    [ "$FAILS" = 0 ]
}

# ================================================================ diagnosis (read-only)

O=$OUT/diag.txt
drun() { echo "===== $*" >> "$O"; "$@" >> "$O" 2>&1; echo "" >> "$O"; }
dsec() { echo "===== $1" >> "$O"; }

do_diag() {
    : > "$O"
    dsec "host"; uname -a >> "$O" 2>&1; echo "card=$CARD" >> "$O"
    drun ls -ld /etc /mnt/system/etc /etc/scripts
    drun ls -l "$USBL_MAIN" "$USBL_MAIN.stock" "$USBL_OTG" "$USBL_OTG.stock" /lib/dll/devnp-asix.so /etc/scripts/extnet.sh
    dsec "ASIX / ha_mmi rules in the usblauncher configs"
    grep -n -i -e '0x0b95' -e 'ha_mmi' -e 'usb_eth' "$USBL_MAIN" "$USBL_OTG" >> "$O" 2>&1; echo "" >> "$O"
    dsec "usb processes"
    pidin ar 2>/dev/null | grep -i -e usb -e io-pkt -e extnet -e dhcp >> "$O" 2>&1; echo "" >> "$O"
    dsec "pps usb devices"
    for d in /pps/qnx/device /pps/qnx/driver /pps/qnx/mount; do
        [ -d "$d" ] || continue
        echo "--- $d" >> "$O"; ls "$d" >> "$O" 2>&1
        for f in "$d"/*; do
            [ -f "$f" ] || continue
            echo "--- $f" >> "$O"; cat "$f" >> "$O" 2>&1
        done
    done
    echo "" >> "$O"
    dsec "usb"; usb -v >> "$O" 2>&1 || usb >> "$O" 2>&1; echo "" >> "$O"
    drun ifconfig -a
    drun netstat -rn
    dsec "listening sockets"; netstat -an 2>&1 | grep -i listen >> "$O"; echo "" >> "$O"
    dsec "sloginfo: usb / network (last 80 matching lines)"
    sloginfo 2>/dev/null | grep -i -e asix -e extnet -e usblaunch -e en0 -e 0b95 -e devnp -e ecm0 -e dhcp |
        awk '{ a[NR % 80] = $0 } END { s = NR > 80 ? NR - 79 : 1; for (i = s; i <= NR; i++) print a[i % 80] }' >> "$O"
    dsec "end"
    sync
    say "diagnosis written to ha_mmi/diag.txt (read-only, nothing changed)"
    return 0
}

# ================================================================ SSH hardening (M.I.B. sshd)

SSH_DIR=$R/mnt/app/eso/hmi/engdefs/scripts/ssh
SSH_CFG=$SSH_DIR/etc/sshd_config
SSH_BAK=$SSH_CFG.orig
SSH_BIN=$SSH_DIR/usr/sbin/sshd
ROOT_KEYS=$R/mnt/app/root/.ssh/authorized_keys
SSH_MARK="# ha_mmi ssh_harden"

# sshd_test FILE: the M.I.B. sshd's own syntax check (same libraries as its start_sshd wrapper).
sshd_test() {
    (
        LD_LIBRARY_PATH=/mnt/app/root/lib-target:/eso/lib:/mnt/app/usr/lib:/mnt/app/armle/lib:/mnt/app/armle/lib/dll:/mnt/app/armle/usr/lib:$SSH_DIR/usr/lib
        LD_LIBRARY_PATH=$LD_LIBRARY_PATH:/net/mmx/mnt/app/root/lib-target:/net/mmx/eso/lib:/net/mmx/mnt/app/usr/lib:/net/mmx/mnt/app/armle/lib:/net/mmx/mnt/app/armle/lib/dll:/net/mmx/mnt/app/armle/usr/lib
        export LD_LIBRARY_PATH
        "$SSH_BIN" -t -f "$1"
    ) >> "$LOG" 2>&1
}

ssh_hardened() {   # FILE: 0 if our block is there
    grep "^$SSH_MARK" "$1" > /dev/null
}

do_ssh_harden() {
    [ -f "$SSH_CFG" ] || { fail "$SSH_CFG not found: is the M.I.B. SSHD installed?"; return 1; }
    [ -x "$SSH_BIN" ] || { fail "$SSH_BIN not found or not executable"; return 1; }
    if ssh_hardened "$SSH_CFG"; then
        say "sshd is already key-only (ha_mmi block present)"
        return 0
    fi
    nk=0
    [ -f "$ROOT_KEYS" ] && nk=$(awk '$1 ~ /^(ssh-|ecdsa-|sk-)/ || $2 ~ /^(ssh-|ecdsa-|sk-)/ { n++ } END { print n + 0 }' "$ROOT_KEYS")
    if [ "$nk" = 0 ]; then
        fail "no public key in /mnt/app/root/.ssh/authorized_keys: key-only login would lock you out of SSH. Install your key first (M.I.B.: Custom/id_rsa.pub + Install SSHD)"
        return 1
    fi
    say "authorized_keys: $nk key(s)"
    if ! sshd_test "$SSH_CFG"; then
        fail "the current sshd_config does not pass 'sshd -t'; cannot validate a change (see log)"
        return 1
    fi
    # Our block goes first (sshd uses the first value it reads); the old active lines of the
    # same options are commented out with a marker so ssh_unharden can put them back.
    {
        echo "$SSH_MARK: key-only login. Undo: ssh_unharden action of the ha_mmi SD card."
        echo "PasswordAuthentication no"
        echo "PermitEmptyPasswords no"
        echo "ChallengeResponseAuthentication no"
        echo "# ha_mmi end"
        awk '{ l = $0; sub(/\r$/, "", l); k = tolower(l); sub(/^[ \t]+/, "", k) }
             k ~ /^(passwordauthentication|permitemptypasswords|challengeresponseauthentication)[ \t=]/ { print "#ha_mmi# " $0; next }
             { print }' "$SSH_CFG"
    } > "$WORK/sshd_config.new"
    L0=$(count_lines "$SSH_CFG"); L1=$(count_lines "$WORK/sshd_config.new")
    if [ "$L1" != $((L0 + 5)) ]; then
        fail "the new sshd_config does not check out (see $WORK/sshd_config.new)"
        return 1
    fi
    if ! sshd_test "$WORK/sshd_config.new"; then
        fail "the new sshd_config fails 'sshd -t'; nothing changed (see log)"
        return 1
    fi
    mount_rw /mnt/app || { fail "cannot remount /mnt/app read-write"; return 1; }
    if [ ! -f "$SSH_BAK" ]; then
        cp "$SSH_CFG" "$SSH_BAK" && same_text "$SSH_CFG" "$SSH_BAK" || { fail "cannot save $SSH_BAK"; return 1; }
        say "backup: sshd_config.orig"
    fi
    cp "$SSH_CFG" "$OUT/backup/sshd_config.before_run$RUN" 2>/dev/null
    if ! write_in_place "$WORK/sshd_config.new" "$SSH_CFG"; then
        write_in_place "$SSH_BAK" "$SSH_CFG"
        fail "writing sshd_config failed; the backup was put back"
        return 1
    fi
    say "sshd is now key-only (applies to the next SSH connection)"
    say "note: M.I.B. 'Install SSHD' overwrites sshd_config; run ssh_harden again after it"
    return 0
}

do_ssh_unharden() {
    [ -f "$SSH_CFG" ] || { fail "$SSH_CFG not found: is the M.I.B. SSHD installed?"; return 1; }
    if ! ssh_hardened "$SSH_CFG"; then
        say "no ha_mmi block in sshd_config: nothing to undo"
        [ -f "$SSH_BAK" ] && say "(sshd_config.orig exists; it was left alone)"
        return 0
    fi
    awk -v mark="$SSH_MARK" '
        index($0, mark) == 1 { skip = 1; next }
        skip && /^# ha_mmi end/ { skip = 0; next }
        skip { next }
        /^#ha_mmi# / { print substr($0, 10); next }
        { print }' "$SSH_CFG" > "$WORK/sshd_config.undo"
    L0=$(count_lines "$SSH_CFG"); L1=$(count_lines "$WORK/sshd_config.undo")
    if [ "$L1" != $((L0 - 5)) ] || ssh_hardened "$WORK/sshd_config.undo"; then
        fail "the restored sshd_config does not check out (see $WORK/sshd_config.undo)"
        return 1
    fi
    if [ -x "$SSH_BIN" ] && ! sshd_test "$WORK/sshd_config.undo"; then
        fail "the restored sshd_config fails 'sshd -t'; nothing changed (see log)"
        return 1
    fi
    mount_rw /mnt/app || { fail "cannot remount /mnt/app read-write"; return 1; }
    cp "$SSH_CFG" "$OUT/backup/sshd_config.before_run$RUN" 2>/dev/null
    write_in_place "$WORK/sshd_config.undo" "$SSH_CFG" || { fail "writing sshd_config failed"; return 1; }
    if [ -f "$SSH_BAK" ] && same_text "$SSH_CFG" "$SSH_BAK"; then
        rm -f "$SSH_BAK"
        log "sshd_config equals sshd_config.orig: backup removed"
    fi
    say "sshd_config is back to password + key login (as before ssh_harden)"
    return 0
}
