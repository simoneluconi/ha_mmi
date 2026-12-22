# Troubleshooting

Start with the SD card's **`status`** action ([INSTALL.md](INSTALL.md#5-verify)): it writes
`ha_mmi/status.txt` with everything below, without changing anything on the unit.

## Where to look

| what | where | notes |
|---|---|---|
| installer log | `<card>/ha_mmi/log.txt` | every run, every step, why it failed |
| files before each change | `<card>/ha_mmi/backup/` | `lsd.sh.before_runN`, `traceConfig.properties.before_runN`, ... |
| daemon status | `/tmp/hamib_status` on the unit (copied into `status.txt`) | see below |
| daemon log | `/tmp/hamib.log` (+ `.1`), 256 KB cap; last 80 lines in `status.txt` | RAM only: gone after an MMI restart |
| test push | `check` action → `<card>/ha_mmi/check.txt` | the HTTP status and body Home Assistant returned |
| HMI module log | `/tmp/hamib_hmi.log`, 64 KB cap; first line and last 40 lines in `status.txt` (positions hidden) | RAM only; its first line says what the module decided at the MMI start |
| Home Assistant | *Settings → System → Logs* (logger `custom_components.ha_mmi`), *MMI Bridge → ⋮ → Download diagnostics* | the diagnostics redact the token and the location |

`/tmp/hamib_status` keys:

```
state=ok|offline|disabled|auth_error|error
last_push_ok=<uptime s of the last accepted push, 0 = never>
last_error=<text>
ignition=0|1   ignition_known=0|1   parked=0|1   dsi_connected=0|1
tunnel=off|connecting|up   connection=kept|none   version=...
control=off|down|up
awake_reporting=0|1   awake=off|on|stopped
```

- `offline`: the last push failed on the network (no data connection, DNS, timeout);
- `auth_error`: Home Assistant answered 401/403 (wrong token, entry disabled, IP banned); the
  daemon waits 10 minutes before trying again;
- `error`: TLS/certificate or other HTTP errors (see `last_error`);
- `dsi_connected=0`: the tracer port is not answering (tracer not enabled, or the HMI not up yet);
- `control=down` with the ignition on: the control socket is not connected, so commands from
  Home Assistant wait for the next regular push (up to a minute) instead of arriving at once.
  The log says why: "not offered by Home Assistant (HTTP 404 ...)" means an integration older
  than 0.2.3 or a proxy that does not pass WebSocket upgrades on `/api/` (retried every
  10 minutes); "no pong" means the connection died on the way (reconnected with backoff).
  `control=off` is normal with the ignition off.
- `awake=on`: the ignition is off, the MMI runs and the daemon reports at a reduced level
  (`parked=1` at the same time); `awake=stopped`: it stopped because the tracer stream closed,
  the MMI power state said the unit goes down, or after 30 minutes (the log says which:
  `awake reporting stopped: ...`); `awake=off`: the ignition is on or unknown, or
  `awake_reporting=0` in settings.conf.

## Nothing arrives in Home Assistant

1. **Wait a minute after the MMI starts.** The LTE data connection comes up about 45 s after
   boot; until then pushes fail with DNS/network errors and are retried. That is normal.
2. `status` action: `installed: yes`? If not, run `install` and read the `FAILED:` line.
3. `running: no`: is there an **off switch**? `/mnt/ota/app/hamib/off` (use `enable`), or a file
   named `hamib_off` in the root of an inserted SD card / USB stick (the M.I.B. card counts!).
   Did you restart the MMI after the install?
