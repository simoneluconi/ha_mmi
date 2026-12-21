# Security notes: SSH, telnet, DSITracer ports, packet filter

Confidence tags: **verified on car**, **from firmware**, **inferred**.

This project itself opens no listening port on the head unit: `hamib` only makes outbound HTTPS
connections. The points below are about what the unit exposes once it is modified with the usual
community tools, and what to check on your own unit.

## SSH is open on LTE and on the hotspot

- Installing the SSH server through **M.I.B.** ("Install SSHD") also adds pf rules of the form
  `pass in quick on <if> proto tcp from any to (<if>) port 22 keep state` for the interfaces named
  `dbg_if` (USB Ethernet `en0`), `wlan_if` (hotspot `uap0`), `ext_if` (the active uplink: `ecm0`
  for LTE, or `mlan0` for the Wi-Fi client role) and `ppp_if` (`ppp0`). They appear in `pf.conf` and
  in the per-uplink files `pf.ecm0.conf` and `pf.mlan0.conf`. **verified on car** (rules present in
  the unit's files and in the live rule set: `pass in quick on ecm0 proto tcp from any to (ecm0)
  port = ssh`)
- So **TCP 22 is reachable from the LTE side and from any device on the hotspot.** **verified on
  car** (rules); actual reachability from the internet depends on the mobile operator. On the test
  car the LTE address is behind carrier-grade NAT, so it is not reachable from the internet in
  practice, but other operators or APNs can hand out reachable addresses. **inferred**
- **`root` has a stock password that is publicly known** for these units. It is not repeated here.
  **verified on car**
- The `sshd_config` shipped by M.I.B. has `PermitRootLogin yes`, **`PermitEmptyPasswords yes`**, and
  `PasswordAuthentication` left at its default (yes). Together with the open port, anyone who knows
  the hotspot key (passengers, anyone who saw it) can try to log in as root with the public
  password. **verified on car** (config file)
- **Hardening:** the repo's SSH hardening extra makes sshd key-only (`PasswordAuthentication no`,
  `PermitEmptyPasswords no`, `ChallengeResponseAuthentication no`), validates the new file with
  `sshd -t -f` before swapping it in, and keeps the original. See [../EXTRAS.md](../EXTRAS.md).
  Repeat it after every M.I.B. "Install SSHD", which rewrites the config. Firmware updates also
  rewrite `/mnt/app` (and with it sshd, inetd and pf). **verified on car**
- `hamib`'s on-demand SSH tunnel does not change this picture: it is opened only by the daemon
  (outbound), only when Home Assistant asks with the car's token, and only forwards to the local
  sshd. With key-only sshd, a tunnel user still needs a key.

## Telnet

- `inetd` listens on **TCP 23 on all addresses**. **verified on car** (`netstat -an`: `*.23`)
- The stock pf rules pass port 23 **only on the USB Ethernet debug interface** `en0`, together with
  other debug ports (1800, 2012, 10123, 15000, 16001, 21002, 22110-22111), and redirect `en0` port
  123 to the RCC's telnet. On the hotspot and on LTE, 23 is not in any pass rule and is dropped.
  **from firmware** (the unit's `pf.conf`)
- Consequence: telnet and the other debug services are reachable by anyone who can plug a USB
  Ethernet adapter into the car. That needs physical access to the cabin.

## DSITracer ports (1797, 1798, 1800, 20991)

What they are is in [dsitracer.md](dsitracer.md). In short:

| Port | Role | Active with this repo's tracer config |
|---|---|---|
| 1798 | telnet appender, plain-text DSI trace (what `hamib` reads) | yes |
| 1797 | `ctrl` extension, remote control of the tracer/HMI (the owner's notes describe key-press simulation) | yes (the stock config already activates `ctrl`) |
| 1800 | `client` appender for Audi's PC tool | no (replaced by `telnet`) |
| 20991 | `bluepirat` logger appender | no |

- On the test unit, port 1798 listens on **all addresses** (`*.1798`), not only on 127.0.0.1.
  **verified on car**. Port 1797 is not checked separately; assume the same.
- The trace stream contains the VIN (base64) and live car data; the ctrl port can influence the
  HMI. Neither should be reachable from outside.
- **On the test unit they are not reachable from Wi-Fi or LTE**: on `ecm0` everything inbound except
  SSH and DHCP is dropped (**verified on car**, live rules); on `uap0` the last rule for traffic to the
  unit is `block in quick on uap0 from any to (uap0)` and 1797/1798 are not in any earlier pass rule
  (**from firmware**, the unit's `pf.conf`). On the Ethernet debug interface 1800 is passed but
  1797/1798 are not.
- Third-party packs can add pf rules. The `uap0` analysis above is based on a copy of `pf.conf` taken
  before a wireless pack was installed on the test car, so check your own unit.

### How to check your unit

All read-only:

1. **Listen addresses**, on the unit:
   `netstat -an | grep 179`
   `*.1797` / `*.1798` means all interfaces; `127.0.0.1.1798` would mean local only.
2. **pf rules**, on the unit (if `pfctl` is present; it is on the test unit):
   `pfctl -s rules | grep -e uap0 -e ecm0 -e 179`
   (Other useful views: `pfctl -s rules | grep -e ecm0 -e ext_if` for the LTE rules,
   `pfctl -s rules | wc -l` for the rule count.) Only use `-s` (show); never load, flush or edit
   rules.
3. **From outside**: connect a phone or laptop to the car's hotspot and try a TCP connection to
   10.173.189.1 port 1797 and port 1798 (any TCP client or port-scanner app). Expected result: no
   answer (timeout, because pf drops silently). A "connection refused" means the packet reached the
   unit; a banner (`TelnetAppender v1.0 ...` on 1798) means the port is exposed and pf must be fixed
   before going further.
4. Repeat 3 for port 23 (telnet) and 22 (SSH). 22 is expected to answer; 23 is expected to time
   out.

## Exlap on the hotspot

The firmware also passes TCP 25010 (Exlap, the VAG car-data protocol for apps) on the hotspot, with
pf source tracking (max 8 connections per source, then blacklisted). Data access requires
authentication per the public protocol clients; this project does not use Exlap, and its
authentication is not examined here. **from firmware**

## What the daemon does to stay safe

- Outbound only; no port opened on the unit.
- TLS with a statically linked library, verified against a built-in set of root certificates
  (optionally narrowed with a public-key pin), hostname checked.
  Certificate dates are not checked because the unit's clock reads 1970 (trade-off documented in
  the daemon's README).
- The car token lives only in the daemon's config file and is never logged.
- The VIN is never mapped, never sent, and masked in test captures.
