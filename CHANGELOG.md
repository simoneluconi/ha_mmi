# Changelog

All notable changes to this repository. Versions: the repository/release version, plus the
versions of its three parts: the daemon `hamib`, the Home Assistant integration `ha_mmi`
(`manifest.json`) and the SD installer.

## Unreleased

- **Awake reporting** (hamib 0.3.9, ha_mmi 0.2.5; HMI module unchanged): the MMI also runs with
  the ignition off (1–3 minutes after a drive, after an unlock or a door opening, when switched
  on with its power button), and hamib now keeps reporting then instead of staying silent after
  the `ignition_off` push. New setting `awake_reporting` in settings.conf (default 1; the key
  only, no checkbox on the HMI page yet). While the MMI runs parked: pushes on change,
  coalesced, at least `awake_min_gap_s` (10 s) apart, a heartbeat every `awake_heartbeat_s`
  (120 s), at most `awake_max_s` (30 min) per ignition-off period; each push on its own
  connection (`Connection: close`, 10 s deadline); `"ignition": false` and the new optional
  key `"awake": true`. Never with the ignition off: the control socket, the tunnel, a reboot.
  An MMI that boots with the ignition off (after an unlock) now sends its `startup` push.
  Stop signals: the DSI stream closes (the HMI is gone; an awake push in flight is aborted,
  nothing more is sent), the map's `mmi_power_state` becomes `off`, `critical_temperature` or
  `standby_power_save` (a push in flight is aborted; else one `"awake": false` push, one
  attempt, 3 s), `awake_max_s` and `awake_reporting=0` (one `"awake": false` push), `enabled=0`.
  hamib still makes no power request, reads nothing under `/dev/ooc` and runs no `sloginfo`.
  Every power state change is logged. `awake_reporting=0` is the behaviour of 0.3.8 (no
  `awake` key, silence while parked). Status file: `awake_reporting=0|1`,
  `awake=off|on|stopped`. The `ignition_off` push carries `"awake": true` when reports follow.
  See [daemon/README.md](daemon/README.md#awake-reporting) and the car test that has to show
  that the shutdown is not delayed:
  [HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md#car-test-awake-reporting-must-not-delay-the-shutdown).
  - ha_mmi: `binary_sensor.<car>_mmi_awake` ("MMI awake", it: "MMI sveglia", diagnostic,
    "Awake" / "Asleep"): on while the last push says more reports follow (the `awake` key, or
    any event but `ignition_off` without it) and is at most 3 minutes old; attributes
    `ignition_off_reports` and `until`; stored across restarts. A non-boolean `awake` is
    ignored with a warning.
  - HMI module: unchanged (0.9). Its GPS, extra and engine subscriptions stay paused with the
    ignition off: with the car standing still the position and the AdBlue values do not
    change (the daemon keeps the last ones), the engine is off, and a new DSI subscription
    with the ignition off could make the HMI's services ask the car for data. The page still
    shows "parked" while the daemon reports with the ignition off.
  - hamib tests: unit tests of the new keys, the bodies with and without `awake`, the power
    states that stop it, the per-sensor `seen` counter (832 checks); e2e scenarios `awake`
    (boot with the ignition off, a drive, the same drive with `awake_reporting=0`) and
    `awake_stop` (a push in flight aborted by the power state, `awake_max_s`); every older
    scenario runs with `awake_reporting=0`, so the suite also checks the 0.3.8 behaviour
    (435 checks).
  - ha_mmi tests: `tests/test_awake.py` and the `awake` parse rules in
    `tests_standalone/test_protocol.py`.
- **Notify entity** (ha_mmi 0.2.4): one `notify` entity per car, "Message" (it: "Messaggio"),
  e.g. `notify.audi_a4_message`, so the car is a target of Home Assistant's
  `notify.send_message` action and of the UI's notify actions. It queues the same `message`
  command as `ha_mmi.send_message` (TTL 600 s, at most 500 characters, poke over the control
  socket); a title makes the text `<title>: <message>`; an empty message is refused. Unlike the
  Reboot MMI button it also works with the car off: the message waits for the TTL. See
  [HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md#notify-entity).
- **Engine running** (hamib 0.3.8, HMI module 0.9): a `binary_sensor` `engine_running`
  (device class `running`, "Engine running"), e.g. `binary_sensor.audi_a4_engine_running`; no
  engine speed entity. The car gives the MMI no low-rate engine signal (start/stop state and
  BCmE invalid on the test car, `ClampSignal` only ignition and starter, the oil level warning
  unchanged with the engine running, nothing in the MidFrequent data or the saved captures), so
  the HMI module samples `DynamicVehicleInfoHighFrequent.engineSpeed` (`DSICarVehicleStates`
  attribute 14) in short windows: 0.6 s (at most 1.5 s) every `engine_period` seconds
  (`hmi.conf`, 2 to 60, default 4), only with the ignition on and the engine speed view option
  at 2. Running at >= 400 rpm, stopped at <= 100 rpm, the previous state in between; unknown
  after 3 windows without a valid value. The module writes `engine_running=0|1|-1` to
  `/tmp/hamib_extra` as soon as it changes; hamib applies it only with the ignition on, pushes a
  change at once (not `@slow`) and sets it off at ignition off. `engine=off` in `hmi.conf`
  turns the sampling off. With the engine sampler on, the module re-reads the daemon's status
  every 4 s (instead of 10 s) while the ignition is off, so that the first window follows the
  ignition promptly. See [daemon/README.md](daemon/README.md#engine-running) and
  [hmi_module/README.md](hmi_module/README.md#engine-sampler). To be checked in the car: the
  thresholds and the update rate of the engine speed (logged by the module).
  - `hmi_module/check.sh`: the engine sampler test (`HaEngineUi`, 48 checks), the switch
    scenarios `engine=off` and `engine_period`; the listener `HaVsListener` regenerated
    (`updateDynamicVehicleInfoHighFrequent` → `HaExtra.onHigh`, copy only).
  - hamib: unit tests of the publish rules and the schema entry; e2e scenario `engine`.
  - ha_mmi: a test that hamib's schema entry gives a `binary_sensor` with device class `running`
    (no code change).

## v0.4.0 (2026-12-22)

Release assets: `hamib` (0.3.7, dynamic), `HamibMenu.jar` (0.8) and `sd_installer.zip` (0.2.0).

"Reboot MMI" button (hamib 0.3.4, ha_mmi 0.2.2), GPS position from the HMI module (hamib
0.3.5), AdBlue sensors from the HMI module (hamib 0.3.6), near-instant command delivery over a
control socket (hamib 0.3.7, ha_mmi 0.2.3), the **HMI module 0.8** in this repository and in
the SD installer (installer 0.2.0), plus sensor map and documentation changes from an
offline study of the K3346 HMI image and the saved captures; the new map reaches the car with
the next SD installer run.

- **HMI module 0.8** (`hmi_module/`, new in the repository; `HamibMenu.jar`, firmware K3346
  only): a "Home Assistant" sub-menu at the end of *Car → Servicing & checks* (status, *Active*
  and option checkboxes, newest messages, position row, focus cursor), stock pop-ups
  `HA: <text>` for new messages, the `DSINavigation` position for `/tmp/hamib_location` and
  extra DSI subscriptions for `/tmp/hamib_extra`. It replaces the stock Car Activator with an
  identical one; firmware guard (`/ifs/lsd.jxe` of 58131096 bytes), off switches (`hmi_off`,
  `hamib_hmi_off` on SD/USB, `hmi.conf`). The public sources build the same bytes as the jar
  tested in the car (`cksum` `2300984580 145028`).
  - `check.sh` runs on the public `eclipse-temurin:21-jdk` image (`JDK_IMAGE` overrides it)
    against interoperability stubs; `build.sh` builds against the user's own jxe2jar
    conversion of `lsd.jxe`, which is never in the repository; linkage audit and its
    self-test in `tools/`. SPDX GPL-3.0-or-later headers.
  - English documentation: `hmi_module/README.md`, `docs/HMI_MODULE.md`.
- **SD installer 0.2.0**:
  - `install` has a step 5/5: on K3346 it copies `hamib/HamibMenu.jar` to
    `/mnt/app/eso/hmi/lsd/jars/` (remount read-write, verified copy, read-only again), keeps a
    replaced jar as `jars_off/HamibMenu.jar.prev` and on the card, and writes `hmi.conf`
    (`mode=on`, `row_style=submenu`) only if there is none. Another firmware, no jar on the
    card, or the new `action.txt` option `hmi_module=no`: the step is skipped with a message,
    the bridge installs as before.
  - `action.txt` takes options as `key=value` lines; the action is the first word of the first
    other line.
  - `uninstall` moves the jar to `jars_off/` (stock Car menu after the restart); `hmi.conf`
    goes with `/mnt/ota/app/hamib`.
  - New actions `hmi_off` / `hmi_on` (the module's off file, the jar stays).
  - `status` reports the module (installed, `cksum`, firmware match, `hmi.conf`, the first
    line and the last 40 lines of `/tmp/hamib_hmi.log` with positions hidden).
  - `make_sd.sh` / `make_sd.ps1` put the jar on the card and in `dist/` (from
    `hmi_module/build/`, `--hmi-jar` / `-HmiJar`, or `--no-hmi` / `-NoHmi`) and check its
    content.
  - Sandbox tests for all of it, with mksh and with dash + busybox.
  - No awk call on a missing file: the unit's awk dumps core ("Malloc Check Failed") when an
    input file does not exist (found on a real K3346 unit). The sandbox's awk shim fails the
    run on such a call.
  - `install` starts hamib again when it stopped a running one, so the bridge keeps working
    until the MMI restarts.
  - Tested on a K3346 unit from a shell (`status`, `install` over an existing installation);
    the run from the green menu with an SD card is not tested on a unit yet.
- **CI**: new job running `hmi_module/check.sh`.
- **Docs**: HMI_MODULE.md (new); INSTALL.md, HOW_IT_WORKS.md, SECURITY.md (what the module can
  and cannot do), TROUBLESHOOTING.md, README.md, THIRD_PARTY.md, DEVELOPMENT.md; SENSORS.md
  regenerated.

- **hamib 0.3.7** (daemon): control socket (protocol v1.2), so a command queued in Home
  Assistant reaches the car in about 1–2 s while the ignition is on (before: with the next
  push, up to the 60 s heartbeat).
  - While the ignition is definitely on and `enabled=1`, after the `startup` / `ignition_on`
    push went through, the daemon keeps a WebSocket to `/api/ha_mmi/control` open (Bearer
    car token, the same TLS checks). Closed with `ignition_off` before the final push, with
    `disabled`, with `shutdown` (SIGTERM, `reboot_mmi`); never open while parked or with the
    ignition off or unknown.
  - A poke `{"t":"poke"}` from Home Assistant makes the next push due at once: at least
    0.5 s after the previous push start (not `min_gap_ms`), after any backoff; pokes before it
    starts are one push. Commands, acks and results stay on the push and its response; a
    poke push that brings new commands is followed by one push with their results (~2 s).
  - Ping every 45 s (`control_ping_s`, 2..55; below nginx's 60 s proxy read timeout); no frame
    from Home Assistant for 2 pings + 10 s: dead (logged, `no_response`), reconnected.
    Reconnect backoff 2, 5, 15, 30, 60 s + 0–25 % jitter; 404/400/405 (older integration,
    proxy without upgrades) and 401/403: next try after 10 minutes, logged once.
  - The regular pushes (`interval_s`, `heartbeat_s`) are unchanged with the socket up, so a
    silently dead socket costs at most the old wait.
  - New config keys `control` (default 1), `control_path`, `control_ping_s` (default 45); new
    status file key `control=off|down|up`.
  - The WebSocket client (upgrade, masking, send queue, close handshake) moved from the
    tunnel into `src/wsc.c`, shared by the tunnel and the control socket.
  - Data: one more TLS handshake per drive (4–7 KB) and about 18 KB per hour of driving.
  - Tests: unit tests (config keys, the poke parser, the backoff and its jitter) and the e2e
    scenarios `control` (ignition rules, poke delivery, gap, coalescing, keep-alive,
    reconnect backoff, tunnel alongside, close reasons) and `control_dead` (a black-holed
    socket: the command still arrives with the regular push, the dead socket is detected and
    reconnected; 404 fallback; `control=0`); every other scenario runs with the socket up.
- **ha_mmi 0.2.3** (integration):
  - New WebSocket view `/api/ha_mmi/control` (same token check as the push; one connection per
    car, a new one replaces the old with `replaced`; no server pings, the car's pings are
    answered; nothing from the car for 120 s closes it with `timeout`).
  - Every queued command (`send_message`, `send_command`, the Reboot MMI button,
    `tunnel_close`) and turning the tunnel switch on send one poke; commands queued together
    give one poke. Without a connection nothing changes.
  - Closed with `unload` on entry unload and with `stop` when Home Assistant stops.
  - New diagnostic `binary_sensor.<car>_control_link` (connectivity; attributes
    `connected_since`, `pokes_sent`) and a `control` block in the diagnostics.
  - Tests: `tests/test_control.py` (auth, pokes from every source, coalescing, no socket,
    replace, timeout, unload, stop, diagnostics).
- **Docs**: the control socket in PROTOCOL.md (v1.2), HOW_IT_WORKS.md, HOME_ASSISTANT.md,
  SECURITY.md (authentication, what a poke can and cannot do) and daemon/README.md.

- **hamib 0.3.6** (daemon):
  - New AdBlue sensors from `/tmp/hamib_extra`, written by the HMI module (jar 0.8), which
    subscribes `DynamicVehicleInfoSCR` itself (the stock HMI on the test car does not): new
    config key `extra_path` (empty = not read, no sensors). `adblue_range` (km),
    `adblue_level` (%, inferred: consistent with the 12 l tank and the 6 l refill, not
    compared with a stock display), `adblue_refill` / `adblue_refill_max` (L,
    `volume_storage`), `adblue_tank_volume` (L, diagnostic), `adblue_status` (enum, the
    `SCRSTATE_*` names). Declared as built-in map lines, all `@slow`; an id the map defines
    itself is not set from the file.
  - Published only with `vinfo_valid=1`, `scr_view=2` and `scr_valid=1`; `scr_view=0` makes
    them `null`; `extra_state=paused`, a missing file, invalid or not accessible data keep the
    last values (also stored in `state.dat`). Per value: `nan`, out of range or another unit
    → `null`, a missing key → kept.
  - Same file handling as the location file (`stat` every 2 s, a read only on change and at
    least every 20 s, once more before the `ignition_off` push); ignored: empty, no final
    newline, larger than 4096 bytes, NUL bytes, no `extra_state`. No staleness timer.
  - Status file: new key `extra` (`off`, `none`, `ok`, `paused`). Values are never logged.
  - Map grammar: new trailing token `@diag` (schema `entity_category: diagnostic`), also in
    the reference decoder; the decoder's `parse_lines()` parses map lines from any source.
  - Map: `battery_voltage` moves to "not available" (view option NOT_EXISTING through the HMI
    module's subscription); the AdBlue candidate line points to the extra file.
  - `docs/research/dsi_fields.md`: battery voltage, the outside/oil/coolant temperature view
    options NOT_EXISTING also with an active subscription; start/stop and BCmE invalid;
    engine and vehicle speed view options exist (state 2), their data is not subscribed.
  - Tests: unit tests (parser, publish rules, `nan`, missing keys, truncated file, schema,
    `state.dat`, `@diag`) and an e2e scenario `extra`.
- **ha_mmi** (integration): no change for the AdBlue sensors; a test covers hamib's
  `adblue_*` schema (classes, units, the diagnostic tank volume, the enum, `null`).
- **hamib 0.3.5** (daemon):
  - Sends the GPS position as `location` {`lat`, `lon`, `speed_kmh`, `heading`} (no `acc_m`;
    `heading` only when valid, 65535 = invalid). Source: `/tmp/hamib_location`, written by the
    HMI module (a separate project, jar 0.6) from `DSINavigation`; new config key
    `location_path`. A map that defines `_gps_*` ids stays the source instead.
  - The file is checked with a `stat` every 2 s and read only when its mtime, size or inode
    changed (and at least every 20 s). Ignored: empty or truncated lines, more than one line,
    missing `lat`/`lon`/`ts`, `fix` other than 1, out-of-range values, 0/0. A new position is
    a new `ts`; it is pushed once like a `@slow` value (rides along, or at `interval_s`; the
    coalescing window and `min_gap_ms` are unchanged) and repeated in `startup` and
    `ignition_off`; the file is checked once more right before the `ignition_off` push.
  - `send_location=0`: the file is not read and the stored position is dropped.
  - Stale: no new `ts` for `location_stale_s` (new key, default 600 s) of ignition-on time →
    logged once, no longer repeated in full pushes until it changes.
  - Status file: new key `location` (`off`, `map`, `none`, `ok`, `stale`).
  - Coordinates are never logged.
  - Tests: unit tests for the parser, the push body, the version counter, `send_location=0`,
    stale and the `stat` change detection; an e2e scenario `location`.
- **ha_mmi** (integration): no change; a test covers a `location` without `acc_m` and
  without `heading` (GPS accuracy 0, the attribute absent).
- **hamib 0.3.4** (daemon):
  - New command `reboot_mmi`: reboots the head unit with the method M.I.B. uses (`sync`, then
    `on -f rcc /usr/apps/mib2_ioc_flash reboot`; verified by hand on the car, back in about
    1 to 1.5 minutes). The argument list is a constant in the binary and is started with
    `execv` from a detached grandchild (own session, no shell); nothing from the command
    reaches it.
  - Guards, each one the command's result (`ok=false`, pushed promptly): a reboot already in
    progress; stale (`age_s` missing or above 60 s); ignition off; a flash/backup marker
    (`flash.mib`, `backup.mib`, `rccd.mib`, `svm.mib`, `vim.mib`, `ambient.mib` in
    `/net/rcc/dev/shmem`); `/bin/on` or `mib2_ioc_flash` missing; more than one reboot per
    10 minutes (new `reboot.dat`, config key `reboot_path`; boot counter + uptime, as the
    unit's clock reads 1970).
  - An accepted reboot (`ok`, `rebooting`) happens only after Home Assistant has the result
    (pushed at once, retried every 3 s for up to 20 s; otherwise `cancelled: <why>` and no
    reboot). Before it the tunnel is closed with `shutdown` (the HA switch stays on) and the
    state is saved; the reason is logged and the next start logs the previous reboot.
  - The command hook gets the command's `age_s` and `ttl_s`.
  - Tests: unit tests for the argument list, guards, rate-limit cases and the exec; an e2e
    scenario `reboot` with a fake `/bin/on`, tool and markers (host builds only read the path
    prefix `HAMIB_REBOOT_ROOT`; the QNX build always uses the real paths).
- **ha_mmi 0.2.2** (integration):
  - New `button.<car>_reboot_mmi` "Reboot MMI" / "Riavvia MMI" (device class `restart`,
    configuration category). A press queues `reboot_mmi` with a TTL of 60 s; it raises an
    error instead when the car is not online (ignition off, or no push in the last 3
    minutes) or an earlier press is still waiting. The button's attributes `command_id`,
    `pressed`, `result` (`pending`, `ok`, `failed`, `expired`) and `message` show the car's
    answer; `ha_mmi_command_result` fires as for every command.
  - Every command in the push response carries `age_s` (seconds since it was queued);
    `age_s` is a reserved key in `send_command` data.
- **Docs**: `reboot_mmi` in PROTOCOL.md, the button in HOME_ASSISTANT.md, and the reboot
  method with the commands that must never be used (`mib2_ioc_flash updateApp*`/`updateBolo*`,
  `fastReboot`, QNX `shutdown`, `/dev/ooc/reset`, `/dev/ooc/lp`) in research/power.md.
- **Map** (`daemon/conf/ha_sensors.map`):
  - New `oil_refill_volume` (L): `OilLevelData.refillVolume` × 0.125 l, the HMI's refill table
    (0 to 3.875 l in 0.125 l steps), guarded on unit 2 = litre. The captures give 8 → 1.0 l.
  - `battery_energy_state` is an enum with every firmware value: `bem_0` .. `bem_4`, `bem_7`
    (5), `bem_21` (6); it was a raw number. One engine-off capture shows `bem_21`.
  - `climate_ac` (A/C flag) is disabled: `AirconMasterViewOptions.airconAC` is NOT_EXISTING in
    every capture, with the engine running too. An existing `climate_ac` entity in Home
    Assistant gets no more values and can be deleted.
  - New map section "not available on this car" for the commented-out lines whose view option
    is NOT_EXISTING: `outside_temperature`, `oil_temperature`, `current_consumption`,
    `refuel_volume`, `climate_ac`, `climate_temp_left`. The remaining candidates are the
    MidFrequent light/ACC flags, `battery_voltage` (0.0 in every capture), `adblue_range` and
    the PDC distance.
- **Docs**: the HMI's car components subscribe their data when they start (gated by the MMI
  coding: Car Function Adaptations channels 9 parking heater, 36 efficiency program, 52 Sport,
  53 AdBlue), not when a screen opens. Tyre data is subscribed at HMI start. Outside, oil and
  coolant temperature, current consumption, doors/locks/windows, interior temperature, seat
  heating and the climate set temperatures are not provided to the MMI on the test car. AdBlue
  exists as `DSICarVehicleStates` attribute 18 (`updateDynamicVehicleInfoSCR`) but the stock HMI
  does not subscribe it there. `docs/SENSORS.md` lists the not-available lines apart from the
  candidates.

## v0.3.3 (2026-12-21): first release

Release assets: `hamib` (daemon, dynamically linked against the head unit's `libc.so.3` and
`libsocket.so.3`) and `sd_installer.zip`. The dynamic daemon was run on the car (MHI2,
K3346): pushes over LTE, tunnel restart and close on ignition off.

This repository (`ha_mmi`) is now the only source of truth: the integration in
`custom_components/ha_mmi`, the daemon in `daemon/`, the SD installer in `sd_installer/`. It
supersedes the separate development repositories `hamib` (daemon) and `ha_integration`
(integration), which are no longer updated.

- **ha_mmi 0.2.1** (integration):
  - Tunnel frame size: the 16 KB protocol limit is the data per frame (16384 bytes), so a frame
    is at most 3 + 16384 = 16387 bytes; documented as the wire contract in
    [docs/PROTOCOL.md](docs/PROTOCOL.md) (the daemon used to reject full-size frames from Home
    Assistant and close the tunnel, which broke scp/sftp uploads).
  - The car's WebSocket close reason (`idle`, `ignition_off`, `tunnel_close`, `disabled`) turns
    the tunnel switch off; before, a daemon idle timeout looked like a drop and the tunnel was
    reopened every ~10 minutes. Unexplained drops still keep the switch on.
  - Data towards LAN clients goes through a bounded queue per channel (1 MiB) written by the
    channel's own task: a stalled client loses only its channel instead of blocking the
    WebSocket receive loop for up to 20 s (which could also trip aiohttp's heartbeat and drop
    every channel).
  - The tunnel teardown always completes (it is shielded from aiohttp's handler cancellation);
    the `disconnected` event and the sensor state no longer get lost when a channel was open.
  - Changing `tunnel_bind`/`tunnel_port` in the options moves a running listener at once; the
    tunnel binary sensor's `listen` attribute shows the address actually bound.
  - An id dropped by a startup push and sent again later gets its entity back (no reload
    needed); an id that changes kind (sensor ↔ binary_sensor) gets its old entity removed and
    a new one of the new kind.
  - A newly accepted daemon boot is written to disk before the push is answered (it was only
    saved after 15 s: a crash in between made every later push of that run look stale).
  - Display precision: optional schema key `precision`, else 0 decimals for km/m/mi and 1 for
    speeds, consumption, temperatures and pressures (no more "170,300.00 km").
  - The map's `ignition` sensor no longer creates a second "Ignition" entity next to the
    built-in one; an existing duplicate is removed at setup.
  - Brand icon (`custom_components/ha_mmi/brand/`, original artwork), served locally by Home
    Assistant 2026.x.
- **hamib 0.3.3** (daemon):
  - Tunnel frames: up to 16384 data bytes + the 3-byte header (16387 bytes per WebSocket
    message) are accepted, as the wire contract says. 0.3.2 capped the whole message at 16384
    bytes, so the first full DATA frame of an scp/sftp upload ended the tunnel with
    "WebSocket protocol error". The daemon now also sends full 16384-byte DATA frames.
  - Close reasons: when hamib ends the tunnel it sends a close frame (1000) with the reason
    `idle`, `ignition_off`, `tunnel_close` or `disabled` (Home Assistant then turns the switch
    off instead of reopening the tunnel every 10 minutes), or `shutdown`, `no_response`,
    `error`. The frame goes out behind the queued data and hamib waits for the reply (at most
    1 s); an open aborted by the ignition going off is closed with `ignition_off` too.
  - No more busy loop: a channel whose socket hung up (POLLHUP/POLLERR) while the WebSocket send
    buffer was above 64 KB made `poll()` return at once, forever (100 % CPU until Home
    Assistant read again). Such a channel now stays out of the poll set until the buffer
    drains; its remaining data is then sent and the channel closed.
  - Messages: text up to 2000 bytes (Home Assistant allows 500 characters, i.e. up to 2000
    UTF-8 bytes; the old buffer took 511), every truncation (JSON strings, copies, log lines)
    backs off to a UTF-8 character boundary, responses up to 128 KB (a full queue of 20 long
    commands; a larger response failed the push and Home Assistant re-sent the same commands
    forever), up to 32 pending results, `messages.log` keeps 50 full-size lines (it was read
    with a 64 KB cap) and is read from the end.
  - Release binary: `make qnx-dynamic` builds `out/hamib-dyn`, linked against the unit's
    `libc.so.3` and `libsocket.so.3` (no QNX libc code inside; contents and licences in
    [THIRD_PARTY.md](THIRD_PARTY.md)); `make_sd` uses it by default (`--static` / `-Static`
    for the static build). No libm any more (own `floor`/`isfinite`).
- **SD installer 0.1.1**: a failed hand-over from the RCC to the MMX (`on -f mmx`, any return
  code) now always ends with `FAILED: could not run on the MMX (...)`: the MMX run leaves a
  result marker on the card, and the RCC checks it. The final `FAILED:` line is now really
  the last line.

## 0.1.0 (unreleased): first public layout

First version of the combined repository. Status: **experimental, tested on one Audi A4 B9 with
an MHI2 head unit, firmware MHI2_ER_AUG22_K3346.**

Components:
- **hamib 0.3.2** (daemon), imported from the development repository at commit
  `6abf8eb4fd12bd345de5ae36f57f7837fbbe0857` ("0.3.2: drive-capture sensors, hold:<ms> debounce;
  fast parallel test runner"). Changes for publication: placeholder push URL in the example
  config and the docs, paths adapted to this layout.
  - 0.3.2: sensors from the first driving captures (turn signals with a `hold:1500` debounce,
    current gear, speed-above-threshold, per-wheel tyre pressure/temperature/state), the `hold:<ms>`
    map transform, parallel e2e test runner.
  - 0.3.1: ignition flap filtering, tunnel allowed with an unknown ignition, no push loop on
    re-issued commands, network retries of the final push (up to 60 s, max 90 s).
  - 0.3.0: own DNS client, event-driven pushes with coalescing, HTTPS keep-alive, ClampSignal
    (terminal 15) as the ignition signal, `@slow` sensors.
- **ha_mmi 0.2.0** (Home Assistant integration "MMI Bridge"), imported from the development
  repository at commit `efff1e3eb3f8af9cd144e72ce14be361e3345033`. Changes for publication:
  `documentation`/`issue_tracker` in `manifest.json` (placeholders until the repository is
  published), neutral example IP in the options error text.
- **SD installer 0.1.0** (new): installs, updates, checks and removes the bridge from the M.I.B.
  green menu, without Ethernet or SSH. Patches the unit's own `lsd.sh` and
  `traceConfig.properties` in place with backups and validation (`ksh -n`), idempotent, logs to
  the card, prints `ALL OK` / `FAILED: ...`. Actions: install, uninstall, status, disable,
  enable, check; extras: usb_eth_install / usb_eth_restore (ASIX AX88772B USB Ethernet), diag,
  ssh_harden / ssh_unharden (key-only M.I.B. sshd). Sandbox test suite.
- **Decoder tools**: `dsi_sensors.py` accepts the full hamib map syntax (`@slow`, `na_le`,
  `na_ge`, `b64`, `hold`) and refuses VIN methods; tests use the VIN-masked fixtures.
- Documentation: install guide, how it works, sensors (generated from the map), protocol,
  security, troubleshooting, development, extras, research notes.