4. `state=offline`: no data connection. Check that the MMI itself is online (its own SIM, data
   enabled in the MMI's connection settings).
5. `state=auth_error`: the token in `hamib.conf` does not match the one in Home Assistant, or the
   *Car ID* does not match `car_id`. Fix `hamib/hamib.conf` on the card and run `install` again.
   If Home Assistant banned the car's IP, remove it from `ip_bans.yaml`.
6. `state=error` with a certificate message: the server certificate is not from Let's Encrypt,
   the hostname in `push_url` does not match it, or a pin (`pin_sha256`) no longer matches.
7. `dsi_connected=0`: the tracer is not running. `status.txt` lists the tracer settings; all 13
   interfaces must say `on` and `use.appender=telnet`. A firmware update may have reset them: run
   `install` again.
8. Run the `check` action and read `check.txt`.

## Some sensors stay "unknown"

Normal for some of them. The tracer only shows what the HMI subscribes to, and the car sends
many values only when they change: tyre pressures, for example, arrived on the test car with the
tyre menu open, and are `unknown` until the first reading after a daemon start. Some sensors are
never delivered on the test car. See [SENSORS.md](SENSORS.md) for each sensor's confidence and
the list of what is not available.

After the daemon restarts mid-drive, values that the car sends only on change (e.g. the
ignition) stay unknown until they change; the ignition is reported as `null` (unknown), never as
"off", until then.

## Battery low popup during long sessions

Long sessions with the ignition on and the engine off (installing, testing, capturing) drain the
battery. The car's energy management then shows a popup like *"Battery low: system will switch
off in 3 minutes"* (in the MMI language, e.g. Italian *"Batteria debole"*), and the MMI switches
off. The daemon is not the cause (it makes no power requests) and cannot prevent it.

- Run the engine for long sessions, or connect a battery charger / power supply.
- **Clamp the charger's negative lead to the body ground point**, not to the battery's negative
  post: the battery sensor sits on the negative post, and charging current that bypasses it is
  not seen by the energy management, which then still believes the battery is draining.

## The installer says FAILED

The last line names the first problem; `ha_mmi/log.txt` has the details. Nothing is left
half-written. Common ones:

| message | fix |
|---|---|
| `hamib/hamib.conf missing on the card` | copy `hamib.conf.example` to `hamib.conf` and fill it in |
| `push_url ... is still the example` / `car_token ... placeholder` / `too short` | put your own address and the whole token |
| `card file hamib/... missing` | unzip the whole `sd_installer.zip` to the card root |
| `... not found: is this an Audi MHI2 unit?` | the unit's layout differs: not supported (please open an issue with `status.txt`) |
| `the unit's own lsd.sh does not pass ksh -n` | `lsd.sh` was already broken or changed by something else; nothing was touched |
| `traceConfig.properties lacks lines for: ...` | a different firmware with a different tracer config; nothing was touched |
| `cannot remount /mnt/app read-write` | another tool holds `/mnt/app`; restart the MMI and try again |
| `the installed binary does not run` | wrong binary (not the QNX ARM build) or a damaged card |
| `the SD card ... is not writable` | write-protect switch, or a card M.I.B. cannot write to |
| `.../jars not found: unexpected HMI layout, module not installed` | the HMI folder differs from K3346's; the bridge itself is installed (steps 1-4 done) |
| `copying HamibMenu.jar ...` / `... differs from the card's copy` | a damaged card or a full `/mnt/app`; the old jar (if any) is untouched; check `ha_mmi/log.txt`, re-copy the zip, run `install` again |

## The HMI module

Run the `status` action first: the console prints `hmi module: ...` (installed, `cksum`,
firmware match, `hmi.conf`) and `hmi log: start, ...`, the module's own decision at the last MMI
start. Then:

| symptom | cause and fix |
|---|---|
| step 5 says `skipped: this firmware is not K3346` | the module is built for K3346 only (`/ifs/lsd.jxe` of 58131096 bytes); the bridge works without it, with no in-car page, GPS position or AdBlue sensors |
| step 5 says `skipped: hamib/HamibMenu.jar is not on the card` | unzip the whole `sd_installer.zip` of a release (or `hmi_module=no` is in `action.txt`: `skipped: hmi_module=no`) |
| no "Home Assistant" row, `hmi log:` missing | the MMI was not restarted since the install, or the jar is not in `jars/` (`hmi module: no`); restart the MMI (both rocker switches up + the rotary knob) |
| no row, `hmi log: start, ... mode off (off file ...)` | `hmi_off` is set (run `hmi_on`), or an SD card / USB stick with `hamib_hmi_off` was inserted at the MMI start |
| no row, `mode off (firmware guard: ...)` | the firmware is not K3346 (after a firmware update): run `uninstall`, or `install`, which says the same |
| no row, `mode probe (default, hmi.conf mode=none)` | no `hmi.conf`, or one without `mode=on`: run `hmi_on` (it writes the default `hmi.conf` if there is none) or set `mode=on` by SSH |
| no row, `mode off (hmi.conf)` | `mode=off` in `hmi.conf` |
| a checkbox row instead of the page | `row_style=checkbox` in `hmi.conf`, or `target_screen` is not 600003 |
| the page shows `State: daemon not running` | there is no `/tmp/hamib_status`: the daemon has not run since the MMI start (`disable`, `hamib_off`, or it failed to start); see [Nothing arrives](#nothing-arrives-in-home-assistant) |
| no pop-ups | *Show pop-ups* is off on the page, the ignition is off, `popups=off` in `hmi.conf`, or a more important pop-up or screen held it back (the log says `popup skipped (...)` with the reason) |
| no position in Home Assistant | *Send location* is off, the daemon is disabled, the ignition is off, or `gps=off`; the page's *Location* row and the log (`gps subscribed ...`, `gps released (...)`) say which |
| `engine_running` stays unknown or never changes | the module is older than 0.9 (`hmi log: start, hmi 0.8`), `engine=off` or `extra=off` in `hmi.conf` (`engine off (...)` in the start line), the daemon is disabled or the ignition off. In `/tmp/hamib_hmi.log`: `engine: view option engineSpeed 0 (not existing), not sampled` = the car does not offer the engine speed; `engine: window 1: 0 updates ...` and `engine: unknown (...)` = no valid engine speed arrives in the windows on this car (`engine=off` stops the sampling) |
| the stock *Clean Diesel (AdBlue)* row opens the Home Assistant page | your car's coding shows that row; set `row_style=checkbox` in `hmi.conf` ([HMI_MODULE.md](HMI_MODULE.md#switches)) |

**The MMI screen stays black or the HMI restarts in a loop after installing the module.**
The green menu belongs to the HMI, so the SD card cannot run. Restart the MMI once more (both
rocker switches up + the rotary knob). If it persists, connect by SSH (the M.I.B. SSH server
does not depend on the HMI; [EXTRAS.md](EXTRAS.md) for a USB Ethernet adapter) and move the
jar out of the class path:

```sh
mount -uw /mnt/app
mkdir -p /mnt/app/eso/hmi/lsd/jars_off
mv /mnt/app/eso/hmi/lsd/jars/HamibMenu.jar /mnt/app/eso/hmi/lsd/jars_off/
mount -ur /mnt/app
```

then restart the MMI. `sloginfo | grep -i -E "hamib|LinkageError|NoClassDef|VerifyError"`
shows a class-loading error, if any. Without SSH, a firmware update from SD rewrites
`/mnt/app` and removes the jar. Please open an issue with the log.

## Switching it off quickly

- `disable` action (stops it and keeps it off; `enable` reverses it);
- an empty file named `hamib_off` on an SD card or USB stick inserted at MMI start;
- in Home Assistant: disable the MMI Bridge entry (the car gets 403 and backs off for 10 min);
- the HMI module alone: `hmi_off` action (`hmi_on` reverses it), or an empty file named
  `hamib_hmi_off` on an SD card or USB stick inserted at MMI start;
- `uninstall` removes everything.
