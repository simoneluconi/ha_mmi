# Network: LTE uplink, DNS, packet filter, shell tools, Wi-Fi hotspot

Confidence tags: **verified on car**, **from firmware**, **inferred**.
Addresses: only the hotspot subnet (10.173.189.x), the stock Ethernet debug subnet
(172.16.250.x) and the firmware's fixed route gateways are named. Carrier-assigned addresses are
left out on purpose.

## Interfaces

`ifconfig -l` on the test unit: `lo0 pflog0 mmx0 en0 mlan0 uap0 ecm0 ecm1`. **verified on car**

| Interface | What it is |
|---|---|
| `mmx0` | internal link between the main processor (MMX) and the radio/car-communication processor (RCC) |
| `en0` | USB Ethernet adapter, when one is plugged in and recognised (see [usb_ethernet.md](usb_ethernet.md)) |
| `uap0` | Wi-Fi hotspot (access point), 10.173.189.0/24, the unit is 10.173.189.1 |
| `mlan0` | Wi-Fi client role (tethering from a phone) |
| `ecm0`, `ecm1` | LTE data links of the built-in modem (ECM/RM-Net); `ecm1` is used for the Wi-Fi data path in dual-APN setups |

The interface list is **verified on car**; the roles come from firmware scripts and strings
(**from firmware**).

## LTE uplink

- The modem is a **Cinterion ALS6** (USB id `1e2d:0060`); the system log shows
  `als6.sh` mounting `devnp-ecmplus.so` for `ecm0` about 14 s after boot. Its AT, SAP and diagnostic
  ports appear as `/dev/NAD/AT_port`, `SAP_port`, `diag_port` (links to `/dev/serusb*`).
  **verified on car**
- `connectionmanager` manages `ecm0`/`ecm1` (or `ppp0`), customer SIM or embedded SIM, APN lists and
  roaming permission. **from firmware**
- `ecm0` gets its address by **DHCP** (`dhcp.client -i ecm0`). On the test car it came up about
  **45 s after boot** (the log line `DHCP: ecm0 up with IP=... GATEWAY=... DNS1=... DNS2=...` at
  00:00:48 uptime; a first attempt went down at 00:00:32). **verified on car**
- The **default route** points at the DHCP gateway on `ecm0`. **verified on car**. The firmware also
  has a fixed-route variant (`/eso/telephone/setDefaultRoute.sh`: `route add default 10.64.64.64` on
  `ecm0`, and `10.65.65.65` for the Wi-Fi path on `ecm1`). **from firmware**
- The link only exists while the head unit is on and mobile data is allowed in the MMI menu.
  **inferred**
- `/var/traffic` holds the firmware's data counter: two cumulative byte counts and a millisecond
  timestamp (probably the counter's reset time). **verified on car** (file present), meaning of the
  fields **inferred**.

## DNS

- Two `dnsmasq -K` processes run on the unit, and DNS is served on `127.0.0.1:53` and on the
  hotspot address `10.173.189.1:53` (for Wi-Fi clients). **verified on car**
- The system resolver configuration is **not** a normal `/etc/resolv.conf`: QNX keeps it in memory,
  readable with `confstr(_CS_RESOLVE)`. On the test unit it reads `nameserver_127.0.0.1`, i.e. the
  local dnsmasq, which forwards to the servers learned by DHCP on `ecm0`. **verified on car**
- QNX's own `libsocket` resolver reads that value, so `ping <hostname>` resolves fine. A statically
  linked program with its own resolver that only reads `/etc/resolv.conf` finds no nameserver. This
  is why `hamib` has its own small DNS client that reads `confstr(_CS_RESOLVE)` first, then
  `/etc/resolv.conf`, then falls back to 127.0.0.1. **verified on car**

## Packet filter (pf)

The firmware uses per-interface pf rule sets: `/etc/pf.conf` plus `/etc/pf.ecm0.conf`,
`pf.ppp0.conf`, `pf.mlan0.conf`, chosen by which uplink is active. **from firmware**. The live rule
set on the test car has 139 rules (with the M.I.B. SSH rules). **verified on car**

Rules for `ecm0` (LTE) on the test car, summarised (**verified on car**, `pfctl -s rules`):

- inbound: TCP 22 (ssh) passed (added by the M.I.B. SSH installer, see
  [security.md](security.md)), DHCP replies passed, **everything else dropped**;
- multicast dropped; traffic from `ecm0` towards the Ethernet debug network dropped; outbound
  packets not using the `ecm0` address dropped;
- the hotspot cannot reach the unit's `ecm0` address (`block drop in quick on uap0 ... to (ecm0)`);
- two **anchors** for outbound traffic: `dns_data` (from `ecm0` to the `<dns_server>` table) and
  `mmi_data` (from `ecm0` to anywhere). Both are loaded from `/etc/pf.data.default`. They are the
  hooks the firmware uses to allow or block data per service and data plan. **from firmware**

The hotspot (`uap0`) rules in the unit's `pf.conf` (**from firmware**, copy of the file taken before
a third-party pack was installed): DHCP, DNS and ICMP to the unit are allowed, SSH (22) is allowed,
a list of SDIS/rear-seat, UPnP and Exlap ports is allowed, and then
`block in quick on uap0 from any to (uap0)` drops everything else addressed to the unit. Traffic
from the hotspot towards the LTE, Ethernet and internal addresses is blocked before NAT; hotspot
clients reach the internet through NAT on `ecm0`.

