# MMI Bridge — Home Assistant custom integration (`ha_mmi`)

Receives car data pushed by the `hamib` daemon running on the Audi MMI head unit
(MHI2) and hands pending commands back in each response. It also provides an
on-demand SSH tunnel to the head unit. The protocol (v1, tunnel v1.1, control
socket v1.2) is defined
in [PROTOCOL.md](PROTOCOL.md); this integration implements the
"Integration side" of that document. Step-by-step setup of the whole bridge:
[INSTALL.md](INSTALL.md).

```
car (hamib) --POST /api/ha_mmi/push, Bearer car_token--> Home Assistant
            <-- {"ok": true, "interval_s": 30, "commands": [...]} --
```

No polling: Home Assistant never contacts the car. Commands wait in a queue until
the car's next push. While the ignition is on, the car also keeps a small control
WebSocket open; when a command is queued, Home Assistant sends a "poke" on it and
the car pushes at once, so the command arrives in about 1–2 s instead of at the
next regular push (see [Control socket](#control-socket-v12)). The tunnel
WebSocket is opened only on request.

Tested against Home Assistant 2026.10 (the version pinned by
`pytest-homeassistant-custom-component` 0.13.375). Targets any 2026.x release.

## Install

1. Either **HACS** (HACS → ⋮ → Custom repositories → this repository's URL,
   category *Integration* → download "MMI Bridge"), or by hand: copy
   `custom_components/ha_mmi/` to `/config/custom_components/ha_mmi/`
   on the Home Assistant host. Copy only that folder: the top-level
   `custom_components/__init__.py` in this repo exists for the test harness.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → MMI Bridge.**

Requirements on the Home Assistant side:

- The car reaches Home Assistant over the internet, usually through a reverse
  proxy (nginx, SWAG, Caddy, Traefik, ...) with a valid certificate, at
  `https://<your-ha>/api/ha_mmi/push`, `wss://<your-ha>/api/ha_mmi/control` and
  `wss://<your-ha>/api/ha_mmi/tunnel`. All paths are under `/api/`, so the proxy
  forwards them, WebSocket upgrades included, like any other API call. A proxy
  read timeout of at least 60 s (nginx's default) keeps the control socket up:
  the car pings every 45 s.
- `http:` must trust the proxy (`use_x_forwarded_for: true` and
  `trusted_proxies`). Otherwise every request seems to come from the proxy IP,
  and an ip_ban would lock out the whole proxy.

## Config flow

1. **Name** (default `Audi A4`) and **Car ID** (default `a4b9`, lowercase letters,
   digits, `-`, `_`). The car ID is the entry's unique ID: you cannot add the same
   car twice.
2. **Car token**: the integration generates a random token
   (`secrets.token_urlsafe(32)`) and shows it with the push URL. Copy it into the
   daemon configuration, then press Submit to create the entry.

**Options** (gear icon on the entry):

- shows the current token and push URL again;
- **Push interval** (10–300 s, default 30): returned as `interval_s` in every
  response;
- **SSH tunnel listen address / port** (default `0.0.0.0` / `2223`) and **idle
  timeout** (default 10 min); see [SSH tunnel](#on-demand-ssh-tunnel-v11). A
  changed address or port moves a running listener at once: the car's WebSocket
  and the open SSH sessions stay up, new clients use the new address. If the new
  address cannot be bound, the old one is bound again; if that fails too, the
  tunnel is closed (`listen_failed`);
- **Generate a new token**: the new token takes effect at once and is shown on the
  next screen. Until the daemon has the new token, its pushes get a 401 and count
  as failed logins (see Security).

## Entities

All entities belong to one device per car (name = entry name, e.g. "Audi A4").
Entity IDs below assume the name "Audi A4".

| Entity | Source |
|---|---|
| `sensor.audi_a4_<name>` / `binary_sensor.audi_a4_<name>` | one per `schema` item (`kind` = `sensor` / `binary_sensor`), except the id `ignition` |
| `sensor.audi_a4_<id>` | ids in `sensors` that have no schema item become plain sensors named after the id |
| `sensor.audi_a4_adblue_*` | schema items like the others: hamib declares `adblue_range` (km), `adblue_level` (%), `adblue_refill`, `adblue_refill_max` (L, volume storage), `adblue_tank_volume` (L, diagnostic) and `adblue_status` (enum) when it reads its HMI module's extra file (`extra_path`). They keep their last values with the ignition off; on a car without AdBlue they stay unknown. See [SENSORS.md](SENSORS.md#adblue-from-the-hmi-modules-extra-file) |
| `binary_sensor.audi_a4_engine_running` | "Engine running" (device class `running`), a schema item like the others, from the same extra file (HMI module 0.9 or later): on while the engine runs, off when it stops with the ignition on and at ignition off, unknown when the module gets no valid engine speed. A start or stop is pushed at once and arrives about 1 to 8 s after it happens (the module samples the engine speed every 4 s by default), so it suits automations such as "the engine has started"; for "the car is on" use the ignition. See [SENSORS.md](SENSORS.md#engine-running-from-the-hmi-modules-extra-file) |
| `sensor.audi_a4_last_seen` | timestamp of the last valid push (diagnostic). Attributes: `event`, `boot`, `seq`, `uptime_s` (the last three are not recorded) |
| `binary_sensor.audi_a4_ignition` | `ignition` field (or the `ignition_on`/`ignition_off` event when the field is missing). The map's `ignition` sensor shows the same signal, so it gets no entity of its own; a duplicate "Ignition" entity found in the registry is removed at setup |
| `binary_sensor.audi_a4_mmi_awake` | "MMI awake" (it: "MMI sveglia"; diagnostic; states "Awake" / "Asleep"; integration 0.2.5 and later): on while the MMI is up and the car keeps reporting, i.e. the data is fresh. See [MMI awake](#mmi-awake). Attributes: `ignition_off_reports` (true while the car reports with the ignition off), `until` (when it turns off without a new push) |
| `device_tracker.audi_a4` | GPS tracker from `location` (`acc_m` → GPS accuracy, 0 without it; `speed_kmh` and `heading` as attributes, absent when the push leaves them out). Created on the first push that carries a location; hamib sends one only with its HMI module's position file (or a map with `_gps_*` ids) and `send_location=1` |
| `switch.audi_a4_ssh_tunnel` | requests the SSH tunnel; off after every restart |
| `binary_sensor.audi_a4_tunnel` | on while the tunnel WebSocket is up and the LAN listener runs (diagnostic). Attributes: `listen`, `channels`, `connected_since` |
| `binary_sensor.audi_a4_control_link` | "Control link" (it: "Collegamento di controllo"; connectivity, diagnostic): on while the car's control socket is connected, i.e. queued commands reach the car at once. Off with the ignition off, and with a daemon older than 0.3.7. Attributes: `connected_since`, `pokes_sent` |
| `button.audi_a4_reboot_mmi` | "Reboot MMI" (it: "Riavvia MMI"; device class `restart`, configuration category): reboots the head unit, see [Reboot MMI](#reboot-mmi). Attributes: `command_id`, `pressed`, `result`, `message` |
| `notify.audi_a4_message` | "Message" (it: "Messaggio"; integration 0.2.4 and later): the car as a notification target for `notify.send_message`, see [Notify entity](#notify-entity). State: time of the last message sent |

Behaviour:

- **Dynamic entities**: a schema item or sensor id that has not been seen before
  creates an entity at once, without a reload. The schema, the last values,
  ignition, the MMI awake flag, location, last (boot, seq) and the command queue are stored in
  `.storage/ha_mmi.<entry_id>` (private file), so entities and their last
  values survive restarts.
- **Removed and changed ids**: a `startup` push carries the daemon's complete
  schema. An id it no longer lists loses its entity and its stored value; an
  id sent again later gets its entity back, without a reload. An id that
  changes `kind` (sensor ↔ binary_sensor) gets a new entity of the new kind and
  the old one is removed.
- **Values**: `null` → state `unknown`. Entities keep the last value while the
  car is off. They are not made unavailable.
- **Schema validation**: `device_class`, `state_class` and `unit` are used when
  Home Assistant accepts them. If not, they are dropped and a warning is logged:
  - unknown classes are ignored;
  - a unit that does not fit the device class drops the device class and keeps the unit;
  - a state class that does not fit the device class is dropped;
  - non-numeric classes (`timestamp`, `date`, `enum`) lose unit and state class.

  `options` makes an `enum` sensor. `entity_category: diagnostic` is honoured.
  `icon` must be `mdi:...`.
- **Display precision**: the schema key `precision` (0–6 decimals) sets it for a
  numeric sensor. Without it: 0 decimals for km, m, mi and kPa; 1 for km/h,
  mph, m/s, km/L, L/100km, mpg, kWh/100km, °C, °F, bar and psi; other units use
  Home Assistant's default.
- **Bad values**: if a numeric sensor receives text, or an enum receives a value
  outside its `options`, the state is `unknown`. This does not raise an error.
- Timestamp sensors accept ISO 8601 strings or epoch seconds. Binary sensors
  accept booleans, numbers and `on/off/true/false/open/closed/...`.

## MMI awake

The head unit also runs with the ignition off: for 1–3 minutes after a drive, after an unlock
or a door opening, and when the driver switches it on with its power button. hamib 0.3.9 keeps
reporting then (*awake reporting*, `awake_reporting=1` in the car's settings.conf, the
default): pushes on change at least 10 s apart and a heartbeat every 120 s, with
`"ignition": false` and `"awake": true`. It never opens the control socket or the tunnel with
the ignition off, so commands wait for the next push (at most about 2 minutes) and the SSH
tunnel switch is turned off as usual.

`binary_sensor.audi_a4_mmi_awake` tells automations whether the values are current:

- **on** while the last push says that more reports follow and is at most 3 minutes old. Every
  push with the ignition on says so; with the ignition off, a push with `"awake": true` (the
  `ignition_off` push when awake reporting follows, the reports after it, the `startup` push
  of an MMI that booted with the ignition off);
- **off** at once after a push with `"awake": false` (the MMI power state says the unit goes
  down, the 30-minute limit, or awake reporting switched off), after an `ignition_off` push
  without `awake` (awake reporting off, or a daemon before 0.3.9), and 3 minutes after the last
  push when none follows (the unit powered down without a warning, or no network);
- the flag is stored with the other state, so after a Home Assistant restart it is on again
  until the 3 minutes since the last push have passed.

Example: notify only with fresh data.

```yaml
condition:
  - condition: state
    entity_id: binary_sensor.audi_a4_mmi_awake
    state: "on"
```

## Push handling

- `Authorization: Bearer <car_token>` is compared with `hmac.compare_digest`
  against the token of every config entry. The match selects the car. `car_id`
  in the body is only checked: a mismatch is logged once and listed in
  diagnostics.
- The body is limited to 64 KB (413). Invalid JSON returns 400 `invalid_json`. A
  wrong `v` returns 400 `unsupported_version`. Bad top-level fields return 400.
  Single bad schema items, sensor values or a bad location are skipped. The rest
  of the push is still applied.
- **Stale pushes**: a push whose `(boot, seq)` is not newer than the last
  accepted one is ignored for state. It still gets a normal 200 response with
  the pending commands, and its `ack`/`results` are still applied. Otherwise a
  command could be executed twice. Exception: a `startup` push with a *different*
  `boot` is always accepted. The daemon may pick a random boot when it cannot
  persist one, and that boot can be lower than the previous one.
- **Response**: `{"ok": true, "interval_s": N, "commands": [...]}`. Each command
  is `{"id", "type", <fields>, "ttl_s", "age_s"}`. Here `ttl_s` is the remaining
  lifetime in seconds and `age_s` the whole seconds since the command was queued
  (Home Assistant's clock; the car's clock is not set). Errors are
  `{"ok": false, "error": "..."}`:
  - 400: bad request (see above);
  - 401: missing or wrong token;
  - 403: the entry is disabled, or the IP is banned by Home Assistant;
  - 413: body larger than 64 KB;
  - 503: the entry is not loaded yet.

## Services (actions)

`ha_mmi.send_message`

With the [HMI module](HMI_MODULE.md) installed, the car shows the text as a pop-up `HA: <text>`
(ignition on, *Show pop-ups* on) and lists the newest three on its "Home Assistant" page.

| field | | |
|---|---|---|
| `text` | required | up to 500 chars |
| `ttl_s` | optional, default 600 | 1 s – 7 days |
| `car_id` / `device_id` | optional | target car(s); default: all cars |

`ha_mmi.send_command`

| field | | |
|---|---|---|
| `type` | required | `[a-z0-9_]{1,32}`; v1 types: `message`, `noop`, `reboot_mmi` (prefer the button: it checks that the car is online) |
| `data` | optional | object, max 4 KB. Its keys are merged into the command; `id`, `type`, `ttl_s` and `age_s` are reserved |
| `ttl_s`, `car_id`, `device_id` | | as above |

Commands are queued per car and stored on disk. They are sent in every push
response until the car acks them (or reports a result) or they expire. Each car
holds at most 20 commands; when the queue is full, the oldest command is dropped
and a warning is logged. Every queued command pokes the car over its control
socket when it is connected, so it goes out in about 1–2 s; otherwise it waits
for the next push (at the latest the daemon's 60 s heartbeat while the ignition
is on). The car's ack and result follow about 2 s later.

Both services can return a response
(`{"commands": [{"car_id": "a4b9", "command_id": "..."}]}`) when called with
`response_variable`.

**Event** `ha_mmi_command_result`, fired once per result id:

```yaml
car_id: a4b9
config_entry_id: ...
device_id: ...
command_id: 3f2c...
type: message        # null if the command was not acked recently
ok: true
msg: ""
```

## Notify entity

`notify.audi_a4_message` (one per car; the entity ID is `notify.<car name>_message`) makes
the car a target of Home Assistant's standard `notify.send_message` action, so it appears in
the UI's notify actions next to phones and other targets.

- It queues the same command as `ha_mmi.send_message`: type `message`, TTL 600 s, for this
  car only. The same limits apply (at most 500 characters). An empty or blank message is
  refused with an error.
- With a `title`, the text is `<title>: <message>` (the 500 characters include the title).
- Like the service, and unlike the Reboot MMI button, it works while the car is off: the
  message waits in the queue until the car pushes, or is dropped after 600 s. With the control
  socket up, the car is poked and gets it in about 1–2 s.
- The entity's state is the time of the last message sent through it. For a different TTL,
  several cars at once, or the command ID in a response, use `ha_mmi.send_message`.

```yaml
actions:
  - action: notify.send_message
    target:
      entity_id: notify.audi_a4_message
    data:
      title: Garage
      message: "Door open"     # text queued: "Garage: Door open"
```

## Reboot MMI

`button.audi_a4_reboot_mmi` reboots the head unit, for example when the MMI hangs while
the daemon still pushes. The unit is back after about 1 to 1.5 minutes; the daemon then
sends a `startup` push, and an SSH tunnel whose switch is still on is opened again.

- **Press**: refused with an error, and nothing queued, when the car is not online:
  ignition off (`binary_sensor.audi_a4_ignition` off) or no push in the last 3 minutes.
  Also refused while an earlier press still waits for the car. Otherwise the command
  `reboot_mmi` is queued with a TTL of 60 s and goes out with the next push response:
  at once with the control socket up, else within 60 s (the daemon pushes at least
  every 60 s while the ignition is on).
- **Result** in the button's attributes (and in the `ha_mmi_command_result` event, `type:
  reboot_mmi`):

  | `result` | meaning |
  |---|---|
  | `pending` | queued, the car has not answered yet |
  | `ok` | `message: rebooting`: the car accepted it and the unit reboots now |
  | `failed` | the car refused it; `message` is the reason (see below) |
  | `expired` | the car did not pick it up within 60 s; it is never delivered later |

  The car's reasons: `stale: ...` (queued more than 60 s before it arrived), `ignition
  off`, `flash or backup in progress (<marker>)`, `reboot tool missing: <path>`, `rate
  limited: one reboot per 10 min, retry in N s`, `reboot already in progress`, and
  `cancelled: ...` when the car accepted it but could not deliver its answer to Home
  Assistant within 20 s (it reboots only after Home Assistant has the answer).
- During the reboot the tunnel closes with the reason `shutdown`, so the tunnel switch
  stays on.

Guards on the car and the reboot method: [PROTOCOL.md](PROTOCOL.md#reboot_mmi) and
[research/power.md](research/power.md#rebooting-the-head-unit).

## On-demand SSH tunnel (v1.1)

This reaches the head unit's sshd (127.0.0.1:22 on the MMI) from the home LAN
while the car is on LTE. No router port is opened: everything rides on the
existing HTTPS endpoint.

```
ssh -p 2223 root@<ha-host>  ->  HA listener <tunnel_bind>:<tunnel_port>
    -> WebSocket /api/ha_mmi/tunnel (opened by the car) -> MMI 127.0.0.1:22
```

1. Turn on `switch.audi_a4_ssh_tunnel`. With the control socket up, this pokes
   the car, so the tunnel opens in a second or two.
2. While the switch is on and the tunnel is not up, every push response carries
   `{"id": <new uuid>, "type": "tunnel_open", "ttl_s": 120}`. Each response uses a
   fresh id, so a daemon that de-duplicates ids still retries. When the car
   refuses (`ok: false`), the command is not offered again for 60 s.
3. The daemon (ignition not definitely off, `enabled=1`, `tunnel_allowed=1`) opens
   `wss://<your-ha>/api/ha_mmi/tunnel` with the same Bearer car token.
   - A missing or wrong token returns 401 and counts as a failed login, as for
     the push endpoint.
   - While the switch is off the endpoint answers 409 `not_requested`. This is
     not counted as a failed login.
   - A new connection replaces an existing one.
4. While the WebSocket is up, Home Assistant listens on
   `<tunnel_bind>:<tunnel_port>`. `binary_sensor.audi_a4_tunnel` turns on.
   - Each TCP client becomes a channel: Home Assistant sends OPEN, the car
     answers OPEN_OK or OPEN_FAIL, then DATA flows both ways until either side
     sends CLOSE.
   - At most 4 channels; a 5th client is closed at once.
   - Frames are binary, op + channel (2 bytes, big endian) + at most 16384 data
     bytes, so one WebSocket message is at most 16387 bytes; a larger message is
     a protocol error (see the wire contract in [PROTOCOL.md](PROTOCOL.md#wire-contract-both-sides-must-agree)).
5. Teardown:
   - **Switch off**: Home Assistant closes the WebSocket and queues a
     `tunnel_close` command.
   - **`ignition_off` push** and **idle timeout** (no channel data for
     `tunnel_idle_min`, default 10 min): the switch turns off and the WebSocket
     is closed.
   - **The car closes the tunnel on purpose**: its close frame (code 1000)
     carries the reason `idle`, `ignition_off`, `tunnel_close` or `disabled`;
     the switch turns off, and a new session needs the switch again.
   - **Any other drop** (close reason `shutdown`, `no_response` or `error`, an
     empty reason, no close frame, a WebSocket error): the switch stays on, so
     the next push response offers `tunnel_open` again.
   - **Unload or Home Assistant restart**: the tunnel closes and the switch is
     off afterwards.

   In every case the listener stops and all channels are closed.

Flow control:

- **LAN client → car**: a channel reads at most 16384 bytes from its TCP
  client, then waits until the frame is sent. aiohttp blocks the send while its
  transmit buffer is above 64 KB.
- **Car → LAN client**: data goes into a queue per channel (at most 1 MiB),
  written to the client by the channel's own task, so the WebSocket receive loop
  never waits for a client. A client that falls further behind, or takes no
  data for 20 s, loses its channel (`client_stalled`, CLOSE sent to the car);
  the WebSocket, its heartbeat (30 s ping/pong) and the other channels are not
  affected.

**Event** `ha_mmi_tunnel`. Every action is also logged at INFO level, refusals at
WARNING. Every event carries `car_id`, `config_entry_id` and `action`. The
actions and their extra fields:

| `action` | Extra fields |
|---|---|
| `requested` | `reason`: `switch` |
| `cancelled` | `reason`: `switch`, `ignition_off`, `idle`, or the car's close reason `tunnel_close` / `disabled` |
| `connected` | `bind`, `port`, `listen` (the address actually bound) |
| `listener_moved` | `bind`, `port`, `listen` (options changed while the tunnel was up) |
| `disconnected` | `reason`: `switch`, `ignition_off`, `idle`, `unload`, `replaced`, `listen_failed`, `websocket_error`, `car_disconnected` (no or empty close reason), or the reason in the car's close frame (`tunnel_close`, `disabled`, `shutdown`, `no_response`, `error`, ...) |
| `channel_open` | `channel`, `peer` |
| `channel_close` | `channel`, `peer`, `reason` (e.g. `client_closed`, `car_closed`, `client_stalled`, `open_failed`, `open_timeout`), `bytes_to_car`, `bytes_from_car` |
| `channel_refused` | `peer` (not connected, or already 4 channels) |
| `error` | `reason`, e.g. `listen failed: ...` when the listen port is busy |

**The listener must be LAN-only.** The default bind `0.0.0.0` listens on every
interface of the Home Assistant host:

- Never forward `tunnel_port` on the router, and never proxy it through the reverse proxy.
- If the host has a public interface, bind to the LAN address instead
  (option `tunnel_bind`) or firewall the port.
- The listener does no authentication of its own. It forwards only to the MMI's
  sshd, which is key-only.

## Control socket (v1.2)

Commands normally ride on the response to the car's next push, which can be up to
a minute away when nothing changes in the car. The control socket removes that
wait:

```
car (hamib) --wss /api/ha_mmi/control, Bearer car_token--> Home Assistant
            <-- {"t":"poke"} (a command was queued)
car         --POST /api/ha_mmi/push--> ... response with the command
```

- The daemon (0.3.7 and later) opens `wss://<your-ha>/api/ha_mmi/control` with
  the car token while the ignition is on and `enabled=1`, after its
  `startup`/`ignition_on` push went through, and closes it at ignition off,
  when disabled, and when it stops. It is never open with the ignition off, also
  not while the car reports with the ignition off ([MMI awake](#mmi-awake)): a
  command queued then arrives with the next report, at most about 2 minutes later.
- Authentication as for the push: a missing or wrong token returns 401 and counts
  as a failed login (ip_ban); a disabled entry returns 403, an entry not loaded
  503. A plain GET without a WebSocket upgrade returns 400 `websocket_required`.
- One connection per car: a new one replaces the old one (closed with the reason
  `replaced`).
- Whenever a command is queued (`ha_mmi.send_message`, `ha_mmi.send_command`, the
  notify entity, the Reboot MMI button, the `tunnel_close` of the tunnel switch, any
  future command)
  and when the tunnel switch turns on, Home Assistant sends one text message
  `{"t":"poke"}`. Commands queued together give one poke. The poke carries no
  data: the car answers with a normal push, and the commands, acks and results
  travel in the push and its response exactly as before. Responses never poke,
  so there is no loop.
- Keep-alive: the car pings every 45 s and Home Assistant answers (aiohttp
  autoping). Nothing from the car for 120 s: the connection is dead and closed
  (`timeout`). The car declares it dead after 100 s without a pong and reconnects.
- Close reasons sent by Home Assistant: `replaced`, `timeout`, `unload` (entry
  unloaded or reloaded), `stop` (Home Assistant stops). The car reconnects with
  backoff (2, 5, 15, 30, 60 s, plus jitter).
- Without a control socket (an older daemon, the car parked, the proxy drops
  WebSocket upgrades) nothing changes: commands wait for the next push. The
  daemon's regular pushes (heartbeat 60 s, interval 30 s) go on with the socket
  up too, so a socket that dies silently costs at most that wait.
- `binary_sensor.audi_a4_control_link` shows the state; diagnostics have a
  `control` block (`up`, `connected_since`, `connects`, `pokes_sent`,
  `last_poke`, `last_close_reason`, `receive_timeout_s`). Connections and closes
  are logged at INFO level, pokes at DEBUG.

## Example automation: message to the car when the gate opens

Replace `binary_sensor.gate` with your gate entity.

```yaml
alias: "Audi: gate opened"
triggers:
  - trigger: state
    entity_id: binary_sensor.gate
    from: "off"
    to: "on"
conditions:
  # Only useful while driving: with the ignition off the HMI module shows no
  # pop-ups (and the car pushes only while the MMI is awake), so the message
  # would expire unseen.
  - condition: state
    entity_id: binary_sensor.audi_a4_ignition
    state: "on"
actions:
  - action: ha_mmi.send_message
    data:
      text: "Gate open"
      ttl_s: 120
mode: single
```

The same with the [notify entity](#notify-entity) (TTL fixed at 600 s):

```yaml
alias: "Audi: gate opened (notify)"
triggers:
  - trigger: state
    entity_id: binary_sensor.gate
    from: "off"
    to: "on"
conditions:
  - condition: state
    entity_id: binary_sensor.audi_a4_ignition
    state: "on"
actions:
  - action: notify.send_message
    target:
      entity_id: notify.audi_a4_message
    data:
      title: Gate
      message: "open"
mode: single
```

Notify when the car rejects a command:

```yaml
alias: "Audi: command failed"
triggers:
  - trigger: event
    event_type: ha_mmi_command_result
    event_data:
      ok: false
actions:
  - action: persistent_notification.create
    data:
      title: "MMI Bridge"
      message: "Command {{ trigger.event.data.type }} failed: {{ trigger.event.data.msg }}"
```

## Example dashboard

The dashboard in the README screenshots, made only of this integration's entities.
To use it: **Settings → Dashboards → Add dashboard → New dashboard from scratch**, open
it, then **⋮ → Edit dashboard → ⋮ → Raw configuration editor** and paste the YAML below.

Entity IDs assume the name "Audi A4" and the sensor names of the default `hamib` map.
Entity IDs are made from the entity names in the language Home Assistant used when the
entities were created. With Home Assistant in another language, the three built-in
entities get other IDs: in Italian they are `sensor.audi_a4_ultimo_contatto`,
`binary_sensor.audi_a4_quadro_acceso` and `switch.audi_a4_tunnel_ssh`. Check the device
page and adjust the IDs.

`hours_to_show: 2` frames one drive, as in the screenshots. Use `24` or more for
everyday use. TPMS values arrive only while driving (on the test car, with the MMI tyre
menu open) and are `unknown` when parked, so the tyres have their own view.

```yaml
title: Audi A4 (MMI Bridge)
views:
  - title: Overview
    path: overview
    icon: mdi:car
    type: sections
    max_columns: 3
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Car status
            icon: mdi:car-info
          - type: tile
            entity: binary_sensor.audi_a4_ignition
            name: Ignition
          - type: tile
            entity: sensor.audi_a4_last_seen
            name: Last seen
            icon: mdi:access-point-network
          - type: tile
            entity: sensor.audi_a4_odometer
            name: Odometer
          - type: tile
            entity: sensor.audi_a4_range
            name: Range
          - type: gauge
            entity: sensor.audi_a4_fuel_level
            name: Fuel level
            min: 0
            max: 100
            needle: true
            severity:
              red: 0
              yellow: 15
              green: 30
          - type: tile
            entity: sensor.audi_a4_audi_drive_select
            name: Drive select
          - type: tile
            entity: sensor.audi_a4_gear_selector
            name: Gear selector
          - type: tile
            entity: binary_sensor.audi_a4_lights_on_night_design
            name: Lights on
          - type: tile
            entity: binary_sensor.audi_a4_climate_control
            name: Climate control
      - type: grid
        cards:
          - type: heading
            heading: Service
            icon: mdi:wrench-clock
          - type: tile
            entity: sensor.audi_a4_oil_change_due_in_distance
            name: Oil change due in
          - type: tile
            entity: sensor.audi_a4_oil_change_due_in_time
            name: Oil change due in
          - type: tile
            entity: sensor.audi_a4_inspection_due_in_distance
            name: Inspection due in
          - type: tile
            entity: sensor.audi_a4_inspection_due_in_time
            name: Inspection due in
          - type: tile
            entity: sensor.audi_a4_oil_level_status
            name: Oil level
          - type: tile
            entity: binary_sensor.audi_a4_fuel_reserve_warning
            name: Fuel reserve
          - type: tile
            entity: sensor.audi_a4_gearbox_oil_temperature
            name: Gearbox oil temperature
            grid_options:
              columns: 12
              rows: 2
            features_position: bottom
            features:
              - type: trend-graph
                hours_to_show: 2
          - type: heading
            heading: Diagnostics
            heading_style: subtitle
            icon: mdi:console
          - type: tile
            entity: switch.audi_a4_ssh_tunnel
            name: SSH tunnel
            features_position: inline
            features:
              - type: toggle
          - type: tile
            entity: binary_sensor.audi_a4_tunnel
            name: Tunnel connected
      - type: grid
        cards:
          - type: heading
            heading: Trip computer
            icon: mdi:map-marker-distance
          - type: heading
            heading: Since start
            heading_style: subtitle
          - type: tile
            entity: sensor.audi_a4_trip_since_start_distance
            name: Distance
          - type: tile
            entity: sensor.audi_a4_trip_since_start_average_speed
            name: Avg speed
          - type: tile
            entity: sensor.audi_a4_trip_since_start_average_consumption
            name: Avg consumption
          - type: tile
            entity: sensor.audi_a4_trip_since_start_driving_time
            name: Driving time
          - type: heading
            heading: Long term
            heading_style: subtitle
          - type: tile
            entity: sensor.audi_a4_trip_long_term_distance
            name: Distance
          - type: tile
            entity: sensor.audi_a4_trip_long_term_average_speed
            name: Avg speed
          - type: tile
            entity: sensor.audi_a4_trip_long_term_average_consumption
            name: Avg consumption
          - type: tile
            entity: sensor.audi_a4_trip_long_term_driving_time
            name: Driving time
  - title: History
    path: history
    icon: mdi:chart-line
    type: sections
    max_columns: 2
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Fuel and range
            icon: mdi:gas-station
          - type: history-graph
            hours_to_show: 2
            grid_options:
              columns: 12
            entities:
              - entity: sensor.audi_a4_fuel_level
                name: Fuel level
              - entity: sensor.audi_a4_range
                name: Range
          - type: heading
            heading: Ignition and lights
            icon: mdi:key
          - type: history-graph
            hours_to_show: 2
            grid_options:
              columns: 12
            entities:
              - entity: binary_sensor.audi_a4_ignition
                name: Ignition
              - entity: binary_sensor.audi_a4_lights_on_night_design
                name: Lights on
              - entity: binary_sensor.audi_a4_climate_control
                name: Climate control
      - type: grid
        cards:
          - type: heading
            heading: Gearbox oil temperature
            icon: mdi:thermometer
          - type: history-graph
            hours_to_show: 2
            grid_options:
              columns: 12
            entities:
              - entity: sensor.audi_a4_gearbox_oil_temperature
                name: Gearbox oil
          - type: heading
            heading: Trip distance since start
            icon: mdi:map-marker-distance
          - type: history-graph
            hours_to_show: 2
            grid_options:
              columns: 12
            entities:
              - entity: sensor.audi_a4_trip_since_start_distance
                name: Distance since start
  - title: Tyres
    path: tyres
    icon: mdi:car-tire-alert
    type: sections
    max_columns: 2
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Tyre pressure
            icon: mdi:car-tire-alert
          - type: tile
            entity: sensor.audi_a4_tyre_pressure_front_left
            name: Front left
          - type: tile
            entity: sensor.audi_a4_tyre_pressure_front_right
            name: Front right
          - type: tile
            entity: sensor.audi_a4_tyre_pressure_rear_left
            name: Rear left
          - type: tile
            entity: sensor.audi_a4_tyre_pressure_rear_right
            name: Rear right
          - type: heading
            heading: Tyre temperature
            icon: mdi:thermometer
          - type: tile
            entity: sensor.audi_a4_tyre_temperature_front_left
            name: Front left
          - type: tile
            entity: sensor.audi_a4_tyre_temperature_front_right
            name: Front right
          - type: tile
            entity: sensor.audi_a4_tyre_temperature_rear_left
            name: Rear left
          - type: tile
            entity: sensor.audi_a4_tyre_temperature_rear_right
            name: Rear right
      - type: grid
        cards:
          - type: heading
            heading: Tyre history (TPMS, while the car displays it)
            icon: mdi:chart-line
          - type: history-graph
            hours_to_show: 2
            grid_options:
              columns: 12
            entities:
              - entity: sensor.audi_a4_tyre_pressure_front_left
                name: Pressure FL
              - entity: sensor.audi_a4_tyre_pressure_front_right
                name: Pressure FR
              - entity: sensor.audi_a4_tyre_pressure_rear_left
                name: Pressure RL
              - entity: sensor.audi_a4_tyre_pressure_rear_right
                name: Pressure RR
              - entity: sensor.audi_a4_tyre_temperature_front_left
                name: Temperature FL
              - entity: sensor.audi_a4_tyre_temperature_front_right
                name: Temperature FR
              - entity: sensor.audi_a4_tyre_temperature_rear_left
                name: Temperature RL
              - entity: sensor.audi_a4_tyre_temperature_rear_right
                name: Temperature RR
```

## Security notes

- The three endpoints (`/api/ha_mmi/push`, `/api/ha_mmi/control`,
  `/api/ha_mmi/tunnel`) are public
  (`requires_auth = False`) because the car has no Home Assistant credentials.
  They check their own token: 256 random bits per car, compared in constant
  time. The body is not read, and the WebSocket not upgraded, before the token is
  checked.
- A missing or wrong token raises `HTTPUnauthorized`. Home Assistant's
  `ban_middleware` catches it and calls `process_wrong_login()`, the same path
  core uses for failed logins. This logs a warning, creates the "Login attempt
  failed" notification, and, when `http: ip_ban_enabled` and
  `login_attempts_threshold` are set, counts towards an IP ban. A valid token
  resets the counter for that IP (`process_success_login`), as a successful
  login does. Bad requests that carry a valid token (400/413) are not counted.
- The daemon must back off on 401/403. PROTOCOL.md requires 10 minutes. A
  daemon with a stale token reaches the ban threshold slowly. Once the IP is
  banned, remove it from `ip_bans.yaml`.
- The car's mobile IP changes often, so a ban usually hits only one session.
  With a misconfigured proxy, however, it hits the proxy's IP (see Install).
- The token is stored in the config entry (`.storage/core.config_entries`), like
  any other integration secret. It is visible only to admins, in the options
  dialog. Regenerate it if it leaks.
- Diagnostics redact the token, the location (`lat`/`lon`) and message texts.
- The state file `.storage/ha_mmi.<entry_id>` contains the last location. It is
  written with private file permissions.
- `car_token` is not a Home Assistant access token. A leaked car token lets
  someone:
  - push fake car data;
  - read the queued commands (e.g. messages);
  - hold the car's control socket (replacing the car's own connection), so it
    learns when a command is queued; the real car then gets its commands with
    its next regular push instead of at once;
  - while the tunnel switch is on, impersonate the car on the tunnel. LAN SSH
    clients would then talk to the attacker instead of the MMI, so host-key
    checking in the SSH client matters.

  It gives no other access to Home Assistant.
- The SSH tunnel listener exists only while the switch is on and the car is
  connected. Keep it LAN-only (see the tunnel section).

## Development / tests

```
custom_components/ha_mmi/     the integration
tests/                        pytest-homeassistant-custom-component tests (Linux/WSL),
                              including a loopback tunnel test (fake car + echo server)
                              and the control socket (pokes, replace, timeout, unload),
                              the Reboot MMI button, the notify entity and MMI awake
tests/fixtures/               sample payloads (no VIN)
tests_standalone/             protocol tests, no Home Assistant needed
```

(paths relative to the repository root; see also [DEVELOPMENT.md](DEVELOPMENT.md))

- Standalone tests run anywhere, including Windows:
  `python tests_standalone/test_protocol.py`
- Full tests need Linux, because Home Assistant imports `fcntl`. Under WSL:

  ```
  uv venv -p 3.14 .venv && . .venv/bin/activate
  uv pip install pytest-homeassistant-custom-component==0.13.375
  # The plugin does not pin the bluetooth stack; match HA 2026.10:
  uv pip install habluetooth==7.1.2 bleak==3.0.2 bluetooth-auto-recovery==1.6.4
  python -m pytest
  ```
