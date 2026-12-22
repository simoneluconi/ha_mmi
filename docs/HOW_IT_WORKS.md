# How it works

```
 Audi MHI2 head unit (QNX 6.5)                                    Home Assistant
 ┌───────────────────────────────────────────────┐               ┌──────────────────────────┐
 │ HMI (Java) ──DSI──> car ECUs via the cluster  │               │ ha_mmi integration       │
 │     │                                         │   HTTPS POST  │  /api/ha_mmi/push        │
 │     └─ DSITracer: telnet 127.0.0.1:1798 ──┐   │  (LTE, TLS)   │  entities, device,       │
 │                                           v   │ ────────────> │  services, events        │
 │   hamib daemon: ha_sensors.map -> values ─────┼─  <── commands │                          │
 │   (/mnt/ota/app/hamib, started by lsd.sh)     │   in response │  /api/ha_mmi/control (WS)│
 │                                               │   <── "poke"  │  /api/ha_mmi/tunnel (WS) │
 └───────────────────────────────────────────────┘               └──────────────────────────┘
```

Five pieces:

1. **Audi's own DSITracer**, a diagnostic feature built into the HMI, switched on by the
   installer. It prints the HMI's DSI traffic as text on a local telnet port.
2. **`hamib`**, a small native daemon on the head unit. It reads that text stream, turns the
   interesting lines into sensor values with `ha_sensors.map`, and pushes them to Home Assistant.
3. **The HMI module** (`HamibMenu.jar`, firmware K3346 only), a small Java module inside the
   HMI: the "Home Assistant" page in the Car menu, pop-ups for messages, and the data the
   tracer cannot give (GPS position, AdBlue, engine running), handed to the daemon through files.
4. **The protocol**: one HTTPS request per push, commands ride back in the response; while the
   ignition is on, a small WebSocket lets Home Assistant ask for a push at once.
5. **`ha_mmi`**, the Home Assistant custom integration that receives the pushes and creates the
   entities.

## 1. The DSITracer

