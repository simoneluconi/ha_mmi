# Security

What the bridge exposes, what it trusts, and what you should check on your own unit. Background
and the evidence behind each point: [research/security.md](research/security.md).

## The car token

- The integration generates a random token per car (256 bits, `secrets.token_urlsafe(32)`).
  It is **not** a Home Assistant access token: it only lets its holder push data for that car,
  read that car's queued commands (e.g. message texts), hold that car's control socket (see
  below) and, while the tunnel switch is on, act as the car on the tunnel endpoint. It gives no
  other access to Home Assistant.
- On the car it lives only in `/mnt/ota/app/hamib/hamib.conf` (mode 600). It is sent only in the
  `Authorization` header over verified TLS and never written to the log or to the SD installer's
  `status.txt`.
- On the SD card it lives in `hamib/hamib.conf` until you delete it. Treat the card accordingly.
- Wrong tokens are counted by Home Assistant like failed logins (ip_ban, if enabled), and the
  daemon pauses for 10 minutes after a 401/403 so a stale token cannot hammer your server.
- If it leaks: *MMI Bridge → Configure → Generate a new token*, put the new one in
  `hamib/hamib.conf` on the card and run `install` again.

## TLS without a date check

- The daemon verifies the server certificate chain against built-in roots (ISRG Root X1/X2 and
  Let's Encrypt's Root YE / Root YR), and checks the hostname. TLS 1.2 (ECDHE + AEAD only) and 1.3.
- **The head unit's clock is not set (it reads 1970)**, so the daemon cannot check certificate
  validity dates: mbedTLS is built without time support. Consequence: a certificate for your
  host that has **expired** (or been revoked; there is no OCSP/CRL either) would still be accepted
  by the car **if** an attacker has its private key **and** can intercept the car's traffic.
  The chain must still lead to an ISRG root and match your hostname.
- Mitigations: Let's Encrypt certificates are short-lived and keys usually rotate; you can pin
  your intermediate's public key with `pin_sha256` (see [daemon/README.md](../daemon/README.md),
  "Security notes", for how to compute it; pin several of Let's Encrypt's intermediates or the
  pin will break at the next rotation); you can use your own CA with `ca_file`.

## Control socket

While the ignition is on, the daemon keeps a WebSocket to `/api/ha_mmi/control` open so that
Home Assistant can ask for a push at once when it queues a command
([PROTOCOL.md](PROTOCOL.md#control-socket-v12)).

- **Authentication**: the same as the push: the car token in the `Authorization` header over the
  same verified TLS (hostname, roots, optional pin). A wrong token is a failed login for Home
  Assistant's ip_ban, and the daemon does not retry for 10 minutes after a 401/403. Home
  Assistant checks the token before the upgrade.
- **What a poke can do**: make the car send one normal push now (at most one every 0.5 s,
  however many pokes arrive). That push goes to the configured `push_url` with the usual
  checks; any command still arrives only in its response, and is handled exactly as before
  (the reboot guards, `tunnel_allowed`, ...). A poke carries no data, no command and no
  address; anything else on the socket is ignored. So the socket adds no way to run anything
  on the car, and someone who could answer the car's pushes as your Home Assistant gains
  nothing from it.
- **What it cannot do**: keep the head unit awake (the daemon closes it at ignition off and
  never opens it while parked or with the ignition off or unknown), open a connection to the
  car (the car always connects out), or change the push interval: the regular pushes go on
  as before.
- **A stolen car token** lets someone hold the car's control socket (Home Assistant keeps one
  connection per car, the newest). They learn when a command is queued for the car (not its
  content), and the real car gets its commands with its next regular push instead of at once.
- Home Assistant sends nothing on the socket but pokes and pongs; the daemon sends nothing but
  pings, pongs and a close reason.

## Reboot MMI

Whoever can press the "Reboot MMI" button in Home Assistant (or call `ha_mmi.send_command` with
`reboot_mmi`), or answer the car's pushes as your Home Assistant, can reboot the head unit. The
daemon limits what that can do: only with the ignition on, only a command queued at most 60 s
before it arrived, at most one reboot per 10 minutes, never during an M.I.B. flash or backup.
It only ever runs the fixed `on -f rcc /usr/apps/mib2_ioc_flash reboot`: no part of a command
reaches the program or its arguments, so a command cannot make it flash the IO controller.
Details: [PROTOCOL.md](PROTOCOL.md#reboot_mmi).

## The HMI module

The HMI module ([HMI_MODULE.md](HMI_MODULE.md), K3346 only) runs inside the MMI's Java HMI. It
replaces one firmware class, the Car menu's Activator, with an identical one plus the module's
screen factory and model bank.

- **What it can do**: show its page and pop-ups in the MMI (stock screens and widgets);
  receive DSI notifications it subscribes to (the navigation position and a few vehicle-state,
  eco, auxiliary-heater and cluster attributes); write the daemon's `settings.conf` (only
  `enabled`, `send_location`, `show_popups`, `tunnel_allowed`, the keys behind its checkboxes,
  when you press one), `/tmp/hamib_location`, `/tmp/hamib_extra` and its log
  `/tmp/hamib_hmi.log`.
- **What it cannot do**: send commands to the car (no DSI setter or request is ever called:
  the subscriptions are read-only `setNotification` / `clearNotification`); talk to the
  network (no socket, no listener); start processes; change any HMI configuration file or the
  HMI's state machine; keep the MMI awake (no power-management call, no `startDSIService`;
  subscriptions only with the ignition on, released at ignition off).
