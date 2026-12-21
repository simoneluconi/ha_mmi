# MMI Bridge — Home Assistant custom integration (`ha_mmi`)

Receives car data pushed by the `hamib` daemon running on the Audi MMI head unit
(MHI2) and hands pending commands back in each response. It also provides an
on-demand SSH tunnel to the head unit. The protocol (v1, tunnel v1.1) is defined
in [PROTOCOL.md](PROTOCOL.md); this integration implements the
"Integration side" of that document. Step-by-step setup of the whole bridge:
[INSTALL.md](INSTALL.md).

```
car (hamib) --POST /api/ha_mmi/push, Bearer car_token--> Home Assistant
            <-- {"ok": true, "interval_s": 30, "commands": [...]} --
```

No polling: Home Assistant never contacts the car. Commands wait in a queue until
the car's next push. The only long-lived connection is the tunnel WebSocket, which
the car opens only on request.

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
  `https://<your-ha>/api/ha_mmi/push` and `wss://<your-ha>/api/ha_mmi/tunnel`.
  Both paths are under `/api/`, so the proxy forwards them, WebSocket upgrades
  included, like any other API call.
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
  timeout** (default 10 min); see [SSH tunnel](#on-demand-ssh-tunnel-v11). Address
  and port changes apply to the next tunnel session;
- **Generate a new token**: the new token takes effect at once and is shown on the
  next screen. Until the daemon has the new token, its pushes get a 401 and count
  as failed logins (see Security).

## Entities

All entities belong to one device per car (name = entry name, e.g. "Audi A4").
Entity IDs below assume the name "Audi A4".

| Entity | Source |
|---|---|
| `sensor.audi_a4_<name>` / `binary_sensor.audi_a4_<name>` | one per `schema` item (`kind` = `sensor` / `binary_sensor`) |
| `sensor.audi_a4_<id>` | ids in `sensors` that have no schema item become plain sensors named after the id |
| `sensor.audi_a4_last_seen` | timestamp of the last valid push (diagnostic). Attributes: `event`, `boot`, `seq`, `uptime_s` (the last three are not recorded) |
| `binary_sensor.audi_a4_ignition` | `ignition` field (or the `ignition_on`/`ignition_off` event when the field is missing) |
| `device_tracker.audi_a4` | GPS tracker from `location` (`acc_m` → GPS accuracy, `speed_kmh` and `heading` as attributes). Created on the first push that carries a location |
| `switch.audi_a4_ssh_tunnel` | requests the SSH tunnel; off after every restart |
| `binary_sensor.audi_a4_tunnel` | on while the tunnel WebSocket is up and the LAN listener runs (diagnostic). Attributes: `listen`, `channels`, `connected_since` |

Behaviour:

- **Dynamic entities**: a schema item or sensor id that has not been seen before
  creates an entity at once, without a reload. The schema, the last values,
  ignition, location, last (boot, seq) and the command queue are stored in
  `.storage/ha_mmi.<entry_id>` (private file), so entities and their last
  values survive restarts. Ids that disappear from the schema are kept; delete
  their entities by hand if they are no longer wanted.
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
- **Bad values**: if a numeric sensor receives text, or an enum receives a value
  outside its `options`, the state is `unknown`. This does not raise an error.
- Timestamp sensors accept ISO 8601 strings or epoch seconds. Binary sensors
  accept booleans, numbers and `on/off/true/false/open/closed/...`.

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
  is `{"id", "type", <fields>, "ttl_s"}`. Here `ttl_s` is the remaining lifetime
  in seconds. Errors are `{"ok": false, "error": "..."}`:
  - 400: bad request (see above);
  - 401: missing or wrong token;
  - 403: the entry is disabled, or the IP is banned by Home Assistant;
  - 413: body larger than 64 KB;
  - 503: the entry is not loaded yet.

## Services (actions)

`ha_mmi.send_message`

| field | | |
|---|---|---|
| `text` | required | up to 500 chars |
| `ttl_s` | optional, default 600 | 1 s – 7 days |
| `car_id` / `device_id` | optional | target car(s); default: all cars |

`ha_mmi.send_command`

| field | | |
|---|---|---|
| `type` | required | `[a-z0-9_]{1,32}`; v1 types: `message`, `noop` |
| `data` | optional | object, max 4 KB. Its keys are merged into the command; `id`, `type` and `ttl_s` are reserved |
| `ttl_s`, `car_id`, `device_id` | | as above |

Commands are queued per car and stored on disk. They are sent in every push
response until the car acks them (or reports a result) or they expire. Each car
holds at most 20 commands; when the queue is full, the oldest command is dropped
and a warning is logged.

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

## On-demand SSH tunnel (v1.1)

This reaches the head unit's sshd (127.0.0.1:22 on the MMI) from the home LAN
while the car is on LTE. No router port is opened: everything rides on the
existing HTTPS endpoint.

```
ssh -p 2223 root@<ha-host>  ->  HA listener <tunnel_bind>:<tunnel_port>
    -> WebSocket /api/ha_mmi/tunnel (opened by the car) -> MMI 127.0.0.1:22
```

1. Turn on `switch.audi_a4_ssh_tunnel`.
2. While the switch is on and the tunnel is not up, every push response carries
   `{"id": <new uuid>, "type": "tunnel_open", "ttl_s": 120}`. Each response uses a
   fresh id, so a daemon that de-duplicates ids still retries.
3. The daemon (ignition on, `tunnel_allowed=1`) opens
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
   - Frames are binary, op + channel (2 bytes, big endian) + payload of at most
     16 KB.
5. Teardown:
   - **Switch off**: Home Assistant closes the WebSocket and queues a
     `tunnel_close` command.
   - **`ignition_off` push** and **idle timeout** (no channel data for
     `tunnel_idle_min`, default 10 min): the switch turns off and the WebSocket
     is closed.
   - **Car disconnects or WebSocket error**: the switch stays on, so the next
     push asks for the tunnel again.
   - **Unload or Home Assistant restart**: the tunnel closes and the switch is
     off afterwards.

   In every case the listener stops and all channels are closed.

Flow control:

- **LAN client → car**: a channel reads at most 16 KB from its TCP client, then
  waits until the frame is sent. aiohttp blocks the send while its transmit
  buffer is above 64 KB.
- **Car → LAN client**: data is written to the client, and Home Assistant stops
  reading the WebSocket while that client's buffer is above the asyncio high-water
  mark (64 KB). A client that takes no data for 20 s loses its channel, so one
  stalled client cannot freeze the WebSocket and its heartbeat (30 s ping/pong).

**Event** `ha_mmi_tunnel`. Every action is also logged at INFO level, refusals at
WARNING. Every event carries `car_id`, `config_entry_id` and `action`. The
actions and their extra fields:

| `action` | Extra fields |
|---|---|
| `requested`, `cancelled` | `reason`: `switch`, `ignition_off` or `idle` |
| `connected` | `bind`, `port` |
| `disconnected` | `reason`: `switch`, `ignition_off`, `idle`, `unload`, `replaced`, `car_disconnected` or `websocket_error` |
| `channel_open` | `channel`, `peer` |
| `channel_close` | `channel`, `peer`, `reason`, `bytes_to_car`, `bytes_from_car` |
| `channel_refused` | `peer` |
| `error` | `reason`, e.g. the listen port is busy |

**The listener must be LAN-only.** The default bind `0.0.0.0` listens on every
interface of the Home Assistant host:

- Never forward `tunnel_port` on the router, and never proxy it through the reverse proxy.
- If the host has a public interface, bind to the LAN address instead
  (option `tunnel_bind`) or firewall the port.
- The listener does no authentication of its own. It forwards only to the MMI's
  sshd, which is key-only.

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
  # Only useful while driving: with the ignition off the car does not push,
  # and the message would expire unseen.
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

## Security notes

- Both endpoints (`/api/ha_mmi/push`, `/api/ha_mmi/tunnel`) are public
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
