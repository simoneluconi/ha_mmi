#!/bin/ksh
# ha_mmi launcher for the M.I.B. green menu ("Run Custom Script" runs mod/custom.sh,
# "Run individual script" runs mod/command.sh; both files do the same thing).
#
# It only finds the card and starts <card>/ha_mmi/scripts/main.sh in its own ksh. It is safe
# to source (M.I.B. runs mod/command.sh with "."): no exit, no exec, prefixed variables.
# Choose the action in <card>/ha_mmi/action.txt (install, uninstall, status, ...).
HA_MMI_CARD=
for HA_MMI_C in "${VOLUME:-}" "${0%/mod/*}" /fs/sda0 /fs/sdb0 /fs/sda1 /fs/sdb1 \
        /net/mmx/fs/sda0 /net/mmx/fs/sdb0 /net/mmx/fs/sda1 /net/mmx/fs/sdb1; do
    if [ -n "$HA_MMI_C" ] && [ -f "$HA_MMI_C/ha_mmi/scripts/main.sh" ]; then
        HA_MMI_CARD=$HA_MMI_C
        break
    fi
done
if [ -n "$HA_MMI_CARD" ]; then
    ${HA_MMI_KSH:-/bin/ksh} "$HA_MMI_CARD/ha_mmi/scripts/main.sh" "$HA_MMI_CARD" < /dev/null
else
    echo "FAILED: ha_mmi/scripts/main.sh not found on any SD card"
fi
unset HA_MMI_CARD HA_MMI_C
