#!/bin/sh
# hamib starter: called in the background from /mnt/app/eso/hmi/lsd/lsd.sh at every HMI start.
# Off switches: /mnt/ota/app/hamib/off, or a file named hamib_off on an SD card / USB stick.
D=/mnt/ota/app/hamib
[ -f $D/off ] && exit 0
for c in /fs/sda0 /fs/sda1 /fs/sdb0 /fs/sdb1 /fs/usb0; do
    [ -f $c/hamib_off ] && exit 0
done
[ -x $D/hamib ] || exit 0
[ -f $D/hamib.conf ] || exit 0
# Never run twice ("[h]" keeps grep from matching itself).
pidin ar 2>/dev/null | grep "[h]amib -c" >/dev/null && exit 0
cd $D || exit 0
exec ./hamib -c $D/hamib.conf
