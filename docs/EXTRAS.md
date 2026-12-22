# Optional extras on the SD card

The SD installer has a few extra actions that are independent of the Home Assistant bridge.
You run them exactly like `install` (see [INSTALL.md](INSTALL.md#4-run-the-installer-in-the-car)):
put the action name as the first word of `ha_mmi/action.txt`, run the script from the M.I.B.
green menu, read the last console line (`ALL OK` / `FAILED: ...`); the log is `ha_mmi/log.txt`.

Same rules as the main installer: Audi's files are patched in place (never replaced by shipped
copies), each new file is built on the card and checked before it is written, a backup of the
original stays on the unit, every action can be repeated safely, and each one has an undo.

| action | what | undo |
|---|---|---|
| `usb_eth_install` | enable an ASIX AX88772B USB Ethernet adapter | `usb_eth_restore` |
| `diag` | read-only USB / network diagnosis to `ha_mmi/diag.txt` | (nothing to undo) |
| `ssh_harden` | make the M.I.B. SSH server key-only | `ssh_unharden` |

Tested on the same single unit as everything else (A4 B9, MHI2, K3346).

---

## USB Ethernet adapter (`usb_eth_install` / `usb_eth_restore`)

A wired link PC ↔ head unit is handy for development (SSH, file copies, captures) without
Wi-Fi. The head unit's stock driver `devnp-asix.so` knows many ASIX adapters, but the USB launcher
(`usblauncher`) only has start rules for a few of them. Newer adapters with an **ASIX AX88772B**
chip (USB ID `0b95:772b`, e.g. newer D-Link DUB-E100 revisions, many no-name "USB 2.0 to
Fast Ethernet" sticks) are recognised by the driver but never started.

What the action does:
- it reads the wanted USB IDs from `ha_mmi/usb_eth_ids.txt` (default `0b95:772b`);
- for each of the two launcher configs, `/mnt/system/etc/usblauncher.lua` (the main instance,
  which serves the hub ports where the adapter shows up) and `/mnt/system/etc/usblauncher_otg.lua`
  (the OTG instance), it copies the stock `device(0x2001, 0x1a02)` rule (a D-Link AX88772B
  adapter: same driver, same options) with the new ID and inserts it just before the stock
  `-- ASIX AX88178` comment. A file without that anchor (exactly once) or without the stock
  template rule is skipped; the main file must succeed;
- it checks the new file (line count, rule count, the new rule present), keeps
  `<file>.stock` on the unit (and a copy on the card), writes the file in place on a temporarily
  read-write `/mnt/system`, verifies it, and puts the stock copy back if anything fails.

`/etc` on the unit is the same directory as `/mnt/system/etc`. Restart the MMI afterwards (push
both rocker switches up and press the rotary knob until the screen goes black), then plug in the
adapter.

**Supported IDs.** Only adapters that the stock driver lists as AX88772 family are accepted,
because the copied rule's driver options (`phy_88772=0, ...`) are for that family:

| ID | chip (per the stock driver's table) | status |
|---|---|---|
| `0b95:772b` | AX88772B | tested |
| `0b95:7720` | AX88772 | untested (uncomment in `usb_eth_ids.txt`) |
| `0b95:772a` | AX88772A | untested (uncomment in `usb_eth_ids.txt`) |
| `0b95:772c` | AX88772C (some revisions) | not in the stock driver: refused |
| `0b95:1790` | AX88179 (USB 3, gigabit) | in the driver, but needs other options: not offered |

Adapters the stock rules already cover (e.g. `2001:3c05`, `2001:1a02`, `0b95:1780`) need nothing.

**Addresses.** When the adapter starts, the unit's `extnet.sh` gives it the static address
**172.16.250.248/24** (interface `en0`). Give your PC **172.16.250.1/24** on that adapter.

On Windows you can keep DHCP on the PC's Ethernet port and add the static address next to it:

```bat
netsh interface ipv4 set interface "Ethernet" dhcpstaticipcoexistence=enabled
netsh interface ipv4 add address "Ethernet" 172.16.250.1 255.255.255.0
```

(replace `Ethernet` with the name of your network adapter, as shown by
`netsh interface ipv4 show interfaces`). Then `ssh root@172.16.250.248` works if you have the
M.I.B. SSH server and your key installed.

Note: the stock packet filter passes some debug services (telnet 23 and others) on this wired
interface; that is Audi's design for the debug port and needs physical access to the cabin.

**Undo:** `usb_eth_restore` writes the `.stock` copies back (and removes them once restored);
a file without a `.stock` copy is left alone. Restart the MMI.

Background: [research/usb_ethernet.md](research/usb_ethernet.md).

---

## Read-only diagnosis (`diag`)

Writes `ha_mmi/diag.txt` on the card and changes nothing on the unit. Plug in the adapter (cable
to a switch or a PC) **before** running it if you are debugging USB Ethernet. Contents:

- the usblauncher configs: file details, `.stock` copies, the ASIX / ha_mmi rules in them;
- USB and network processes (`pidin`), the PPS USB device/driver/mount objects, `usb -v`;
- `ifconfig -a`, `netstat -rn`, listening sockets (`netstat -an | grep LISTEN`);
- the last 80 matching `sloginfo` lines about USB and networking (`asix`, `extnet`,
  `usblauncher`, `en0`, `ecm0`, `dhcp`, ...).

`diag.txt` contains network addresses of your unit; look before sharing it.

---

## SSH hardening (`ssh_harden` / `ssh_unharden`)

**Why:** the M.I.B. SSH server's installer opens TCP 22 on the LTE interface (`ecm0`) and on the
car's hotspot (`uap0`), `root` has a publicly known stock password, and the shipped
`sshd_config` allows root login with passwords and even empty passwords. See
[SECURITY.md](SECURITY.md#mib-ssh-stock-password-and-open-port).

**What `ssh_harden` does** to `/mnt/app/eso/hmi/engdefs/scripts/ssh/etc/sshd_config`:

1. Refuses to run if `/mnt/app/root/.ssh/authorized_keys` holds no public key: key-only login
   without a key would lock you out of SSH. (With M.I.B.: put your key as `Custom/id_rsa.pub` on
   the M.I.B. card and run its "Install SSHD"; then run `ssh_harden`.)
2. Checks that the current config passes the unit's own `sshd -t -f <config>` (run with the
   same library path as M.I.B.'s `start_sshd` wrapper). If it does not, it stops: a change could
   not be validated.
3. Builds the new config on the card: this block first (sshd uses the first value it reads)

   ```
   # ha_mmi ssh_harden: key-only login. Undo: ssh_unharden action of the ha_mmi SD card.
   PasswordAuthentication no
   PermitEmptyPasswords no
   ChallengeResponseAuthentication no
   # ha_mmi end
   ```

   and every existing active line of those three options commented out with a `#ha_mmi# ` prefix.
4. Validates the new file with `sshd -t -f`; only if it passes: keeps `sshd_config.orig` on the
   unit, writes the file in place (read-write `/mnt/app`), verifies it.

M.I.B. starts sshd through `inetd` for each connection, so the change applies to the **next SSH
connection**; no restart needed. Test it from your PC before closing your current session:
`ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no root@<unit>` must be refused,
and a key login must still work.

**Important:** M.I.B.'s "Install SSHD" copies its own `sshd_config` over the hardened one. Run
`ssh_harden` again after every M.I.B. SSHD (re)install, and after MMI firmware updates. The
`root` password itself and the packet filter are not changed.

**Undo:** `ssh_unharden` removes the block, puts the `#ha_mmi# ` lines back, validates with
`sshd -t`, writes the file, and deletes `sshd_config.orig` if the result is identical to it.