The MHI2 HMI is a Java application. It talks to the car (via the instrument cluster and the
car's buses) through *DSI* interfaces such as `DSICarKombi` (trip computer, service intervals),
`DSICarVehicleStates`, `DSIPowerManagement` or `DSICarAirCondition`. Audi built a tracer into the
HMI for development: when the file `/mnt/app/eso/hmi/lsd/dsitracer_activated` exists, the HMI
reads `/mnt/app/eso/hmi/lsd/traceConfig.properties` and logs the calls of the interfaces listed
there to the configured *appenders*.

The installer switches the tracer on, selects the `telnet` appender (port **1798**, plain text;
the stock setting is `client`, a binary protocol for Audi's PC tool on port 1800) and enables
full tracing for 13 car interfaces. A trace line looks like this:

```
27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#59423|{org.dsi.ifc.carkombi.BCTankLevel:1:60}|int:1
```

listener handle, interface, method, HMI uptime in ms, then the arguments (structs, arrays,
`int:`, `boolean:`, base64 strings, `$` = null). The full format is in
[tools/decoder/README.md](../tools/decoder/README.md) and [research/dsitracer.md](research/dsitracer.md).

Important properties:
- **The tracer is passive.** It shows what the HMI receives, nothing more. The HMI's car
  components subscribe their data when they start, with the HMI, if the MMI coding enables them;
  opening a screen adds nothing. Values the car does not offer to the MMI (view option
  NOT_EXISTING) never arrive. The daemon never sends requests to the car.
- Values arrive **on change**. A daemon started after the HMI has subscribed misses the first
  values until they change; that is why the installer starts `hamib` early in `lsd.sh`, before
  the HMI.
- **CPU cost** is negligible in practice (text formatting of a few hundred lines per minute).
- The trace contains the **VIN** (in `updateVINData`). The daemon refuses to map it and never
  sends it.

## 2. The daemon (`hamib`)

A single binary (~290 KB, C, mbedTLS 3.6 for TLS built in; it uses the unit's own `libc.so.3`
and `libsocket.so.3`), installed in `/mnt/ota/app/hamib/`
and started at every HMI start by one line in `/mnt/app/eso/hmi/lsd/lsd.sh`, through
`start.sh`, which exits at once if the daemon is switched off (`/mnt/ota/app/hamib/off`, or a file
`hamib_off` on an inserted SD card / USB stick) or already running.

What it does:
- connects to `127.0.0.1:1798`, reconnects with backoff;
- maps lines to sensors with `ha_sensors.map` (one line per sensor: interface#method, field
  path, guard, transforms, unit, device class, icon, name; see [SENSORS.md](SENSORS.md));
- pushes **only changed values**, event-driven: the first change opens a 1.5 s window, everything
  that changes inside it goes in the same request; at least 2 s between pushes; slowly ticking
  values (`@slow`: odometer, trips, temperatures) ride along or go out every 30 s; a heartbeat
  every 60 s so Home Assistant can deliver commands;
- sends the car's GPS position (when `send_location=1`): the HMI module (section 3; without
  it there is no position) subscribes to the navigation position (`DSINavigation`)
  and writes it to `/tmp/hamib_location` at most every 5 s while it changes; the daemon
  checks the file every 2 s (a `stat`, a read only when it changed) and sends each new
  position once, like a `@slow` value (with the next push, at the latest after the 30 s
  interval);
- sends the AdBlue data (`adblue_range`, `adblue_level`, `adblue_refill`, `adblue_refill_max`,
  `adblue_tank_volume`, `adblue_status`): the stock HMI on the test car does not subscribe it,
  so the HMI module subscribes it with the ignition on and writes
  `/tmp/hamib_extra`; the daemon checks it like the position file and publishes the values
  only while the car reports them as existing and valid, as `@slow` sensors. With the
  ignition off the module pauses and the sensors keep their last values;
- sends `engine_running` (a binary sensor): the car has no low-rate engine signal, so the HMI
  module subscribes the engine speed for a fraction of a second every few seconds (it updates
  at a high rate, and every update is also a tracer line), writes `engine_running=0|1|-1` to
  the same file at once when it changes, and the daemon pushes the change at once (not
  `@slow`), only with the ignition on; at ignition off it is off;
- keeps the HTTPS connection open while the ignition is on (one TLS handshake per drive instead
  of per push);
- keeps a control WebSocket (`/api/ha_mmi/control`) open while the ignition is on: when Home
  Assistant queues a command it sends a "poke" on it, and the daemon pushes at once, so the
  command arrives in about 1–2 s instead of with the next regular push (up to the 60 s
  heartbeat). The poke only means "push now": the command itself still comes in the push
  response. A ping every 45 s keeps it alive through the mobile network; the regular pushes
  go on as before, so a silently dead socket only costs the old wait. Closed at ignition off,
  never open while parked;
- keeps reporting at a reduced level while the MMI runs with the ignition off (*awake
  reporting*, `awake_reporting=1` in settings.conf, the default): pushes on change at least
  10 s apart and a heartbeat every 120 s, one connection per push, no control socket, no
  tunnel; it stops when the DSI stream closes or the MMI's power state says it goes down (see
  [Power rules](#power-rules));
- resolves DNS with its own small client, which reads the unit's resolver configuration from
  QNX's `confstr(_CS_RESOLVE)` (see [research/network.md](research/network.md#dns));
- executes commands from the response: `message` (stored in `messages.log` and the log; the
  HMI module shows it as a pop-up and on its page), `noop`, `tunnel_open` / `tunnel_close`
  (on-demand SSH tunnel),
  `reboot_mmi` (the "Reboot MMI" button: reboots the head unit, with guards);
- writes a status file `/tmp/hamib_status` and a log `/tmp/hamib.log` (256 KB cap), and keeps
  the last values in `state.dat` so nothing is lost across a power cut.

Configuration (`hamib.conf`) and every option: [daemon/README.md](../daemon/README.md).

## 3. The HMI module

`HamibMenu.jar` in `/mnt/app/eso/hmi/lsd/jars/`, which the HMI's `lsd.sh` puts on the Java
class path ahead of the firmware's own classes. It replaces one firmware class, the Activator
of the Car menu's HMI bundle, with an identical one that adds the module's screen factory and
model bank (stock objects on any error, on any firmware other than K3346, and when switched off).
Installed by the SD installer on K3346 only.

```
 HMI (Java)                                               files                    hamib
 ┌─────────────────────────────────────────────┐
 │ Car menu: "Home Assistant" page  <── reads ─────────── /tmp/hamib_status   <── writes
 │   checkboxes Active, Send location, ... ─── writes ──> settings.conf        ──> reads
 │ pop-up "HA: <text>"              <── reads ─────────── messages.log        <── writes
 │ DSINavigation (ATTR 28)  ─────────────────── writes ──> /tmp/hamib_location ──> location
 │ DSICarVehicleStates/Eco/... ──────────────── writes ──> /tmp/hamib_extra    ──> adblue_*,
 │   (+ ATTR 14 in short windows: engine speed)                                    engine_running
 └─────────────────────────────────────────────┘
```

- The page and the pop-ups reuse stock screens and widgets (the hidden AdBlue page of
  *Servicing & checks*, a pop-up of hybrid cars); no state of the HMI's state machine is added.
- The subscriptions are plain DSI notifications (`setNotification`), made only with the
  ignition on and the daemon enabled, and released at ignition off; also while the MMI runs
  with the ignition off they stay released (a new subscription could make the HMI's services
  ask the car for data with the ignition off). The module sends nothing to the car and makes
  no power-management call.
- All file work runs on the module's own thread; the HMI thread only builds rows and applies
  changes. The page re-reads the status every 2 s only while it is on screen.

User guide: [HMI_MODULE.md](HMI_MODULE.md). Internals and build:
[hmi_module/README.md](../hmi_module/README.md).

## 4. The protocol

`POST https://<your-ha>/api/ha_mmi/push` with `Authorization: Bearer <car_token>` and a JSON body:
version, car id, sequence numbers, event (`startup`, `update`, `ignition_on`, `ignition_off`),
ignition, `awake` (with the ignition off: whether more reports follow), the sensor schema (on
startup), the changed sensor values, the position (when it changed), command acks/results.
The response carries the suggested interval and pending commands. While the ignition is on the
car keeps the control WebSocket `/api/ha_mmi/control` open; Home Assistant sends
`{"t":"poke"}` on it when it queues a command, and the car pushes at once. The optional SSH
tunnel is a WebSocket on `/api/ha_mmi/tunnel` that the car opens on request. Full
specification: [PROTOCOL.md](PROTOCOL.md).

Home Assistant never connects to the car; the car always calls home (the control socket too).

## 5. The integration (`ha_mmi`)

A Home Assistant custom integration (config flow "MMI Bridge"). It checks the token, keeps one
device per car, creates entities from the schema as they appear, stores the last values (so
entities keep their state while the car is off), queues commands (`ha_mmi.send_message`,
`ha_mmi.send_command`), pokes the car over its control socket when it queues one, and runs
the LAN side of the SSH tunnel. Details:
[HOME_ASSISTANT.md](HOME_ASSISTANT.md).

## Power rules

The hard requirement: **the daemon must never keep the head unit awake.**

- It makes no power-management requests of any kind (no wake locks, no DSI power calls, no
  terminal-15 holds). It is a plain process; when QNX shuts down, it is killed.
- The ignition signal is terminal 15 from `DSIPowerManagement` (ClampSignal). When it goes off,
  the tunnel and the control socket are closed at once, then **one** final `ignition_off` push
  with all values is sent
  (10 s timeout). Only if it fails for a network reason (no LTE yet, DNS, timeout) it is retried
  every 5 s for up to 60 s after the switch-off (never more than 90 s), which is well inside the
  time the MMI stays on anyway. Then the daemon *parks*: no tunnel, no control socket, no kept
  connection until the ignition is on again. It keeps reading the local stream.
- An unknown ignition (e.g. the daemon restarted mid-drive and has not seen ClampSignal yet)
  never parks, and a short off/on flap at start-up is filtered.
- If the unit powers down in the middle of a push, nothing breaks: unsent values are re-sent from
  `state.dat` after the next start.
- The MMI itself stays on for about 1–3 minutes after ignition off, wakes (or boots) again for a
  while on unlock or door opening, and runs for a limited time when the driver switches it on
  with its power button. The IOC alone decides this. Background:
  [research/power.md](research/power.md).
- **Awake reporting** (`awake_reporting` in settings.conf, default 1). With `0` the parked daemon
  makes no network activity at all, exactly as before hamib 0.3.9: the MMI's wake-ups cause no
  traffic, values changed meanwhile go out at the next ignition on. With `1`, while the MMI runs
  parked, the daemon reports at a reduced level:
  - pushes on change at least 10 s apart (`awake_min_gap_s`), a heartbeat every 120 s
    (`awake_heartbeat_s`), each push on its own connection that it closes, with a 10 s deadline;
    no control socket, no tunnel, no reboot; at most 30 min (`awake_max_s`) per ignition-off
    period. A daemon that starts with the ignition off (the MMI booted after an unlock) reports
    from its start (a `startup` push with `"ignition": false`) instead of staying silent;
  - it stops as soon as the daemon sees the unit going down: the DSI stream closes (the HMI is
    gone; an awake push in flight is aborted, nothing more is sent), or the MMI power state
    (`updatePowerManagementState`) becomes `off`, `critical_temperature` or
    `standby_power_save` (an awake push in flight is aborted; if none was, one last push says
    `"awake": false`, one attempt of at most 3 s). The unit gives the daemon no other warning;
    the daemon reads nothing under `/dev/ooc` and does not run `sloginfo`;
  - it makes no request that the IOC or the power manager sees: pushes are plain HTTPS requests
    of a user process, like the final push that every version sends after ignition off, and
    no connection is held between them. That this traffic does not delay the shutdown is
    proven only by the car test below.
- The HMI module follows the same rule: no power-management call, its DSI subscriptions exist
  only with the ignition on and are released at ignition off (also while the MMI runs with the
  ignition off: awake reporting changes nothing in the module); with its page closed and the
  ignition off its thread only checks two small files every 10 s.

### Car test: awake reporting must not delay the shutdown

Only the car can prove it. Compare the time from the last car action to the MMI switching off,
three runs with `awake_reporting=0` and three with `awake_reporting=1`, everything else equal.

Preparation (once):
- hamib 0.3.9 installed, `enabled=1`, LTE working; a battery maintainer clamped to the body
  ground point (see [research/power.md](research/power.md#battery-energy-management-popup-and-chargers));
- SSH to the unit (Wi-Fi or USB Ethernet; the SSH tunnel is no use here: it closes at ignition
  off), Home Assistant open on a phone, a clock;
- a way to see when the MMI is off that does not involve hamib, the same in all six runs: a
  phone or laptop that *scans* for the MMI's Wi-Fi network without joining it (a Wi-Fi
  analyser app: the network disappears when the unit powers down), or, if that is not possible,
  a laptop joined to it that pings the unit once a second with timestamps (the reachability
  log of [research/power.md](research/power.md#how-long-the-unit-stays-on));
- read only: never `sloginfo -c`, nothing written under `/dev/ooc` (warnings at the top of
  [research/power.md](research/power.md)).

Switch the setting between the two series (the daemon re-reads it within 1 s; the other lines
of the file stay):

```sh
cd /mnt/ota/app/hamib
grep -v '^awake_reporting=' settings.conf > /tmp/settings.new
echo awake_reporting=0 >> /tmp/settings.new          # =1 for the second series
cat /tmp/settings.new > settings.conf
grep awake /tmp/hamib_status                         # awake_reporting=0, awake=off
```

One run (the same sequence every time):
1. Ignition on for at least 2 minutes (the daemon pushes, the control socket is up).
2. Over SSH, before switching off: `ls -l /mnt/ota/system/logs/` and save the OOC power log
   (`cat /mnt/ota/system/logs/ooc_power*`, copied to the PC or to an SD card as
   `ooc_before_<run>.txt`): plain files of the unit's on/off controller with its "ON time",
   "Standby time" and "Car time" counters. Then `grep awake /tmp/hamib_status` and close the
   SSH session (an open session is network traffic too).
3. Ignition off: time T0. Get out, close the door, lock the car with the key: time T1. Do not
   touch the car again.
4. The MMI powers down: time T2, from the Wi-Fi scan (or the last answered ping).
   In Home Assistant, note the times of the pushes after T0 (history of
   `sensor.<car>_last_seen`) and when `binary_sensor.<car>_mmi_awake` turns off.
5. After 10 more minutes: unlock and open the door (the MMI wakes or boots), SSH in, save the
   OOC power log again (`ooc_after_<run>.txt`).
6. Ignition on for a minute and off, then leave the car closed for 15 minutes before the next
   run (the car's buses asleep at the start of every run).

Measure T2 − T0 (ignition off to MMI off) and T2 − T1 (lock to MMI off), and the change of the
"ON time" and "Standby time" counters between the two copies of the OOC power log:

| run | awake_reporting | T2 − T0 | T2 − T1 | ON / Standby time change | pushes after T0 (times) | mmi_awake off at |
|---|---|---|---|---|---|---|

Pass:
- `awake_reporting=0` reproduces hamib 0.3.8: one `ignition_off` push without an `awake` key,
  no push after it, `mmi_awake` off with that push, `awake=off` in the status file;
- `awake_reporting=1`: the `ignition_off` push says `"awake": true`, pushes follow (on change,
  heartbeats 120 s apart) and none after T2;
- the three `=1` times are within the spread of the three `=0` times (no `=1` run longer than
  the longest `=0` run plus 15 s), and the OOC counters show no extra on-time. Otherwise set
  `awake_reporting=0` and report the six rows.

Afterwards, one observation run (not timed, `awake_reporting=1`): before step 3 start the
recorder on the M.I.B. SD card, `/mnt/ota/app/hamib/hamib record &` (it fsyncs every 2 s, so
the lines before the power-down survive; it ignores the end of the SSH session and ends with
the power-down; the files hold the VIN, keep them private). After the wake-up,
`grep -e updatePowerManagementState -e updateClampSignal
/fs/sda0/hamib_rec/T*.TXT` gives the power state sequence with the uptime of each line, and
`RECSTAT.TXT` the uptime of the last line before the power-down: which `POWERSTATE_*` values
arrive before the unit goes down, and how early, decides whether the `"awake": false` push can
reach Home Assistant in time (hamib's own log is in `/tmp`, lost with the power-down).

## Data use

Measured on the host and estimated for LTE:
- one TLS handshake per drive (about 4–7 KB) and after each idle minute;
- per push: about 250 bytes of HTTP headers plus the JSON (about 6.5 KB for the `startup` push
  with the schema, typically 150–300 bytes for updates);
- while driving that is one small request every few seconds (when values change) to every
  60 s (heartbeat): typically well under 1 MB per hour, a few MB at most when many values change
  all the time;
- with the ignition off: nothing with `awake_reporting=0`; with awake reporting, while the MMI
  runs, a TLS handshake plus a small push per change (at most one every 10 s) or heartbeat
  (every 120 s): about 150–250 KB per hour of awake MMI when nothing changes, and nothing
  once the unit is off;
- the control socket: one more TLS handshake per drive (4–7 KB), then a ping and its pong
  every 45 s, about 220 bytes on the wire each time: about 18 KB per hour of driving. A poke
  costs about 150 bytes plus the push it triggers.

The optional SSH tunnel uses what your SSH session uses, plus a WebSocket ping every 30 s.

## Files on the unit

| path | what |
|---|---|
| `/mnt/ota/app/hamib/hamib` | the daemon |
| `/mnt/ota/app/hamib/hamib.conf` | configuration with the car token (mode 600) |
| `/mnt/ota/app/hamib/ha_sensors.map` | sensor map |
| `/mnt/ota/app/hamib/start.sh` | boot starter (checks the off switches) |
| `/mnt/ota/app/hamib/settings.conf` | runtime settings (written by `hamib enable|disable` and by the HMI module's checkboxes) |
| `/mnt/ota/app/hamib/state.dat`, `messages.log` | last values, messages from Home Assistant |
| `/mnt/ota/app/hamib/install.state` | written by the SD installer (what to undo) |
| `/mnt/ota/app/hamib/off` | off switch (created by the `disable` action) |
| `/tmp/hamib_status`, `/tmp/hamib.log` | status and log (RAM, gone after a restart) |
| `/tmp/hamib_location` | last GPS position, written by the HMI module, read by the daemon (RAM) |
| `/tmp/hamib_extra` | AdBlue, engine running and other extra DSI data, written by the HMI module, read by the daemon (RAM) |
| `/mnt/app/eso/hmi/lsd/jars/HamibMenu.jar` | the HMI module (K3346 only; moved to `jars_off/` by `uninstall`) |
| `/mnt/ota/app/hamib/hmi.conf`, `hmi_off` | the module's switches; `hmi_off` = stock Car menu (`hmi_off` / `hmi_on` actions) |
| `/tmp/hamib_hmi.log` | the module's log (RAM, 64 KB) |
