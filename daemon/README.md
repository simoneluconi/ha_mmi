# hamib: Audi MHI2 → Home Assistant bridge

`hamib` is a small native daemon for the Audi A4 B9 head unit (MHI2, QNX 6.5.0 SP1,
Tegra 3 / Cortex-A9). It reads car data from the local DSITracer telnet stream
(`127.0.0.1:1798`), maps it to sensors with `ha_sensors.map`, and pushes the latest
values to the custom Home Assistant integration **`ha_mmi`** over HTTPS. Commands from
HA (messages, the on-demand SSH tunnel, "Reboot MMI") come back in each push response; while
the ignition is on, HA asks for that push at once over a small control WebSocket.

- one binary (`out/hamib-dyn`, ~290 KB, only the unit's `libc.so.3` and `libsocket.so.3`;
  or the static `out/hamib`, ~510 KB, for own use), mbedTLS 3.6.8 LTS vendored and linked in
- TLS 1.2/1.3 verified against bundled Let's Encrypt roots, hostname checked, **no
  certificate date checks** (the unit's clock reads 1970), optional SPKI pin
- event-driven pushes (changes go out ~1.5 s after they happen, bursts coalesced) over a
  kept-alive HTTPS connection while the ignition is on
- control socket while the ignition is on: a "poke" from HA makes it push at once, so queued
  commands arrive in about 1–2 s (see [Control socket](#control-socket-protocol-v12))
- own DNS client (the unit's nameserver lives in `confstr(_CS_RESOLVE)`, which a resolver that
  only reads `/etc/resolv.conf` does not see)
- never keeps the unit awake (see [Power rules](#power-rules))
- awake reporting: while the MMI runs with the ignition off (after an unlock, a door, the power
  button, or the minutes after a drive), reduced pushes (on change at least 10 s apart, a
  heartbeat every 120 s), no control socket, no tunnel; stops as the MMI goes down (see
  [Awake reporting](#awake-reporting))
- settings / status / messages files for the green menu and other local tools
- on-demand SSH tunnel over the same HTTPS endpoint (WebSocket)
- raw recorder mode for test drives

Protocol reference: [`docs/PROTOCOL.md`](../docs/PROTOCOL.md) (v1 push, v1.1 tunnel, v1.2
control socket).
Map grammar reference: [`tools/decoder/README.md`](../tools/decoder/README.md), section "Sensor map".
Installing on a car: [`docs/INSTALL.md`](../docs/INSTALL.md) (SD card, no Ethernet needed).
Paths in this file are relative to `daemon/`.

## Build

| command | result |
|---|---|
| `make host` | `build/host/hamib` (Linux/WSL, gcc) |
| `make test` | host build + unit tests + end-to-end tests (needs `python3`) |
| `make qnx-dynamic` | `out/hamib-dyn` for the unit, built in the `qnx65-armv7-toolchain:8.5` Docker image (see [DEVELOPMENT.md](../docs/DEVELOPMENT.md#the-daemon)), stripped, dynamically linked against the unit's `libc.so.3` and `libsocket.so.3` (interpreter `/usr/lib/ldqnx.so.2`). **The release binary**: it contains no QNX libc code (see [THIRD_PARTY.md](../THIRD_PARTY.md)) |
| `make qnx` | `out/hamib`, the same but static: it embeds QNX libc/libsocket code, so it is for your own unit only, never published |
| `make clean` | removes `build/` |

On Windows without make/gcc: `sh scripts/docker_test.sh` runs `make test` in the
`gcc:14` image (`sh scripts/docker_test.sh host` for the build only), and
`sh scripts/build_qnx.sh [static|dynamic]` does `make qnx` / `make qnx-dynamic`. hamib needs no
libm (own `floor`/`isfinite`), so the dynamic binary needs exactly the two libraries above,
which every MHI2 unit has (`/proc/boot/libc.so.3`, `libsocket.so.3`; the firmware's own
programs link the same ones).

The mbedTLS configuration is `src/hamib_mbedtls_config.h` (TLS client only). It has a
unique name on purpose: mbedTLS includes the config file with quotes, so a file called
`mbedtls_config.h` would silently resolve to mbedTLS's own full default config. `net.c`
refuses to compile if that happens.

Other scripts:
- `scripts/mask_capture.sh <capture> <out>`: copy a DSITracer capture with the VIN removed
  (used for `tests/fixtures/`);
- `scripts/gen_test_certs.sh`: regenerate the throw-away test PKI in `tests/certs/`.

## Files on the unit

Default layout (every path is configurable):

| path | what | written by |
|---|---|---|
| `/mnt/ota/app/hamib/hamib` | the binary | deploy |
| `/mnt/ota/app/hamib/hamib.conf` | config, holds `car_token` (secret) | deploy |
| `/mnt/ota/app/hamib/ha_sensors.map` | sensor map | deploy |
| `/mnt/ota/app/hamib/settings.conf` | runtime settings | `hamib enable/disable`, or any local tool |
| `/mnt/ota/app/hamib/state.dat` | last values + boot counter | daemon |
| `/mnt/ota/app/hamib/messages.log` | messages from HA, last 50 | daemon |
| `/mnt/ota/app/hamib/reboot.dat` | last `reboot_mmi` (boot counter, uptime, command id): the rate limit across the reboot | daemon |
| `/tmp/hamib_status` | status for `hamib status` and the SD installer's `status` action | daemon |
| `/tmp/hamib.log` | log, 256 KB cap, one rotation (`.1`) | daemon |

## Command line

```
hamib [-c CONFIG] [run]          daemon (default command)
hamib [-c CONFIG] status         print the status file
hamib [-c CONFIG] enable         set enabled=1 in settings.conf (atomic)
hamib [-c CONFIG] disable        set enabled=0 in settings.conf (atomic)
hamib [-c CONFIG] check          one test push, prints the HTTP status and body (uses the network)
hamib [-c CONFIG] [-m MAP] parse CAPTURE   offline: run a capture through the map, print values + body
hamib [-c CONFIG] record [DIR]   raw recorder (see below)
hamib [-c CONFIG] record --stop
hamib --version
```

Default `CONFIG`: `/mnt/ota/app/hamib/hamib.conf`. `check` sends `boot=0`, so the
integration treats it as older than any real daemon push.

## Configuration

`key=value` lines, `#` comments. Full example: `conf/hamib.example.conf`. Real config files
are git-ignored (`*.conf`).

| key | default | meaning |
|---|---|---|
| `push_url` | (required) | `https://ha.example.com/api/ha_mmi/push` |
| `car_token` | (required) | token from the `ha_mmi` config flow, sent as `Authorization: Bearer` |
| `car_id` | `a4b9` | `car_id` in every push |
| `tunnel_path` | push path with `push` → `tunnel` | WebSocket path, `/api/ha_mmi/tunnel` |
| `control` | 1 | 1 = keep the control socket open while the ignition is on, 0 = never (commands then wait for the next push) |
| `control_path` | push path with `push` → `control` | control WebSocket path, `/api/ha_mmi/control` |
| `control_ping_s` | 45 | control socket ping interval, 2..55 (below nginx's 60 s proxy read timeout); no frame from HA for 2 pings + 10 s = dead |
| `server_ip` | empty | skip DNS, connect to this IPv4 (SNI/Host/verification still use the URL host) |
| `dns_server` | empty | nameserver override, `ip[:port]` list; empty = `confstr(_CS_RESOLVE)`, then `/etc/resolv.conf`, then `127.0.0.1` |
| `ca_file` | empty | PEM bundle replacing the built-in roots |
| `pin_sha256` | empty | base64 SHA-256 of an SPKI (leaf or intermediate), comma separated, max 4 |
| `dsi_host`, `dsi_port` | `127.0.0.1`, `1798` | DSITracer telnet appender |
| `map` | `/mnt/ota/app/hamib/ha_sensors.map` | sensor map |
| `ignition_sensor` | empty | sensor id used as the power trigger; empty = `_ignition`, else `ignition` |
| `ignition_unknown` | `null` | what the `ignition` field says before the trigger sensor was seen: `null`, or `infer` = `true` while the stream delivered a line in the last 60 s |
| `ignition_grace_ms` | 3000 | an ignition-off that is the first value seen, or arrives within this time after (re)connecting to the stream, only counts if it is still off after this long (0 = off) |
| `awake_min_gap_s` | 10 | awake reporting: minimum time between two push starts (1..300) |
| `awake_heartbeat_s` | 120 | awake reporting: push without changes this often (2..3600) |
| `awake_max_s` | 1800 | awake reporting: at most this long per ignition-off period, then silence until the ignition is on (10..86400) |
| `coalesce_ms` | 1500 | push this long after the first change of a non-`@slow` sensor (bursts ride along) |
| `min_gap_ms` | 2000 | minimum time between two push starts |
| `interval_s` | 30 | regular interval while the ignition is on: `@slow` changes and location (1..3600) |
| `heartbeat_s` | 60 | push without changes this often (0 = only on change) |
| `keepalive` | 1 | reuse the HTTPS connection (HTTP/1.1 keep-alive) while the ignition is on |
| `keepalive_idle_s` | 60 | close the kept connection after this long without a push |
| `final_timeout_s` | 10 | ignition-off push window, 1..10 |
| `net_timeout_s` | 20 | timeout of a normal push |
| `first_push_delay_s` | 5 | collect values after start / ignition on before pushing |
| `dns_ttl_s` | 600 | reuse the resolved address this long |
| `state_path` | `/mnt/ota/app/hamib/state.dat` | persistence, empty = off |
| `state_save_s` | 300 | periodic save while values change (also saved at ignition off and exit) |
| `settings_path` | `/mnt/ota/app/hamib/settings.conf` | runtime settings |
| `status_path` | `/tmp/hamib_status` | status file |
| `messages_path`, `messages_keep` | `/mnt/ota/app/hamib/messages.log`, 50 | messages from HA |
| `reboot_path` | `/mnt/ota/app/hamib/reboot.dat` | `reboot_mmi` rate-limit record; empty = kept in memory only (lost with the reboot) |
| `location_path` | `/tmp/hamib_location` | GPS position written by the HMI module (see [Location](#location)); empty = not read |
| `location_stale_s` | 600 | a position whose `ts` does not change for this long with the ignition on is stale (0 = never) |
| `extra_path` | `/tmp/hamib_extra` | AdBlue data and `engine_running` written by the HMI module (see [AdBlue](#adblue-extra-file), [Engine running](#engine-running)); empty = not read and no `adblue_*` / `engine_running` sensors |
| `log_path`, `log_max_kb`, `log_level` | `/tmp/hamib.log`, 256, 2 | `-` = stderr; levels 0 error … 3 debug |
| `tunnel_target_port` | 22 | local port the tunnel connects to |
| `tunnel_idle_s` | 600 | close the tunnel after this long without channel traffic |
| `tunnel_open_timeout_s` | 15 | WebSocket connect + upgrade timeout |
| `rec_dir`, `rec_max_mb`, `rec_file_mb`, `rec_min_free_mb`, `rec_pidfile` | `/fs/sda0/hamib_rec`, 200, 5, 50, `/tmp/hamib_rec.pid` | recorder |
| `dry_run` | 0 | 1 = build pushes and log them, never touch the network |

The interval actually used is: `interval_s` from settings.conf if set, else `interval_s` from
the last HA response (clamped 10..300), else `interval_s` from the config.

## Sensor map

`hamib` implements the grammar of the decoder README exactly; `tools/decoder/dsi_sensors.py` is
the reference implementation, and both are tested against the masked captures:

```
<interface-short>#<method> <field-path>[?<guard>] <sensor_id> <transforms> <unit|-> <device_class|-> <icon|-> <name...>
```

- field path into the first argument (`-` = the argument itself), guards `path=v[,v]&...`,
  transform pipelines `raw int bool float_bits double_bits scale offset recip round neg_if enum`;
- hamib extensions: `b64` (base64 string), `na_le:<f>` / `na_ge:<f>` (value ≤ / ≥ f becomes
  `null`, e.g. the gearbox temperature reads -58 for a moment after start), `hold:<ms>` (not a
  value step: a change to the rest value 0/off/false only applies `<ms>` after the last other
  value; the blinker toggles 0↔2 every 400 ms and reads "right" while blinking, "off" 1.5 s
  after the last blink; `parse` uses the tracer timestamps as the clock), and optional
  trailing tokens after the name, in any order: **`@slow`** (changes of that sensor wait for the
  regular interval instead of triggering an immediate push) and **`@diag`** (the schema sends
  `"entity_category": "diagnostic"`); any line of an id can carry them;
- several lines per sensor id: the first line whose guard holds wins, none → unavailable (`null`);
- an `update*` whose trailing validity flag is not `int:1`, or a `$` first argument, makes all
  sensors of that line `null`;
- `bool`, and `enum`s whose targets are only `ON`/`OFF`, are `binary_sensor`s sent as JSON
  `true`/`false`; `device_class enum` sensors get `options` from the enum;
- `state_class`: `total_increasing` for ids containing `odometer`/`total_distance`, else
  `measurement` for numeric sensors with a unit;
- ids starting with `_` are internal: `_ignition` (power trigger), `_gps_lat`, `_gps_lon`,
  `_gps_acc`, `_gps_speed`, `_gps_heading` (→ `location`; a map that defines any of them is the
  location source instead of the HMI module's file; the default map defines none);
- VIN methods (`updateVINData` …) are refused by the map loader and ignored by the parser.

The ignition trigger is the sensor named by `ignition_sensor`; by default `_ignition`, or
`ignition` if the map has no `_ignition`. The map's `ignition` is **terminal 15 from
`DSIPowerManagementListener#updateClampSignal`** (ClampSignal {clampS, clamp15, clampX,
clamp50}; off 0:0:0:0, on 1:1:0:0 in capture6), which needs `DSIPowerManagement=full` in the
tracer config. Values `ON/true/1` = on, `OFF/false/0` = off, `null` = no change.

`conf/ha_sensors.map` is the only copy of the map in this repository (the decoder tools and
`docs/SENSORS.md` read it from here). The full sensor list is [docs/SENSORS.md](../docs/SENSORS.md);
what the default map does, by topic:

- **power**: `ignition` (clamp15) and `clamp_s` from ClampSignal, `mmi_power_state`
  (updatePowerManagementState, POWERSTATE_* enum), `battery_energy_state` (updateBEMState,
  the battery energy management level behind the "battery low, system off" popup, enum
  `bem_0`..`bem_4`, `bem_7`, `bem_21`) and
  `ignition_reason` (BCViewOptions field 4 reason). The BCViewOptions ignition heuristic is in
  the map as a comment only;
- **lights**: `lights_on` = MMI night design (DSIGeneralVehicleStates
  `updateDisplayDayNightDesign`, needs `DSIGeneralVehicleStates=full`). **An approximation**:
  the MMI switches to night design with the headlight switch; there is no low/high/fog
  distinction;
- **DSIGeneralVehicleStates**, mapped but never seen with a value on the test car:
  `dimmed_headlight`, `reverse_gear`, `standstill`, `parking_brake`, `fuel_warning`,
  `fuel_level_state`, `fuel_warning_secondary`; seen while driving: `speed_above_threshold`
  (updateCarVelocityThreshold, true above the HMI's speed threshold);
- **DynamicVehicleInfoMidFrequent**: `brake_pressed` = field 7 (driverIsBraking, 1 while
  shifting in capture5); `gear_selector` = field 9 (capture5: P, D, N, R, N, D, S, P with the
  firmware enum); `turn_signal` = field 2 (blinkingState, 0 off, 1 left, 2 right, 3 hazard) with
  `hold:1500`; `current_gear` = field 3 (engaged gear, 0 at a stop / neutral);
  `gearbox_oil_temperature` = field 1 with `int|na_le:-50` (reads -58 for a moment after start);
- **engine oil** from updateOilLevelData: `oil_level_status` (warnings enum), `oil_level` (raw
  bar graph value) and `oil_refill_volume` (refillVolume × 0.125 l, the HMI's refill table,
  guarded on unit 2 = litre);
- **tyres** from updateRDKTireDisplay (subscribed at HMI start; on the test car the values
  arrived with the tyre menu open, so they keep the last reading): `tyre_pressure_fl/fr/rl/rr` (bar, 0.1 bar units, 32768 = n/a, guarded on
  unit 0 = bar), `tyre_temp_fl/fr/rl/rr` (°C, ≤ -50 = n/a), `tyre_state_fl/fr/rl/rr`
  (RDKWHEELSTATE enum) and the summary `tyre_state`;
- **`@slow`** on `odometer`, `range`, `trip_short_distance`, `trip_short_avg_speed`,
  `trip_short_time`, `trip_long_distance`, `trip_long_avg_speed`, `trip_long_time`,
  `trip_short_avg_consumption`, `trip_long_avg_consumption`, `oil_change_due_km`,
  `inspection_due_km`, `gearbox_oil_temperature`, `brake_pressed`, `current_gear`, the per-wheel
  tyre sensors (and on the commented lines `outside_temperature`, `oil_temperature`,
  `current_consumption`, `battery_voltage`);
- **disabled** (commented out): `low_beam`, `high_beam`, `fog_light_front`, `fog_light_rear`,
  `daytime_running_lights`, `acc_active` (all from `DynamicVehicleInfoMidFrequent`): with low
  beam, high beam and fog lights on (capture3/5, owner confirmed) those fields stay 0. Better
  no sensor than a wrong "off";
- **not available on this car** (commented out, view option NOT_EXISTING even with the engine
  running): `outside_temperature`, `oil_temperature`, `battery_voltage`, `current_consumption`,
  `refuel_volume`, `climate_ac` (A/C flag), `climate_temp_left` (set temperature). AdBlue is
  not subscribed by the stock HMI on this car (MMI coding channel 53); it comes from the HMI
  module's extra file instead (see [AdBlue](#adblue-extra-file)).

The reference decoder `tools/decoder/dsi_sensors.py` accepts the hamib extensions (`@slow`,
`@diag`, `na_le`, `na_ge`, `b64`, `hold`); `@slow`, `@diag` and `hold` are push-timing and
schema rules of the daemon, which the offline decoder parses but does not apply.

Before the ignition sensor has been seen (hamib started after the HMI subscribed, so only
changes arrive), the push carries `"ignition": null`, never `false`. If the integration cannot
handle `null`, `ignition_unknown=infer` reports `true` while the stream is alive (a line in the
last 60 s); the power logic itself never acts on the inferred value. Starting hamib before the
HMI subscribes avoids the gap altogether.

## Behaviour

- **Stream**: connects to the DSITracer, reconnects with backoff 1 → 60 s. Lines longer than
  16 KB are dropped. Only the latest value per sensor is kept (fixed table, ≤ 200 sensors).
- **Pushes** (ha_mmi protocol v1): `POST` with changed sensors only, event driven:
  - the first change of a normal sensor (or a new command result) opens a `coalesce_ms`
    window (1.5 s); everything that changes in the window goes in the same request, so the
    burst at ignition on/off is one push (tested: 50 changes → 1 push);
  - at least `min_gap_ms` (2 s) between two push starts;
  - `@slow` sensors (odometer, trip, consumption, temperatures, AdBlue) and the location wait
    for the regular `interval_s` (30 s), or ride along with the next event-driven push;
  - `heartbeat_s` (60 s) without any change, so HA can deliver commands;
  - a poke on the control socket: at once, at least 0.5 s (not `min_gap_ms`) after the
    previous push start, after any backoff; pokes that arrive before it starts are one push
    (see [Control socket](#control-socket-protocol-v12)). The interval and the heartbeat are
    the same with and without the control socket;
  - `startup`: first push after the daemon starts (after `first_push_delay_s`), with `schema`
    and the full sensor set; `ignition_on`: first push after the ignition comes back;
    `ignition_off`: full sensor set, see power rules;
  - with the ignition off and the MMI running: see [Awake reporting](#awake-reporting).
- **Connection**: while the ignition is on the HTTPS connection is kept (HTTP/1.1 keep-alive),
  so a push costs one request/response instead of a TLS handshake (~1 s and several KB on LTE).
  Before reuse the connection is checked (a server-side close is detected and a new one
  opened; a request that fails on a reused connection before any response byte is retried once
  on a new connection). Closed after `keepalive_idle_s` (60 s) without pushes, after a 401, when
  disabled, and always with the ignition-off push (`Connection: close`).
- **DNS**: own UDP A-record client: nameservers from `dns_server`, else `confstr(_CS_RESOLVE)`
  (QNX in-memory resolv.conf, `nameserver_127.0.0.1` = dnsmasq on the unit), else
  `/etc/resolv.conf`, else 127.0.0.1; `/etc/hosts` and IP literals first. 2 s per try, 3 tries
  per server, bounded by the push deadline; CNAMEs followed; result cached `dns_ttl_s`; the
  last good address is reused when DNS fails. `server_ip` skips DNS entirely.
  - `seq` counts requests within a boot; `boot` is persisted in `state.dat` (random if there is
    no state file).
- **Commands** in the response: `message` → appended to `messages.log` as
  `<uptime_s> <id> <text>` (last 50 lines kept) and logged; the text keeps up to 2000 bytes
  (Home Assistant's 500 characters, also all 4-byte emoji), longer text is cut at a UTF-8
  character boundary (every truncation in hamib is); responses up to 128 KB (a full queue of 20
  long commands) are accepted; `noop`; `tunnel_open`,
  `tunnel_close`; `reboot_mmi` (see [Reboot MMI](#reboot-mmi-reboot_mmi)); anything else →
  `results.ok=false, msg="unsupported"`. Every command id is acked once; re-delivered ids are
  ignored. Acks/results **never trigger a push by themselves**: they ride on the next event,
  interval (30 s) or heartbeat push, so HA re-issuing a refused `tunnel_open` causes no push
  loop. Only a real tunnel state change (tunnel opened, or closed by `tunnel_close`), a
  `reboot_mmi` result (HA never re-issues a `reboot_mmi` after its ack) and the first results
  after a poke push that brought new commands push promptly (one push, ~2 s later; it does not
  repeat).
- **Location**: see [Location](#location). **AdBlue**: see [AdBlue](#adblue-extra-file).
  **Engine running**: see [Engine running](#engine-running) (not `@slow`).
- **Offline**: values stay in RAM until a push is accepted (a value that changes during a push
  stays pending). Network errors back off 15 s → 300 s while the ignition is on. HTTP 401/403
  pauses all pushes for 10 minutes (HA's ip_ban). `state.dat` keeps the last values and which
  ones were not delivered, so they go out after the next start.

## Location

The GPS position comes from the HMI module (`hmi_module/`, [docs/HMI_MODULE.md](../docs/HMI_MODULE.md)) that subscribes to the
navigation position (`DSINavigation`) and writes `location_path` (`/tmp/hamib_location`): at
most every 5 s, only when the position changed and has a fix, atomically (temp file + rename,
or an in-place rewrite on `/dev/shmem`). It deletes the file when `send_location=0` and keeps
it after ignition off (last position). One line, ending in a newline:

```
lat=<deg> lon=<deg> alt=<m> speed=<km/h> heading=<deg> state=<n> ts=<module ms> fix=1 raw_lat=<int> raw_lon=<int> raw_speed=<cm/s> rel=<n> hdop=<n>
```

- **Polling**: a `stat` about every 2 s; the file is read only when its mtime, size or inode
  changed, and at least after 10 unchanged checks (20 s; a safety net in case a file system
  does not update the mtime on an in-place rewrite). Not read while `enabled=0`, while
  `send_location=0`, or when the map defines `_gps_*` ids (the map wins). Right before the
  ignition-off push the file is checked once more (the parking position).
- **Validation**: ignored are an empty file, a truncated line (no final newline: being
  written; read again at the next check), more than one line or more than 512 bytes, a
  missing `lat`, `lon` or `ts`, `fix` other than 1, |lat| > 90, |lon| > 180, and lat = lon = 0.
  `ts` must be digits. `speed` (0..500) and `heading` (0..360; 65535 = invalid) are optional:
  an invalid value is left out, the position still counts. Other keys are ignored. Each
  problem is logged once (truncated reads only at debug level); coordinates are never logged.
- **New position** = a different `ts` (the same `ts` with other content is not new). It is
  stored with a version counter and sent once in `location` {`lat`, `lon`, `speed_kmh`,
  `heading`} (6 decimals for lat/lon, 1 for speed and heading; no `acc_m`, the file has none;
  `heading` only when valid). It counts like a `@slow` value: it never opens a coalescing
  window, it rides along with the next push or goes out at `interval_s` (30 s), and
  `min_gap_ms` applies as to any push. A module writing every 5 s therefore causes at most one
  extra push per interval. `startup` and `ignition_off` (full set) repeat the last position.
- **Stale**: when `ts` does not change for `location_stale_s` (600 s) of ignition-on time
  (the clock restarts at every new position and at every ignition on; an unknown ignition
  counts as on), the position is stale: logged once, `location=stale` in the status file,
  and no longer repeated in full pushes. A stale position that Home Assistant does not have
  yet is still delivered. A new `ts` ends it. A parked car (position unchanged, ignition on)
  becomes stale too; nothing is lost, Home Assistant keeps the last position.
- **send_location=0**: the stored position is dropped (nothing pending, nothing in full
  pushes) and the file is not read; set back to 1, the file is read afresh.
- The position is not stored in `state.dat`: the file in `/tmp` outlives a daemon restart, and
  the first read after a start counts as new (sent in `startup`).

## AdBlue (extra file)

The stock HMI on the test car does not subscribe the AdBlue data (`DSICarVehicleStates`
attribute 18, `DynamicVehicleInfoSCR`; its AdBlue component needs MMI coding channel 53), so the
tracer never shows it. The HMI module (jar 0.8) subscribes it, plus a few other attributes,
with the ignition on and writes what arrives to `extra_path` (`/tmp/hamib_extra`): plain ASCII,
one `key=value` per line, a final newline, atomically, at most every 5 s and only when something
changed. With the ignition off it releases the subscriptions and rewrites the file once with
`extra_state=paused` and the last values. The keys hamib reads (others are ignored, the order
does not matter):

```
extra_state=on|paused
vinfo_n=<updates>  vinfo_valid=<0 unknown, 1 valid, 2 invalid>  scr_view=<0 not existing, 1 not accessible, 2 normal, -1 null>
scr_n=<updates>  scr_valid=<0|1|2>  scr_range=<int>  scr_range_unit=<0 km, 1 mi>  scr_level=<0..255>
scr_refill_min=<float|nan>  scr_refill_max=<float|nan>  scr_tank_volume=<float|nan>  scr_volume_unit=<2 litre>
scr_status=<SCRSTATE 0..7>
```

- **Sensors**: declared like map lines (built into hamib, `extra_lines` in `src/extra.c`, all
  `@slow`) when `extra_path` is set: `adblue_range` (km), `adblue_level` (%), `adblue_refill`
  and `adblue_refill_max` (L, `volume_storage`), `adblue_tank_volume` (L, diagnostic) and
  `adblue_status` (enum `init`, `normal`, `warning_1`, `warning_2`, `system_error`, `tilt`,
  `frozen`, `warning_3`). Full list: [docs/SENSORS.md](../docs/SENSORS.md#adblue-from-the-hmi-modules-extra-file).
  An id that the map defines itself is not set from the file (the map wins; logged at start).
  On a car without AdBlue the entities exist and stay unknown; `extra_path=` removes them.
- **Polling**: as the location file: a `stat` about every 2 s, a read only when mtime, size or
  inode changed, and at least every 20 s; once more right before the ignition-off push. Not
  read while `enabled=0`.
- **Validation**: ignored are an empty file, a file whose last line has no final newline
  (being written; read again at the next check), a file larger than 4096 bytes or with a NUL
  byte, and a file without `extra_state=on` or `paused`. Lines without `=` and unknown keys are
  ignored. Each problem is logged once.
- **Publish rules** (with `extra_state=on`): the values are published only when `vinfo_valid=1`,
  `scr_view=2` and `scr_valid=1`. `scr_view=0` (the car has no AdBlue data) makes every
  `adblue_*` sensor `null`. Anything else keeps the last values: no data yet (`vinfo_n` /
  `scr_n` 0 or the keys missing), `vinfo_valid` or `scr_valid` not 1, `scr_view` 1 or -1 (the
  bus going to sleep around ignition off can do this before the module pauses). Within a
  published group each value is checked on its own: a missing key keeps its sensor; `nan`, a
  number out of range or another unit makes it `null`: `scr_range` 0..100000 with
  `scr_range_unit=0` (km), `scr_level` 0..100 (a byte, so 101..255 is not a level),
  volumes 0..1000 with `scr_volume_unit=2` (litres, 2 decimals), `scr_status` 0..7.
- **Kept values**: `extra_state=paused` and a missing file keep the last values (the car still
  has its AdBlue with the ignition off). They are stored in `state.dat` like map values, so they
  also survive a restart of the daemon or the unit.
- **Timing**: the sensors are `@slow`: a change never opens a coalescing window, it rides
  along with the next push or goes out at `interval_s`; `min_gap_ms` applies. A value that is
  rewritten unchanged is not a change.
- **No staleness timer** (unlike the location): the module writes only on change and AdBlue
  changes slowly, so an old file is normal and its values are still right.
- **Log**: the file state (`extra_state=on` / `paused` / no usable file) and the publish outcome
  with its code (for example `extra: AdBlue not accessible, last values kept: scr_view=1`), once
  per change; values are never logged.
- **Not published** (other groups of the file; found invalid or not existing on the test car):
  battery voltage (view option NOT_EXISTING), outside / oil / coolant temperature view options
  (NOT_EXISTING, also with the module's own subscription), start/stop state and BCmE
  consumption (`DSICarEco`, validity flag invalid). The view options of engine speed and
  vehicle speed exist (state 2) in `DynamicVehicleInfoHighFrequent`; their data attribute is
  not subscribed all the time (update rate), and no engine speed or vehicle speed value is
  published: the engine speed is only sampled for [Engine running](#engine-running). See
  [docs/research/dsi_fields.md](../docs/research/dsi_fields.md).

## Engine running

`engine_running` is a `binary_sensor` (device class `running`, name "Engine running") from the
same extra file, written by the HMI module 0.9 or later. The car gives the MMI no low-rate
"engine running" signal (see [docs/research/dsi_fields.md](../docs/research/dsi_fields.md#engine-running)),
so the module samples `DynamicVehicleInfoHighFrequent.engineSpeed` (`DSICarVehicleStates`
attribute 14) in short windows: subscribed for 0.6 s (up to 1.5 s when no value comes), once
every `engine_period` seconds (`hmi.conf`, default 4), only with the ignition on and the engine
speed view option at 2. The keys hamib reads:

```
engine_running=<1 running, 0 stopped, -1 unknown>   (left out until the first window of an ignition cycle)
view_engine_speed=<0 not existing, 1 not accessible, 2 normal, -1 null>
```

- **Module side** (details: [hmi_module/README.md](../hmi_module/README.md#engine-sampler)):
  running at `engineSpeed` >= 400 rpm, stopped at <= 100 rpm, in between (cranking, spinning
  down) the previous state, stopped if there is none; the last value of a window counts. Three
  windows in a row without a valid value: `-1`. A change of `engine_running` is written at once,
  not after the 5 s of the other keys.
- **Declared** like a map line, built into hamib (`extra_lines` in `src/extra.c`):
  `hamib_extra#engine_running - engine_running bool - running mdi:engine Engine running`.
  Not `@slow`: a change opens the coalescing window like a tracer value, so a start or a stop
  reaches Home Assistant within about 2 s (file check) + `coalesce_ms` of the module's write.
- **Publish rules**: applied only while the ignition is on (`ignition` = 1); with the ignition
  off or unknown the file's value is ignored. `1` = on, `0` = off, `-1` or anything else = `null`
  (unknown). `view_engine_speed=0` (the car has no engine speed) = `null`. No `engine_running`
  key (no window yet in this ignition cycle, `engine=off`, a module before 0.9), `extra_state=paused`
  and a missing file keep the last value. Not gated by the AdBlue view options or validity.
- **Ignition off**: at a confirmed ignition off (after `ignition_grace_ms` when it applies)
  hamib sets `engine_running` off itself, before the final push: no engine runs without
  terminal 15, and the module stops sampling then. With the ignition on again it stays off until
  the module's first window says otherwise. The value is stored in `state.dat` like the others.
- **Log**: each change of the outcome, for example `extra: engine running`,
  `extra: engine unknown (no valid engine speed), null`, `extra: engine stopped (ignition off)`.
- **Load**: each window adds the updates of `DynamicVehicleInfoHighFrequent` during that window
  to the DSITracer stream (the attribute is traced at `full`; one line per update, a few hundred
  bytes). hamib parses the header of each line and finds no map line for the method: no sensor
  work. The rate is not known from the firmware; the module logs the update count of its first
  window and every 100 windows (`/tmp/hamib_hmi.log`), so the car test measures it.
  `engine_period` (2 to 60 s) trades the delay against that load; `engine=off` turns it off.

## Power rules

The hard requirement: **the daemon must never keep the head unit awake.**

- No wake locks, no power-manager or DSI power requests, no `ClampState`/KL15 holds: hamib
  never talks to any power API. It is a plain process; when QNX shuts down it is killed. The
  only exception is `reboot_mmi` (see [Reboot MMI](#reboot-mmi-reboot_mmi)): a reboot that Home
  Assistant asks for while the ignition is on.
- Ignition off (trigger sensor goes off): the tunnel and the control socket are closed at
  once, then **one**
  `ignition_off` push with the full sensor set is sent within `final_timeout_s` (≤ 10 s, hard
  cap). A push already running when the ignition goes off has its deadline pulled in to the
  same window. With `awake_reporting=1` it carries `"awake": true` (reports follow), with
  `awake_reporting=0` the body is the one of 0.3.8 (no `awake` key).
- Only a **definite** off counts (clamp15 = 0); an unknown ignition (daemon restarted mid-drive:
  ClampSignal is only sent on change) never parks. An off that is the first value seen, or that
  arrives within `ignition_grace_ms` (3 s) of connecting to the stream, must persist for 3 s
  (on the car an off at start can be followed by on 0.4 s later). If the ignition comes back
  while the final push is in flight, the daemon does not park: it logs it and sends an
  `ignition_on` push. Every ignition transition is logged with the tracer line that caused it.
- If the final push fails for a network reason (DNS, connect, connection dropped, timeout; not
  a certificate error), it is retried every 5 s until max(`final_timeout_s`, 60 s) after the
  switch-off, never longer than 90 s (autostart: the MMI can boot with the ignition off while
  LTE only comes up at ~45 s). Then the daemon parks.
- If the ignition was never on in this boot and no push ever succeeded, a switch-off sends no
  final push at all: nothing changed since the last one.
- After that the daemon is **parked**: no tunnel, no control socket, no kept connection (the
  ignition-off push closes it) until the ignition is on again. With `awake_reporting=0` there
  is no network activity at all (no pushes, heartbeats, DNS): values changed while parked are
  sent at the next ignition on. With `awake_reporting=1` (the default) the only traffic is
  [awake reporting](#awake-reporting) while the MMI runs. Either way it keeps reading the local
  stream (no wakeups of its own: it sleeps in `poll`).
- If the unit powers down in the middle of a send, nothing breaks: the next start re-sends what
  was not acknowledged (from `state.dat`).
- `SIGTERM`/`SIGINT`: aborts any network wait immediately, saves `state.dat`, exits.
- CPU: everything is event driven (`poll` with timeouts, at most one wakeup per second for the
  settings check); measured 0 CPU ticks over 10 s idle on the host. Memory: fixed tables, no
  growth; ~3.6 MB RSS on the host with the tunnel up.

### Awake reporting

The MMI also runs with the ignition off: for 1–3 minutes after a drive, after an unlock or a
door opening (it boots or wakes), and when the driver switches it on with its power button.
The IO controller (IOC) alone decides how long, from the ignition, the doors, the keys and the
power button. While it runs, hamib keeps reporting at a reduced level.

- **When**: parked after a definite ignition off (the final push is done or was not needed),
  `enabled=1`, `awake_reporting=1` (settings.conf, default 1), the DSI stream connected (the HMI
  runs), the last `mmi_power_state` seen in this run not saying that the MMI goes down (see
  below), and for at most `awake_max_s` (30 min) per ignition-off period. A daemon that starts
  with the ignition off (the MMI booted after an unlock) parks after the 3 s grace of the first
  off and reports from there: its first push is the `startup` push (schema, full set,
  `"ignition": false`), after `first_push_delay_s`.
- **What**: pushes on change, coalesced (`coalesce_ms`), at least `awake_min_gap_s` (10 s)
  apart; `@slow` values and the location at `interval_s` or riding along; a heartbeat every
  `awake_heartbeat_s` (120 s). `event` is `update` (or `startup`), `"ignition": false`,
  `"awake": true`. Each push opens its own connection and closes it (`Connection: close`, no
  kept connection), with a deadline of `min(net_timeout_s, 10)` s; network failures back off
  15 s → 300 s as usual, the 401 pause applies. The values are whatever the stream and the
  module's files still deliver: the DSITracer lines the HMI still receives, the AdBlue values
  kept from the extra file (the module pauses with the ignition off), `engine_running` off, the
  position only if the module writes a new one (it pauses too, so in practice none).
- **Never**: no control socket (no pokes; commands wait for the next push, at most the
  heartbeat), no tunnel (`tunnel_open` is refused with `ignition off`), no `reboot_mmi`
  (refused with `ignition off`), no kept connection.
- **Stop signals** (the shutdown is never announced to hamib; it uses what it already sees):
  - the DSI stream closes (the HMI is gone: the unit is shutting down): reporting stops at
    once, an awake push in flight is aborted, nothing more is sent; it resumes only if the
    stream connects again;
  - `mmi_power_state` (the map's `updatePowerManagementState`, POWERSTATE_*) becomes `off`,
    `critical_temperature` or `standby_power_save`: reporting stops, an awake push in flight
    is aborted. If no push was cut short, one last push with `"awake": false` goes out (one
    attempt, 3 s at most, only while pushes work), so Home Assistant knows at once. Another
    power state value lets reporting run again (the IOC kept the MMI up, e.g. a door opened);
    `null` changes nothing; a value restored from `state.dat` never counts. Every power state
    change is logged (`MMI power state <value> (ignition <n>)`): the car test reads the
    sequence before a shutdown from it. Which of these values the HMI receives before the
    power goes is not known yet (**inferred**; the car test shows it); the observed values so
    far are `on` with the ignition and `standby` after ignition off;
  - `awake_max_s` reached: one `"awake": false` push, then silence until the ignition is on;
  - `awake_reporting=0` while reporting: one `"awake": false` push, then silence;
  - `enabled=0`: silence (no push);
  - ignition on: normal mode (`ignition_on` push, control socket); the next ignition-off
    period has its own `awake_max_s`.
- **What it does not use**: no power API, no DSI request, nothing under `/dev/ooc` (not even
  `pwrstate`), no `sloginfo` (its `IOC shutdown request` lines would need a process every few
  seconds and the whole log parsed each time; the power state on the stream comes first anyway).
- **Why it cannot keep the unit awake** (design; the proof is the car test in
  [docs/HOW_IT_WORKS.md](../docs/HOW_IT_WORKS.md#power-rules)): pushes are plain HTTPS requests
  of a user process, like the final push that every version sends after ignition off; hamib
  makes no request that the IOC or the power manager sees, holds no connection between pushes,
  and a push in flight never delays anything (QNX kills the process when the unit goes down; an
  unacknowledged value is re-sent after the next start). `awake_max_s` bounds the traffic even
  if the IOC kept the MMI up for an unexpected reason.
- **Status file**: `awake_reporting=0|1` (the setting) and `awake=on|off|stopped` (`on`
  reporting; `stopped` parked with `awake_reporting=1` but stopped by the stream, the power
  state or `awake_max_s`; `off` otherwise: ignition on or unknown, `awake_reporting=0`,
  disabled). `parked=1` stays as before. The log has every start and stop with its reason
  (`awake reporting: the MMI runs with the ignition off ...`, `awake reporting stopped: ...`).
- **Data**: one TLS handshake per push (4–7 KB) plus the push: with nothing changing, a
  heartbeat every 2 minutes, about 150–250 KB per hour of awake MMI.

## Settings, status, messages

hamib has no HMI page; these files are the interface for `hamib enable|disable|status`, the SD
installer and any other local tool (the HMI module reads `settings.conf` for `send_location`).

**`settings.conf`** (`settings_path`), written by `hamib enable|disable` or by hand;
re-read within ~1 s when its mtime/size/inode changes; missing file = defaults:

| key | default | effect |
|---|---|---|
| `enabled` | 1 | 0 = no network activity at all and the stream is closed |
| `send_location` | 1 | 0 = omit `location`, drop the stored position, do not read the location file |
| `interval_s` | unset | 10..300, overrides the server-suggested interval |
| `show_popups` | 1 | stored and exposed in the status file only (no effect in the daemon) |
| `tunnel_allowed` | 1 | 0 = refuse `tunnel_open` and close an open tunnel |
| `awake_reporting` | 1 | 1 = [awake reporting](#awake-reporting) while the MMI runs with the ignition off; 0 = silence after the ignition-off push (the behaviour of 0.3.8) |

Write it atomically (temp file + rename), as `hamib enable|disable` does.

**Status file** (`status_path`, default `/tmp/hamib_status`, read by `hamib status` and the SD
installer's `status` action), rewritten atomically at most
every 2 s when something changes:

```
state=ok|offline|disabled|auth_error|error
last_push_ok=<uptime s of the last accepted push, 0 = never>
last_error=<text>
pending_cmds=<command results waiting for the next push>
ignition=0|1
version=0.3.9
enabled=1  send_location=1  show_popups=1  interval_s=30  tunnel_allowed=1
parked=0|1  dsi_connected=0|1  boot=<n>  seq=<n>  uptime=<s>
tunnel=off|connecting|up  ignition_known=0|1  connection=kept|none
location=off|map|none|ok|stale
extra=off|none|ok|paused
control=off|down|up
awake_reporting=0|1  awake=off|on|stopped
```

(one `key=value` per line; the second block lists extra keys). `offline` = last push failed on
the network; `error` = TLS/certificate or other HTTP errors; `auth_error` = 401/403.
`ignition=0` with `ignition_known=0` means "not seen yet". `location`: `off` (`send_location=0`
or no `location_path`), `map` (the map's `_gps_*` ids), `none` (no usable position in the file
yet), `ok`, `stale` (see [Location](#location)). `extra`: `off` (no `extra_path`), `none` (no
usable extra file: missing, malformed or without `extra_state`; the AdBlue values are kept),
`ok` (`extra_state=on`), `paused` (`extra_state=paused`); see [AdBlue](#adblue-extra-file).
`control`: `off` (not wanted now: ignition off or unknown, parked, `enabled=0`, `control=0`),
`up` (connected), `down` (wanted but not connected: connecting, waiting for the next attempt
after a drop or a dead socket, or refused by HA, e.g. 404 from an integration older than
0.2.3); see [Control socket](#control-socket-protocol-v12). `awake_reporting`: the setting;
`awake`: `on` (awake reporting), `stopped` (ignition off and `awake_reporting=1`, but stopped by
a closed stream, the power state or `awake_max_s`), `off` (otherwise); see
[Awake reporting](#awake-reporting).

On the unit `/tmp` is a link to `/dev/shmem`, which does not support `rename()`. All
"atomic" writes (status, messages, settings, state, pid file) therefore fall back to writing the
file in place when the rename fails (logged once), and log rotation falls back to truncating the
log. Without this fallback the status file would never appear on the unit.

**`messages.log`** (`messages_path`): one line per HA message, `<uptime_s> <id> <text>`,
newest last, capped at `messages_keep` lines (atomic rewrite).

## SSH tunnel (protocol v1.1)

While HA's `switch.<car>_ssh_tunnel` is on, push responses carry `tunnel_open`. If the
ignition is not definitely off (on, or unknown while the stream delivered a line in the last
60 s), `enabled=1` and `tunnel_allowed=1`, hamib opens
`wss://<host>/api/ha_mmi/tunnel` (RFC 6455 over the same mbedTLS stack, `Authorization:
Bearer <car_token>`, `Sec-WebSocket-Accept` verified) and acks the command with `ok`, or with
`ok=false` and the reason. After a refusal or a failed open, further `tunnel_open` commands are
not acted on for 60 s (acked with the same reason on the next normal push); ignition on or a
`tunnel_close` clears that. Binary frames carry `op | channel(2, BE) | payload`:

| op | dir | hamib does |
|---|---|---|
| 0x01 OPEN | HA→car | connect to `127.0.0.1:tunnel_target_port` (sshd), reply OPEN_OK or OPEN_FAIL |
| 0x02 DATA | both | relay bytes |
| 0x03 CLOSE | both | close the channel |
| 0x04 OPEN_OK / 0x05 OPEN_FAIL | car→HA | |

Max 4 channels, at most 16384 data bytes per frame in both directions (a WebSocket message is
at most 3 + 16384 = 16387 bytes, and both sides send full-size frames; the wire contract is in
[docs/PROTOCOL.md](../docs/PROTOCOL.md#wire-contract-both-sides-must-agree)), client frames
masked, ping every 30 s (no frame from HA for 90 s = dead). Backpressure: local sockets are not
read while more than 64 KB are queued towards HA, and the WebSocket is not read while a channel
has more than 64 KB queued towards sshd. A channel that hangs up (POLLHUP/POLLERR) while the
queue towards HA is full is left out of `poll()` until the queue drains (no busy loop), then its
remaining data is sent and it is closed.

Teardown: ignition off, `tunnel_close`, WebSocket error/close, `tunnel_idle_s` (10 min)
without channel traffic, `enabled=0` or `tunnel_allowed=0`. hamib sends a close frame (status
1000) behind the data still queued and waits for HA's reply (together at most 1 s); its reason
tells Home Assistant whether to turn the tunnel switch off:

| reason | cause | HA switch |
|---|---|---|
| `idle` | `tunnel_idle_s` without channel traffic | off |
| `ignition_off` | definite ignition off (also when it aborts an open in progress) | off |
| `tunnel_close` | `tunnel_close` command | off |
| `disabled` | `enabled=0` or `tunnel_allowed=0` | off |
| `shutdown` | SIGTERM | stays on |
| `no_response` | nothing from HA for 90 s | stays on |
| `error` | WebSocket protocol or write error | stays on |

A close started by HA is answered without a reason. Never reopened while parked. The tunnel
shares the daemon's single thread: while a push is in flight (normally < 1 s) tunnel traffic
pauses.

## Control socket (protocol v1.2)

Without it, a command queued in HA waits for the next push: within ~2 s when car data changes,
else up to `heartbeat_s` (60 s). With it, HA asks for that push at once.

- **Open** (`wss://<host>/api/ha_mmi/control`, `Authorization: Bearer <car_token>`, the WebSocket
  client of the tunnel: same TLS checks, `Sec-WebSocket-Accept` verified, masked frames) when
  all of these hold: `control=1`, `enabled=1`, the ignition **definitely on** (never with it
  off or unknown), not parked and no final push running, the `startup` / `ignition_on` push
  went through, the status is `ok` (no attempts while pushes fail or during the 401 pause), no
  `reboot_mmi` waiting, and the retry time has come. The connect blocks the loop like a push
  (the DSI stream is still read), at most 10 s (`net_timeout_s` if lower), and an ignition off
  aborts it at once.
- **Close** (close frame 1000 + reason, then HA's reply, at most 1 s): `ignition_off` (definite
  ignition off, before the final push), `disabled` (`enabled=0`), `shutdown` (SIGTERM, and
  before a `reboot_mmi`, after which it stays closed), `no_response` and `error` (without
  waiting for a reply). Never open while parked.
- **Poke**: a text message `{"t":"poke"}` (any other JSON or type is ignored, messages over
  1024 bytes are a protocol error). It makes the next push due at once: at least 0.5 s after
  the previous push start (not `min_gap_ms`), after any backoff; every poke that arrives
  before that push starts is served by it (every response carries all pending commands). A
  poke push whose response has new commands schedules one more push for their acks/results
  (`coalesce_ms` later, `min_gap_ms` applies); that one does not do it again. Pokes are
  logged at INFO level.
- **Keep-alive**: a ping every `control_ping_s` (45 s: below nginx's 60 s default proxy read
  timeout, far below mobile NAT idle timeouts); HA answers with a pong. No frame from HA for
  2 × `control_ping_s` + 10 s (100 s) = dead: logged ("nothing from Home Assistant for N s (no
  pong): dead"), closed with `no_response`, `control=down`, reconnected with backoff.
- **The regular pushes do not change**: `interval_s` and `heartbeat_s` work exactly as without
  the control socket, so a socket that dies without closing (a black hole) costs at most the
  old wait until the dead-socket check reconnects it.
- **Reconnect**: after a failed open, or when the connection ends (HA closed it, no pong,
  error), the next attempt waits 2, 5, 15, 30, then 60 s, each + 0–25 % jitter (from the TLS
  DRBG). A connection that lasted at least 60 s restarts the sequence at 2 s, and so does
  ignition on. HTTP 404, 400 or 405 (HA without the control socket: ha_mmi before 0.2.3, or a
  proxy without WebSocket upgrades) and 401/403: next attempt after 10 minutes, logged once
  ("not offered by Home Assistant"); meanwhile everything works as without it.
- **Single thread**: the socket is one more entry in the daemon's `poll()`; buffers are fixed
  (about 2 KB in, 1 KB out); the WebSocket client code (`src/wsc.c`) is shared with the
  tunnel. While a push is in flight the socket is not read; a poke that arrives
  meanwhile gives one more push right after it.
- **Data**: one TLS handshake per drive and per reconnect (4–7 KB), then ~220 bytes per
  ping/pong on the wire (headers included): ~18 KB per hour of driving.

## Reboot MMI (`reboot_mmi`)

Home Assistant's "Reboot MMI" button sends `reboot_mmi` (TTL 60 s). hamib reboots the unit
with the method M.I.B. uses, `sync` then `on -f rcc /usr/apps/mib2_ioc_flash reboot`
(background and the commands that must never be used:
[docs/research/power.md](../docs/research/power.md#rebooting-the-head-unit)).

Guards, checked when the command arrives; a failing guard is the result (`ok=false`, pushed
promptly): a reboot already accepted; `age_s` missing or above 60 (`stale: ...`); ignition
definitely off, parked or final push running; a flash/backup marker (`flash.mib`,
`backup.mib`, `rccd.mib`, `svm.mib`, `vim.mib`, `ambient.mib` in `/net/rcc/dev/shmem`); `/bin/on`
or `/net/rcc/usr/apps/mib2_ioc_flash` missing; a reboot less than 10 minutes ago (`reboot.dat`,
see below). Messages and the full order: [docs/PROTOCOL.md](../docs/PROTOCOL.md#reboot_mmi).

Accepted (`ok`, `rebooting`):
1. the result is pushed at once and again every 3 s until Home Assistant has accepted it; no
   other push or `tunnel_open` meanwhile. Not delivered within 20 s, ignition off or a 401 →
   no reboot, the result becomes `cancelled: <why>`;
2. markers and tool checked again; `reboot.dat` written (boot counter, uptime, command id) and
   the reason logged;
3. tunnel closed with `shutdown` (HA keeps the switch on), control socket closed with
   `shutdown` (not reopened for 10 minutes), HTTPS connection closed, `state.dat` and the
   status file written;
4. `sync` ×3, then a double fork: the child calls `setsid` and forks again, the grandchild
   resets the signals, closes every inherited descriptor, puts stdio on `/dev/null` and
   `execv`s `/bin/on` with the constant argument list `{"on", "-f", "rcc",
   "/usr/apps/mib2_ioc_flash", "reboot"}`. No shell, nothing from the command in it; a
   close-on-exec pipe reports a failed exec to the daemon (logged).

The log (`/tmp`) is lost with the reboot; `reboot.dat` keeps the command id, and the next start
logs "the previous run ended with a reboot of the MMI for Home Assistant (reboot_mmi <id>)".

Rate limit: the unit's clock reads 1970, so `reboot.dat` stores the daemon boot counter and the
uptime. Same daemon run: the uptime difference must be 600 s. First run after the reboot (boot
counter + 1) or an unrelated counter: the elapsed time is taken as the current uptime if that is
below the stored one (the unit restarted), else as the difference. Two or more daemon starts
since: allowed.

Tests: the paths above are prefixed with `reboot_root()`, which is always `""` in the QNX build.
Host builds read the prefix from the environment variable `HAMIB_REBOOT_ROOT`, so the e2e test
fakes `/bin/on`, the tool and the markers in a temp directory; the argument list is the same.

## Recorder (`hamib record`)

For test drives without SSH: `hamib record [DIR]` (default `rec_dir`, the M.I.B. SD card
`/fs/sda0/hamib_rec`) connects to the stream (reconnect with backoff), and writes every line
prefixed with the uptime in ms to `DIR/T<bbbb><nnn>.TXT` (8.3 names for FAT32: `bbbb` =
recorder boot counter from `DIR/RECBOOT.TXT`, `nnn` = file number). Files rotate at
`rec_file_mb` (5 MB); recording stops at `rec_max_mb` (200 MB) or when the card has less than
`rec_min_free_mb` (50 MB) free. Data is written and `fsync`ed at least every 2 s; no renames
(FAT). Status in `DIR/RECSTAT.TXT` (state, file, bytes, lines, last_line_uptime_ms).
`hamib record --stop` stops it via `rec_pidfile` (`/tmp/hamib_rec.pid`). It can run alongside
the daemon (the appender accepts several clients) and makes no power requests either. The
captures contain the VIN in base64: handle the files accordingly.

## Security notes

- **Certificate chain**: verified against the built-in ISRG Root X1 (RSA), ISRG Root X2
  (ECDSA), and Let's Encrypt's 2025 Gen-Y roots Root YE / Root YR (so chains via YE1-3/YR1-3
  verify even without the cross-signs). `ca_file` replaces the bundle. Hostname is checked
  (SAN/CN) against the `push_url` host. TLS 1.2 (ECDHE with AES-GCM / ChaCha20-Poly1305) and
  TLS 1.3; no RSA key exchange, no CBC, no SHA-1 signatures.
- **No date checks (trade-off)**: the unit's clock is unset (1970), so mbedTLS is built without
  `MBEDTLS_HAVE_TIME_DATE` and ignores `notBefore`/`notAfter` (tests prove an expired and a
  not-yet-valid certificate are accepted). Consequence: a certificate for this host that
  expired, or was revoked (there is no OCSP/CRL anyway), would still be accepted if an attacker
  holds its private key and can intercept the car's traffic. Mitigations: the chain must still
  lead to an ISRG root and match the hostname; Let's Encrypt certificates are short-lived, so an
  old key is only useful together with network interception; the optional SPKI pin narrows the
  accepted keys further.
- **SPKI pinning** (`pin_sha256`, off by default): when set, at least one certificate of the
  verified chain must have a matching SubjectPublicKeyInfo SHA-256. Pin the **intermediate**
  (stable across renewals) rather than the leaf (SWAG/certbot may rotate the key at every
  renewal). Let's Encrypt rotates intermediates (E5-E9, R10-R14, YE1-3, YR1-3), so pin several
  or leave it off. Compute a pin from the PC:
  `openssl s_client -connect ha.example.com:443 -servername ha.example.com -showcerts </dev/null`
  then, for the chosen certificate in PEM:
  `openssl x509 -pubkey -noout -in cert.pem | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | openssl base64`.
- **Token**: `car_token` lives only in `hamib.conf` (git-ignored), is sent only in the
  `Authorization` header over verified TLS and never logged (checked by the e2e test).
- **VIN**: never mapped, never sent; test fixtures are masked (`scripts/mask_capture.sh`, checked
  by the e2e test).
- **Tunnel**: only reachable through HA with the car token; it only forwards to the local sshd
  (`tunnel_target_port`), which is key-only.
- **Entropy**: mbedTLS reads `/dev/urandom` (the unit's own firmware uses it). If it is missing,
  the daemon exits at start with "check /dev/urandom".

## Tests

`make test` (or `sh scripts/docker_test.sh`) is the full gate; `make test-quick` (or
`sh scripts/docker_test.sh test-quick`) runs the unit tests and a smoke subset of the e2e
scenarios (`fixtures,tls,events,flap`) with the ms timers scaled by 0.25, for iteration.

The e2e scenarios run in parallel, one Python process each (own temp dir, ephemeral ports).
Options: `tests/e2e.py --only daemon,flap build/host/hamib`, `--one NAME` (in-process, for
debugging), `HAMIB_E2E_SERIAL=1` (one at a time), `HAMIB_E2E_TIME_SCALE=0.25` (scales the daemon
timers that the config exposes in milliseconds, `coalesce_ms`, `min_gap_ms`,
`ignition_grace_ms`, and the test waits tied to them). Timers fixed in the daemon or configured
in whole seconds (DNS 2 s per try, final-push retry 5 s, settings poll 1 s, status write 2 s,
`first_push_delay_s`, `keepalive_idle_s`) are not scaled: the daemon has no test-only code,
except the `HAMIB_REBOOT_ROOT` path prefix for `reboot_mmi`, which exists in host builds only.

- `tests/unit_tests.c` (832 checks): DSI parser, field paths, map grammar and every transform
  (incl. `na_le`, `@slow`, `@diag`, `hold`, `round` without libm), the nine masked captures through `conf/ha_sensors.map`
  (odometer 170295, gearbox -58 → null in `capture3_lights`, lights/selector/brake in
  `capture5_lights`, ClampSignal ignition off → on in `capture6_lightswitch`, blinker as one
  "right" period, gears and speed threshold in `drive1`, tyres in `drive3_15min`),
  exact push bodies, `ignition` null/assumed, command handling and dedup, persistence, messages
  cap, long messages (300 accented characters, 500 four-byte emoji, exactly 2000 bytes, one
  character over, a cut inside a sequence, a 108 KB response with 20 messages, a messages.log of
  full-size lines and one larger than the read cap), UTF-8-safe truncation (`utf8_cut`, `scopy`,
  `jr_str`), JSON reader/writer, HTTP parser (chunked, keep-alive/close), settings, WebSocket
  framing (RFC 6455 accept example, the 16387-byte tunnel message limit), DNS query/answer
  (CNAME, compression, NXDOMAIN, wrong id, truncation), nameserver parsing (QNX confstr format,
  resolv.conf, overrides), hosts file. `reboot_mmi`: the constant argument list, `age_s`/`ttl_s`
  passed to the command hook, the stale rule, each marker and missing tool under a fake root,
  the exec of a fake `on` (exact arguments; a failed exec reported), the `reboot.dat` round trip
  and every rate-limit case (same run, first run after, daemon restart, two starts, unrelated
  counter). Location file: a valid line with every field, CRLF and unknown keys, heading
  65535, implausible speed/heading left out, empty and truncated lines, no fix, out of range
  (also `inf`), 0/0, missing or malformed `lat`/`lon`/`ts`, two lines, NUL, the 512-byte
  limit; the JSON number format; the version counter (same `ts` is not new), the exact push
  body, `send_location=0` (no change, nothing in the body, not marked sent), a fix arriving
  during a push stays pending, full pushes repeat it, stale ones do not (unless pending), the
  map's `_gps_*` ids win; `stat` change detection, a truncated read read again, the periodic
  re-read of a same-size in-place rewrite. Extra file: the car's file (every key the module
  wrote), `paused`, CRLF, unknown keys and lines without `=`, `nan` and text values, empty,
  truncated, NUL, the 4096-byte limit (a read cut at the limit is too large, not truncated),
  `extra_state` missing or unknown; the publish rules (the car's values, the module's offline
  example with min ≠ max, paused, `scr_valid` 0/2/missing, `vinfo_valid=2`, `scr_view` 1/-1/0,
  no data yet, each value `nan` / out of range / other unit / missing); the sensors in the map
  (exact schema entries, `@slow`, only the tank `@diag`, enum options), values pending without
  a fast push, sent once, unchanged re-read no change, `state.dat` round trip, an id the map
  defines is skipped; `@diag` with `@slow` in either order; `stat` change detection as above.
  `engine_running`: 1 / 0 / -1 / junk / missing, `view_engine_speed=0`, paused, not gated by the
  AdBlue group; the schema entry (`binary_sensor`, `running`, not `@slow`); a change is a fast
  change and goes out as `true` / `false` / `null`; kept in `state.dat`.
  Control socket: the config keys (`control`, `control_path` derived from the push path or
  kept, `control_ping_s` limits), the poke parser (spacing and extra keys accepted; other
  types, other keys, non-objects, trailing bytes, truncated JSON rejected), the backoff steps
  and their 0–25 % jitter bounds. Awake reporting: the `awake_*` keys and their limits,
  `awake_reporting` in settings.conf (default 1, parse, `settings_write_key`, defaults when the
  file vanishes), the exact bodies with `"awake": true` / `false` and without the key (the
  0.3.8 `ignition_off` body), the power states that stop it (and those that do not), the
  per-sensor `seen` counter (bumps on an unchanged value, `ver` does not).
- `tests/e2e.py` (435 checks): a fake `ha_mmi` server (HTTPS keep-alive + WebSocket; like the
  real integration it keeps reading while it sends), a fake DNS
  server, a fake DSITracer and an echo "sshd". TLS: expired and not-yet-valid certificates
  accepted, ECDSA and RSA, TLS 1.2 and 1.3, wrong hostname / unknown CA / built-in bundle vs
  test CA rejected, SPKI pins. DNS: answer, lost first query retried, NXDOMAIN, silent server
  bounded. Daemon: startup schema, changes only, commands + acks, messages.log, tunnel
  (OPEN/DATA/CLOSE, 200 KB round trip, 4-channel limit, ping/pong), all pushes of a drive on one
  kept-alive connection, ignition-off push within the window with `Connection: close` and tunnel
  teardown, silence while parked, ignition-on push, settings enable/disable, `hamib
  enable/status`, 401 pause, SIGTERM, state restore and boot counter. Events: `ignition` null
  before the sensor is seen, 50-change burst → 1 push ~1.5 s later, `@slow` change waits and then
  rides along, idle close after `keepalive_idle_s`, server-side close detected without losing a
  push. Ignition cases seen on the car: off→on flap at startup ignored by the grace, a
  persistent first off counts after 3 s, ignition back on while the final push is in flight →
  `ignition_on` push and no parking, tunnel with the ignition unknown, no push loop when HA keeps
  re-issuing a refused `tunnel_open`, final push retried until the network comes up, no final
  push when the ignition was never on and nothing was pushed. Tunnel bulk and close: 1.25 MB sent by HA
  in full 16387-byte frames at once and echoed back, 1.5 MB from the target at once, a target
  that resets its connection while HA does not read (no busy loop: CPU ticks measured, the
  channel is closed once HA reads again), close reasons `ignition_off`, `tunnel_close`,
  `disabled`, `idle` (after `tunnel_idle_s`) and `shutdown`; 20 long UTF-8 messages in one
  ~108 KB response written whole. Recorder: files, prefixes, status, `--stop`. Reboot (fake
  `/bin/on`, tool and markers via `HAMIB_REBOOT_ROOT`): refusals for no `age_s`, 61 s old,
  `backup.mib`, missing tool; a result Home Assistant does not get (HTTP 500 for 20 s) →
  retried, then `cancelled`, no reboot; accepted with the tunnel up and flash words in extra
  fields → `rebooting` pushed before the fake `on` runs, exact arguments, detached (other
  parent and session, stdin `/dev/null`), tunnel closed with `shutdown`, `reboot.dat` written;
  second press rate limited, still rate limited after a daemon restart; refused with the
  ignition off. Location (`location`): no `location` before the file exists, the file appears →
  pushed (`lat`, `lon`, `speed_kmh`, `heading`, no `acc_m`) in a location-only update, a change
  pushed once and at least `min_gap_ms` after the previous push, heading 65535 left out, a burst
  of 5 changes in 2.5 s → at most one location push per interval with the newest position, a
  truncated in-place write ignored until its newline arrives, the `ignition_off` push carries
  the position, `send_location=0` → no location in any push (also the full `ignition_off`), a
  file present at start → in the `startup` push, `location_stale_s` → `location=stale` and no
  location in the `ignition_off` push, no coordinates in the log. Extra (`extra`): the startup
  schema declares the six `adblue_*` sensors with units, classes, the one diagnostic entity and
  the enum options, and nothing from the invalid or not-existing groups; the car's file appears →
  its values in one update push, `extra=ok`; with a 30 s interval a change makes no push of its
  own and rides along with the next fuel push (only the changed values); 5 rewrites in 3 s → at
  most one push per interval; `scr_valid=2`, `scr_view=1`, `vinfo_valid=2` → nothing pushed; a
  truncated in-place write ignored until complete; `paused` → `extra=paused`, its values never
  published, the full `ignition_off` push keeps the last ones; file removed → `extra=none`, no
  `null`; `scr_view=0` → every sensor `null`, values back after `scr_view=2`; no values in the
  log; a restart without the file sends the last values from `state.dat`; `extra_path=` → no
  `adblue_*` or `engine_running` in the schema, `extra=off`. Engine (`engine`): the schema
  entry, no key → nothing, a start pushed as `true` within a file check and the coalescing
  window (30 s interval), a stop with the ignition on → `false`, `-1` → `null`, `false` in the
  `ignition_off` push, a stale "running" file written while the ignition is off never applied,
  the first window after ignition on pushed, `view_engine_speed=0` → `null`, the states logged.
  The fake server accepts the control socket by default,
  so every scenario runs with it up (the `daemon` scenario checks it beside the tunnel).
  Control (`control`, with `control_ping_s=2`): no socket while the ignition is unknown
  (`control=off`), opened after the `ignition_on` push with the car token, `control=up`; pings
  answered on one connection; a command + poke delivered in well under 1 s (measured ~0.06 s)
  and its ack ~2 s later, nothing more; a poke right after a push → the next push 0.5 s after
  it; 8 pokes within 0.3 s → 1 push; `tunnel_open` + poke → tunnel up in ~0.2 s, tunnel data
  with both sockets up, `tunnel_close` + poke; HA closes the socket → reconnect after 2 s, again
  within a minute → after 5 s (+ jitter); ignition off → closed with `ignition_off` before the
  final push, `control=off`, nothing while parked, reopened at ignition on; `enabled=0` →
  closed with `disabled`, not reopened, reopened at `enabled=1`; SIGTERM → `shutdown`.
  Dead socket and fallbacks (`control_dead`, heartbeat and interval 4 s): HA black-holes the
  socket (keeps it open, answers nothing) → a queued command still arrives with the next
  regular push while `control=up`, the regular pushes go on, the dead socket is detected
  ~14 s later (2 pings + 10 s), logged, `control=down`, reconnected, pokes work again; HA
  answers 404 → one attempt, `control=down`, logged once, commands by the regular push, no
  retry, state `ok`; `control=0` → never opened.
  Every scenario above runs with `awake_reporting=0` in settings.conf, so the whole suite also
  checks that this setting is the behaviour of 0.3.8 (silence while parked, the old bodies).
  Awake reporting (`awake`, gap 2 s, heartbeat 4 s): a boot with the ignition off → no
  `ignition_off` push, a `startup` push with `"ignition": false`, `"awake": true`, the schema
  and the full set, `Connection: close`, `awake=on`, `parked=1`, `control=off`, no control
  socket attempt; a change pushed as `update` with `"awake": true`; 3 changes within the gap →
  1 push, every gap ≥ 2 s; a heartbeat 4 s after the last push; `tunnel_open` refused with
  `ignition off`, no WebSocket; power state `off` → one `"awake": false` push at once,
  `awake=stopped`, silence (also for a change); power state `standby` → reports again with the
  change made meanwhile; the HMI gone (stream closed, port closed) → `awake=stopped`, silence,
  no `"awake": false` push; transitions logged. A drive: `startup` without the key, control up,
  ignition off → control closed with `ignition_off`, `ignition_off` push with `"awake": true`
  and the full set, a change pushed with `"awake": true` and `Connection: close`, `awake=on`,
  `control=off`, the control socket not reopened; ignition on → `ignition_on` without the key,
  control reopened, `awake=off`, `parked=0`. The same drive with `awake_reporting=0`: no
  `awake` key in the `ignition_off` push, silence while parked (beyond two heartbeats),
  `awake=off`, the change delivered at ignition on. `awake_stop`: an awake push in flight (HA
  answers after 8 s) when the power state says `off` → aborted within 2 s, `awake=stopped`,
  nothing after it (no `"awake": false` push); `awake_max_s=10` → one `"awake": false` push
  after about 10 s of awake reporting, silence, pushes again at ignition on, and the next
  ignition off reports again (its own `awake_max_s`).
- Not covered on the host: the `/dev/shmem` rename fallback (Linux `/tmp` supports rename),
  whether `/dev/shmem` updates the mtime of the location file on an in-place rewrite (the
  20 s re-read covers it if not), and `confstr(_CS_RESOLVE)` (QNX only; the parser is
  unit-tested with the unit's string).

## Resource use

- Binary (QNX armv7, stripped): ~290 KB dynamic (`hamib-dyn`, the release binary), ~515 KB
  static (`hamib`).
- Memory: fixed tables (~0.5 MB, incl. the 128 KB response buffer) + mbedTLS during a handshake + 0.4 MB of tunnel buffers when
  the tunnel is up + one more TLS connection for the control socket (mbedTLS record buffers
  16 KB in + 4 KB out, plus ~3 KB of WebSocket buffers).
  ~3.6 MB RSS measured on the host (glibc), tunnel up.
- Data: one TLS handshake (~4-7 KB depending on ECDSA/RSA chain) per drive and after each idle
  minute, then per push the HTTP headers (~250 bytes) + JSON (~6.5 KB for `startup` with schema,
  ~150-300 bytes for updates). Control socket: one more handshake per drive, then ~18 KB per
  hour of driving (a ping and pong every 45 s).

## Known limits / open items

- No TLS session resumption: a new connection (after 60 s idle, or a server-side close) pays a
  full handshake.
- GPS only with the HMI module installed (its location file; firmware K3346 only); the default
  map has no GPS source. No `acc_m`: the file has no accuracy in metres.
- AdBlue only with the HMI module 0.8 or later installed (its extra file). `adblue_level` as a percent is
  inferred (consistent with the 12 l tank and the 6 l refill, and with the stock HMI's segment
  thresholds), not compared with a stock display; ranges in miles and volumes in gallons are
  not converted (unavailable).
- `engine_running` only with the HMI module 0.9 or later installed. It is a sample, not a
  stream: a start or a stop is seen at the next window (every `engine_period` s, 4 by default),
  so it reaches Home Assistant about 1 to 8 s after it happens; a stop and a restart within one
  period (an automatic engine stop at a traffic light, if the car has one) can go unseen. The
  400 / 100 rpm thresholds and the update rate of the engine speed are still to be checked in
  the car.
- While a push is in flight the tunnel pauses (single thread), and so does a control socket
  connect: a push due meanwhile waits for it (at most 10 s).
- A poke push after more than `keepalive_idle_s` (60 s) without pushes pays a new TLS
  handshake (no session resumption), about 0.5–1 s on LTE.
- DNS: IPv4 (A records) only, no TCP fallback for truncated answers.
- Awake reporting: which power states the HMI receives before the unit powers down, and how
  early, is not known yet (to be read from the log in the car test); without one, the stream
  closing is the stop signal, and if the unit powers down before even that, the push in flight
  is simply lost (re-sent after the next start). Home Assistant notices the silence after its
  3-minute window. That network traffic does not delay the shutdown is a design property that
  only the car test can prove (procedure in [docs/HOW_IT_WORKS.md](../docs/HOW_IT_WORKS.md#power-rules)).
- Lights are only the night-design approximation; ACC has no verified source (see Sensor map).
- Messages from Home Assistant are stored and logged, not shown on the MMI screen.
