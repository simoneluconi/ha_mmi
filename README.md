# MMI Bridge: Audi MHI2 head unit → Home Assistant

Get your Audi's trip computer, odometer, range, fuel level, service intervals, ignition, gear,
lights, climate and tyre data into **Home Assistant**, straight from the car's own MMI head unit,
over the MMI's own LTE connection. No OBD dongle, no cloud service, no Audi account.

```
 Audi MHI2 head unit                                   Home Assistant
 DSITracer (built in) ──> hamib daemon ── HTTPS ──>    "MMI Bridge" integration
                                     <── commands ──   sensors, ignition, messages, SSH tunnel
```

- **`hamib`**, a small native daemon on the head unit (QNX), reads Audi's built-in diagnostic
  tracer (DSITracer), maps the values to sensors and pushes changes to Home Assistant over HTTPS.
  It never keeps the head unit awake: one last update at ignition off, then only small, rarer
  reports while the MMI happens to run with the ignition off (e.g. after an unlock), and
  silence once it is off (or right away, with `awake_reporting=0`).
- **`ha_mmi`**, a Home Assistant custom integration (HACS compatible), receives the pushes,
  creates the entities, and can send messages and open an on-demand SSH tunnel to the car. While
  the ignition is on, commands reach the car in about 1–2 s.
- An **HMI module** for the MMI's own screens (firmware K3346): a **"Home Assistant" page** in
  the Car menu (*Servicing & checks*) with the live connection status and switches, **pop-ups**
  for messages from Home Assistant, and the car's **GPS position**, **AdBlue** data and
  **engine running** state for Home Assistant ([docs/HMI_MODULE.md](docs/HMI_MODULE.md)).
- An **SD-card installer** for the M.I.B. green menu: installs, updates, checks and removes
  everything **without an Ethernet adapter and without SSH**.

> **Status: experimental.** Tested on **one car**: an Audi A4 B9 with an MHI2 head unit
> (Harman, Nvidia Tegra, QNX 6.5), firmware **MHI2_ER_AUG22_K3346**. Other MHI2 firmware trains,
> other models and other equipment levels are untested. The installer patches files on your head
> unit (with backups and a full uninstall). Use at your own risk.

## Screenshots

A Home Assistant dashboard built only from the entities this integration creates (the YAML is
in [docs/HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md#example-dashboard)). Real data from the test
car, with an evening drive between about 22:00 and 22:30.

**Overview:** ignition, last push, odometer, range, fuel level, drive select, gear, lights,
climate, service intervals (this car is overdue for its oil change), gearbox oil temperature,
trip computer and the SSH tunnel switch.

![Dashboard overview](docs/images/dashboard_overview.png)

**History:** fuel level and range, gearbox oil warming up during the drive, the trip distance
counting up, and the ignition, lights and climate timeline.

![Dashboard history graphs](docs/images/dashboard_history.png)

**Device page** of the car in Home Assistant (*Settings → Devices & services → MMI Bridge*):

![Home Assistant device page](docs/images/device_page.png)

**In the car:** the HMI module's "Home Assistant" page and its pop-ups are described in
[docs/HMI_MODULE.md](docs/HMI_MODULE.md#what-you-see-in-the-car). No photo of the in-car screens
is in the repository yet.

## Quick start

You need: an MHI2 head unit with **M.I.B.** and its green menu, a data SIM in the MMI, and a Home
Assistant reachable from the internet over **HTTPS with a Let's Encrypt certificate**.

1. **Home Assistant:** install the integration (HACS → Custom repositories → this repository,
   category *Integration*; or copy `custom_components/ha_mmi/`), restart, then *Settings →
   Devices & services → Add integration → MMI Bridge*. Copy the **car token** it shows.
2. **SD card:** unzip `sd_installer.zip` (from the releases) to the root of your M.I.B. card,
   copy `hamib/hamib.conf.example` to `hamib/hamib.conf` and fill in `push_url`, `car_token`,
   `car_id`.
3. **Car:** ignition on, card in, green menu → *M.I.B. → Advanced Settings → Run individual
   script* (older M.I.B.) or *M.I.B. → Run Custom Script* (newer M.I.B.). Wait for **ALL OK**.
4. **Restart the MMI** (push both rocker switches up and press the rotary knob, holding them until
   the screen goes black). After about a minute the sensors appear in
   Home Assistant, and (on K3346) *MENU → Car → Servicing & checks* ends with a **Home
   Assistant** row.

Uninstall: write `uninstall` in `ha_mmi/action.txt` on the card and run the script again.

**Read the full guide before you start: [docs/INSTALL.md](docs/INSTALL.md).**

## Documentation

| | |
|---|---|
| [INSTALL.md](docs/INSTALL.md) | prerequisites, Home Assistant setup, SD card, running the installer, verifying, updating, uninstalling |
| [HMI_MODULE.md](docs/HMI_MODULE.md) | the in-car "Home Assistant" page, pop-ups, switches, rollback |
| [SENSORS.md](docs/SENSORS.md) | every sensor with its source and confidence, and what is not available |
| [HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) | tracer, daemon, protocol, power rules, data use |
| [HOME_ASSISTANT.md](docs/HOME_ASSISTANT.md) | the integration: entities, services, events, SSH tunnel, automations |
| [SECURITY.md](docs/SECURITY.md) | token, TLS without a clock, tunnel listener, M.I.B. SSH, tracer ports |
| [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | status file, logs, common problems, the battery popup |
| [EXTRAS.md](docs/EXTRAS.md) | optional: USB Ethernet adapter, diagnosis, SSH hardening |
| [PROTOCOL.md](docs/PROTOCOL.md) | the push / command / control socket / tunnel protocol |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | building, tests, decoder tools, adding sensors, releases |
| [research/](docs/research/README.md) | research notes on the head unit: DSI fields, power, network, security, USB Ethernet |
| [daemon/README.md](daemon/README.md) | the daemon in detail: every option, behaviour, tests |

## Repository layout

```
custom_components/ha_mmi/   Home Assistant integration (HACS)
daemon/                     hamib: C sources, vendored mbedTLS, tests, build scripts
hmi_module/                 the HMI module (Java): sources, stub-based check, build, linkage audit
sd_installer/               M.I.B. SD card: launchers, installer scripts, make_sd.sh/.ps1, sandbox tests
tools/                      DSITracer decoder tools, SENSORS.md generator
docs/                       documentation and research notes
tests/, tests_standalone/   integration tests
```

Release artifacts (`hamib` binary, `HamibMenu.jar`, `sd_installer.zip`) are built into `dist/`
and attached to GitHub releases; they are not committed.

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). Third-party components (Mbed TLS, Apache-2.0) and
notices: [THIRD_PARTY.md](THIRD_PARTY.md). Not affiliated with AUDI AG.