- **Input**: it reads `/tmp/hamib_status` and the last 8 KB of `messages.log`, both written by
  the daemon; message texts from Home Assistant are shown as plain text (control characters
  replaced, at most 160 characters on the page and 200 in a pop-up). Whoever can queue messages
  for the car in Home Assistant can put text on the MMI screen; pop-ups never appear with the
  ignition off, close by themselves after 10 s and have no button. The *Show pop-ups* checkbox
  (`show_popups=0`) or `popups=off` in `hmi.conf` turns them off.
- **Its log** contains the positions it writes (RAM only, gone after a restart). The SD
  installer's `status` action hides the coordinates when it copies the log to the card.
- **Failure**: every hook falls back to the stock object on any error; on another firmware the
  module behaves as stock (firmware guard), and the installer does not install it there.
  Switches and rollback: [HMI_MODULE.md](HMI_MODULE.md#rollback).

## The SSH tunnel listener must stay LAN-only

The optional on-demand tunnel lets you SSH into the head unit from home while the car is on LTE.
On the Home Assistant side it opens a TCP listener (default `0.0.0.0:2223`) **only while** the
tunnel switch is on and the car is connected. That listener has **no authentication of its own**:
it forwards to the head unit's sshd.

- Never forward the tunnel port on your router; never publish it through the reverse proxy.
- If the Home Assistant host has a public interface, set the listen address (integration options)
  to its LAN address or firewall the port.
- Make the head unit's sshd key-only (next section), and keep host-key checking on in your SSH
  client: someone with a stolen car token could otherwise impersonate the car on the tunnel.

## M.I.B. SSH: stock password and open port

If you installed the M.I.B. SSH server ("Install SSHD"):
- its installer adds packet-filter rules that open **TCP 22 on the LTE interface (`ecm0`) and on
  the car's Wi-Fi hotspot (`uap0`)**, among others;
- `root` on these head units has a **publicly known stock password**, and M.I.B.'s `sshd_config`
  allows root login, empty passwords and password authentication.

So anyone on your hotspot (passengers, anyone who knows the Wi-Fi key) can try that password, and
depending on your mobile operator the LTE address may be reachable too.

**Recommendation: make sshd key-only.** The SD card's `ssh_harden` action does that safely (it
refuses to run unless a public key is installed, validates the new config with the unit's own
`sshd -t` before switching, keeps `sshd_config.orig`, and `ssh_unharden` undoes it): see
[EXTRAS.md](EXTRAS.md#ssh-hardening-ssh_harden--ssh_unharden). Run it again after every M.I.B.
"Install SSHD", which overwrites the config. This repository does not change the password or the
packet filter.

## DSITracer ports

The tracer's ports are local tools that should never be reachable from outside:

| port | what | with this installer |
|---|---|---|
| 1798 | telnet appender: the plain-text trace `hamib` reads (contains the VIN and live car data) | on |
| 1797 | `ctrl` extension of the tracer; can control the HMI (key-press simulation) | on (Audi's stock config already enables `ctrl`) |
| 1800 | `client` appender for Audi's PC tool | off (replaced by `telnet`) |

On the test unit these ports listen on all interfaces, but the stock packet filter does **not**
let them in from the hotspot (`uap0`) or from LTE (`ecm0`). Third-party packs can add pf rules,
so **check your own unit** (all read-only):

1. On the unit (SSH or the SD card's `status` action, which records `netstat -an | grep LISTEN`):
   `netstat -an | grep 179`. `*.1797` / `*.1798` means all interfaces.
2. On the unit, if `pfctl` exists: `pfctl -s rules | grep -e uap0 -e ecm0 -e 179` (only ever use
   `-s`, never load or flush rules).
3. From a phone or laptop on the car's hotspot, try a TCP connection to `10.173.189.1` port 1797
   and 1798 (any port-scanner app). Expected: no answer (timeout). A *connection refused* means
   the packet got through to the unit; a `TelnetAppender v1.0` banner on 1798 means the port is
   exposed: uninstall (or fix your pf rules) before using the bridge.

## What the daemon does to stay safe

- Outbound connections only (to your Home Assistant and its DNS); it listens on no port. The
  control socket is outbound too and only ever leads to a push.
- The tunnel only ever connects to `127.0.0.1:22` on the unit, only when Home Assistant asks with
  the car's token, only while the ignition is on, and never while parked; `tunnel_allowed=0` in
  `settings.conf` disables it on the car side.
- Input from the tracer and from Home Assistant is parsed with fixed-size buffers; lines over
  16 KB are dropped; the VIN is never mapped or sent.
- No power-management requests (see [HOW_IT_WORKS.md](HOW_IT_WORKS.md#power-rules)), and none
  from the HMI module either.

## Reporting a vulnerability

Please open a private security advisory on the repository (GitHub → Security → Report a
vulnerability) rather than a public issue.