Outbound connections from a process on the unit to the internet over `ecm0` work: `hamib` pushes
over HTTPS on the test car this way. **verified on car**

## Shell and tools on the unit

**verified on car** unless noted:

- The shell is **pdksh** (`/bin/sh` = `/bin/ksh`), not bash. No `printf` builtin; use `echo`.
- `sed` and `awk` live in **`/mnt/app/armle/usr/bin`**, which is not in the default `PATH` of an SSH
  login. Set `PATH` explicitly in scripts:
  `/proc/boot:/bin:/usr/bin:/usr/sbin:/sbin:/mnt/app/armle/bin:/mnt/app/armle/usr/bin:/mnt/app/armle/sbin:/mnt/app/armle/usr/sbin`.
- **Missing** in an SSH session: `wc`, `tr`, `date`, `tar`, `which`, `curl`, `wget`, `nc`,
  `openssl`, `reboot`, `od`, `hexdump`, `perl`, `python`, `lua` (and `busybox`). A search of all
  the directories above finds no `curl`, `wget`, `nc`, `openssl`, `busybox`, `date`, `tr`, `od`,
  `hexdump`, `perl`, `python` or `lua` at all. Note: the firmware file list does contain
  `wc` and `tar` under `/mnt/app/armle/usr/bin` (**from firmware**), so with the extended `PATH` those
  two may work; do not rely on them in a login shell.
- Present: `dd`, `sleep`, `ksh`, `ping`, `netstat`, `pidin`, `sloginfo`, `pfctl`, `ifconfig`.
- System OpenSSL is old (`libssl.so.2`, OpenSSL 1.0.1 era, 2012). `hamib` links its own TLS library
  statically instead. **from firmware**
- The system clock reads **1970** (no date set). Certificate date checks are impossible without a
  time source.
- **`/tmp` is `/dev/shmem`**, and `rename()` across or within it fails. "Write to a temp file, then
  rename" does not work there; write in place or use another filesystem.
- **A backgrounded command gets its stdin from `/dev/null`.** In particular
  `ssh unit 'cat > file' &` (or any remote `cat > file` that ends up in the background) truncates
  the target file to zero bytes instead of copying. Copy files in the foreground.
- There is no `reboot` command in the shell's PATH. By hand, the MMI restarts when both rocker
  switches are pushed up and the rotary knob is pressed at the same time; from software, see
  [power.md](power.md) (`mib2_ioc_flash reboot`).

## Wi-Fi hotspot (uap0)

- **2.4 GHz only.** The Wi-Fi/Bluetooth module is a Marvell **SD8787** (firmware images
  `sd8787_uapsta.bin`, `w8787_wlan_SDIO_bt_SDIO.bin`). **from firmware**. A hotspot started on
  channel 36 never answered, and scans from the unit only ever see 2.4 GHz networks. **verified on
  car**
- The stock configuration offers channels **1, 6 and 11** only, 20 MHz wide. **verified on car**
- **WMM is off** in the stock hotspot configuration. **verified on car**
- Automatic channel selection (ACS) is possible through the `wcp.conf` file of a third-party
  wireless pack (channel 0 = auto; on the test car it picked channel 11). **verified on car**
- Hotspot subnet 10.173.189.0/24, the unit is 10.173.189.1 and serves DHCP and DNS there.
  **verified on car**
- Firmware strings say that with a SIM inserted, the Wi-Fi client role (tethering from a phone) is
  disabled. **from firmware**

## Ethernet over USB (debug)

With a supported USB Ethernet adapter the unit uses the fixed address **172.16.250.248/24** on
`en0`; the PC takes 172.16.250.1/24. Details and the fix for newer adapters in
[usb_ethernet.md](usb_ethernet.md).
