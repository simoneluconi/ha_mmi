# USB Ethernet: a wired link from a PC to the head unit

A USB Ethernet adapter in the car's USB port gives a fast, reliable SSH link for development
(deploying `hamib`, reading logs) without the hotspot. Older D-Link DUB-E100 adapters work out of
the box; newer ones with the ASIX AX88772B/C chip (`0b95:772b`) need one extra rule.

Confidence tags: **verified on car**, **from firmware**, **inferred**.

## How the unit handles USB devices

- USB devices are matched by **`usblauncher`**, which reads Lua rule files and starts a driver or
  script per vendor/product id. **from firmware**
- There are **two usblauncher instances** on the main processor: **verified on car**
  - the **main** one on `/dev/io-usb/io-usb`, config **`/etc/usblauncher.lua`**: it serves the hub
    ports, and this is where the adapter shows up on the test car (A4 B9, K3346);
  - the **OTG** one on `/dev/io-usb/otg`, config **`/etc/usblauncher_otg.lua`** (the port with USB
    role-swap support, used for smartphone integration; **inferred** from the file's contents).
- On this unit **`/etc` is the same directory as `/mnt/system/etc`**. `/mnt/system` is mounted
  read-only; it must be remounted read-write (`mount -uw /mnt/system`) to change a file and
  remounted read-only afterwards (`mount -ur /mnt/system`). **verified on car**

## Stock rules and the missing one

The stock rule files contain, among others, these network adapter rules (**from firmware**):

| USB id | Comment in the file | Driver |
|---|---|---|
| `2001:3c05`, `2001:1a02` | D-Link DUB-E100 | `devnp-asix.so` via `extnet.sh` |
| `0424:9500` | SMSC9500 | `devn-smsc9500.so` |
| `2721:ec00` | Germaneers LAN9514 | `devn-smsc9500.so` |
| `0b95:1780` | ASIX AX88178 | `devnp-asix.so` |

There is **no rule for `0b95:772b`**, the id of the AX88772B/AX88772C chip used by newer adapters
(including newer DUB-E100 revisions). Yet the stock driver **`/lib/dll/devnp-asix.so` already
knows that id**: its built-in device table contains an entry `0b95:772b` with the chip code of an
AX88772B, the same chip code as the stock `2001:1a02` entry, and its help text lists
AX88172/AX88772/AX88772A/AX88772B/AX88172A/AX88178. **from firmware** (device table read from the
driver binary)

So the driver can run the adapter; usblauncher simply never starts it.

## The fix

Add one `device()` block for `0b95:772b` to **both** rule files, as a copy of the stock `2001:1a02`
block (same driver, same options). The SD card's `usb_eth_install` action writes it like this:

```lua
-- ha_mmi usb_eth: 0b95:772b (copy of the stock 2001:1a02 AX88772B rule)
device(0x0b95, 0x772b) {
    driver"/etc/scripts/extnet.sh -oname=en,lan=0,busnum=$(busno),devnum=$(devno),phy_88772=0,phy_check,wait=60,speed=100,duplex=1,ign_remove,path=$(USB_PATH) /lib/dll/devnp-asix.so /dev/io-net/en0";
    removal"ifconfig en0 destroy";
};
```

How the `usb_eth_install` action does it (run from the SD card through the M.I.B. green menu; it is
plain shell, see [../EXTRAS.md](../EXTRAS.md#usb-ethernet-adapter-usb_eth_install--usb_eth_restore)):

1. Reads the wanted IDs from `ha_mmi/usb_eth_ids.txt` (default `0b95:772b`; only IDs the stock
   driver lists as AX88772 family are accepted). Checks that each file exists, does not already
   contain the rule, contains the stock `2001:1a02` rule, and contains the anchor comment
   `-- ASIX AX88178` exactly once.
2. Copies the original to the SD card, builds the new file on the card with the block inserted just
   before the anchor, and checks the result (old lines + block lines = new lines; one more
   `device(` rule; the new rule present).
3. Remounts `/mnt/system` read-write, keeps `<file>.stock` on the unit, writes the new file,
   verifies it, restores the stock copy if anything fails, and remounts read-only.
4. Restart the MMI, then plug the adapter in.

Undo: the `usb_eth_restore` action puts the `.stock` copies back. The read-only `diag` action
collects `usb` / `pidin` / PPS device objects / `sloginfo` lines / `ifconfig -a` to the SD card
when an adapter is not recognised. **verified on car** (the fix works on the test car and survives
the installation of a third-party wireless pack)

## What happens when the adapter is plugged in

`/etc/scripts/extnet.sh` (stock, **from firmware**; behaviour **verified on car**):

1. mounts the driver into the network stack (`mount -Tio-pkt ... devnp-asix.so`) and brings up
   `en0`;
2. if `/var/dhcp` does **not** exist (the default), sets the **static address
   172.16.250.248/24** on `en0`;
   - if `/var/dataoverdlink` exists, also adds a default route over `en0` (debug and internet data
     over Ethernet); otherwise Ethernet is for debugging only and internet stays on LTE;
3. if `/var/dhcp` exists, runs a DHCP client on `en0` instead;
4. a separate flag file `/eso/hmi/uselocalnet` makes the HMI and the hotspot use `en0` for internet.

The test car uses the default: static 172.16.250.248, no Ethernet default route.

The unit's pf rules for `en0` allow SSH (22), ICMP and a list of stock debug ports, including
telnet (23); see [security.md](security.md). **from firmware**

## PC side

Give the PC an address in the same subnet: **172.16.250.1/24**, no gateway.

On Windows, to keep DHCP on the adapter (for a normal network) and add the static address next to
it, run in an elevated prompt (replace `<name>` with the adapter name from `ipconfig`):

```
netsh interface ipv4 set interface "<name>" dhcpstaticipcoexistence=enabled
netsh interface ipv4 add address "<name>" 172.16.250.1 255.255.255.0
```

Then `ssh -l root 172.16.250.248`. The adapter can also sit on a home switch next to the PC; the
extra subnet does not interfere with the home network as long as the home network does not use
172.16.250.0/24 itself. **verified on car**

The unit's sshd is old: recent OpenSSH clients may need `MACs +hmac-sha1` (for example in the
host's block of `~/.ssh/config`) to agree on a MAC. **verified on car**
