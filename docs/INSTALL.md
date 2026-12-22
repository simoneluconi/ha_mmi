# Installing the MMI Bridge

This guide takes you from nothing to car data in Home Assistant. You need no Ethernet adapter
and no SSH: the head unit side is installed from an SD card through the M.I.B. green menu.

> **Status: experimental.** Tested on one car only: an Audi A4 B9 with an MHI2 head unit
> (Harman, Nvidia Tegra), firmware **MHI2_ER_AUG22_K3346**. Other MHI2 firmware trains and other
> cars are untested. You patch files of your car's head unit at your own risk. Every change is
> backed up and can be undone (see [Uninstall](#uninstall)), but read the whole guide first.

Contents:
1. [Prerequisites](#1-prerequisites)
2. [Home Assistant side](#2-home-assistant-side)
3. [Prepare the SD card](#3-prepare-the-sd-card)
4. [Run the installer in the car](#4-run-the-installer-in-the-car)
5. [Verify](#5-verify)
6. [Everyday use, updates, switching it off](#6-everyday-use-updates-switching-it-off)
7. [Uninstall](#uninstall)

What gets changed on the head unit (all of it is undone by `uninstall`):

| where | change | backup |
|---|---|---|
| `/mnt/ota/app/hamib/` | new folder: `hamib` (daemon), `start.sh`, `ha_sensors.map`, `hamib.conf` (mode 600) | (new files) |
| `/mnt/app/eso/hmi/lsd/dsitracer_activated` | new empty file: switches Audi's built-in DSITracer on | (new file) |
| `/mnt/app/eso/hmi/lsd/traceConfig.properties` | patched in place: `use.appender=telnet` (stock value: `client`) and 13 `...=full` lines uncommented | `traceConfig.properties.orig` |
| `/mnt/app/eso/hmi/lsd/lsd.sh` | one line added near the top: starts `/mnt/ota/app/hamib/start.sh` in the background at every HMI start | `lsd.sh.pre_hamib` |
| `/mnt/app/eso/hmi/lsd/jars/HamibMenu.jar` | firmware K3346 only: the [HMI module](HMI_MODULE.md) (the "Home Assistant" page in the Car menu, pop-ups, GPS position, AdBlue data); `uninstall` moves it to `jars_off/` | a replaced older jar: `jars_off/HamibMenu.jar.prev` |
| `/mnt/ota/app/hamib/hmi.conf` | the module's switches, `mode=on` and `row_style=submenu`; written only if it does not exist | (new file) |

How it all works: [HOW_IT_WORKS.md](HOW_IT_WORKS.md). Security notes: [SECURITY.md](SECURITY.md).

---

## 1. Prerequisites

**Car / head unit**
- An Audi with an **MHI2** head unit (Harman, Nvidia Tegra, QNX 6.5), as in the A4/A5 B9,
  Q5 FY, Q7 4M and others of that generation. Only firmware K3346 in an A4 B9 has been tested.
  The [HMI module](HMI_MODULE.md) is built for K3346 only: on other firmware the installer
  leaves it out, and the bridge works without the in-car page, the GPS position and the AdBlue
  sensors.
- **M.I.B. (More Incredible Bash)** installed on the head unit, with its **green engineering
  menu (GEM)** entries working, and the M.I.B. **SD card** that goes with it. If you have never
  used M.I.B., set it up first by following its own documentation; this guide assumes you can
  open the green menu and see the M.I.B. entries.
- A **data connection in the car on the MMI itself**: the MMI's own LTE module with a working
  data SIM in the MMI's SIM card slot. (The daemon uses whatever internet connection the MMI has.
  Only LTE was tested.) The connection comes up about 45 s after the MMI starts.

**Home Assistant**
- A Home Assistant installation (2026.x) that is reachable **from the internet over HTTPS**,
  with a **valid certificate from Let's Encrypt** (the daemon trusts the ISRG roots that
  Let's Encrypt uses; another CA works only with the `ca_file` option). For example
  `https://ha.example.com`, usually behind a reverse proxy (nginx, SWAG, Caddy, Traefik, ...)
  or Nabu Casa / a tunnel that ends in a Let's Encrypt certificate.
- Optional: HACS, to install and update the integration.

**On your PC**
- A way to unzip a file onto the SD card. Nothing else.

---

## 2. Home Assistant side

Do this first: it gives you the token the car needs.

1. **Install the integration.**
   - *HACS*: HACS → ⋮ (top right) → *Custom repositories* → add this repository's URL with
     the category *Integration* → find **MMI Bridge** → *Download*.
   - *By hand*: copy the folder `custom_components/ha_mmi/` of this repository to
     `/config/custom_components/ha_mmi/` on your Home Assistant host.
2. **Restart Home Assistant.**
3. **Settings → Devices & services → Add integration → "MMI Bridge".**
   - *Name*: how the car is called in Home Assistant (default `Audi A4`; entity ids derive from
     it, e.g. `sensor.audi_a4_odometer`).
   - *Car ID*: keep `a4b9` unless you have several cars (lowercase letters, digits, `-`, `_`).
     It must match `car_id` in the car's `hamib.conf`.
4. The next screen shows the **car token** and the **push URL**. Copy both somewhere safe
   (you can show them again later: the integration's *Configure* button). Press *Submit*.
5. **Reverse proxy.** The car calls `https://<your-ha>/api/ha_mmi/push` and, for the optional
   SSH tunnel, `wss://<your-ha>/api/ha_mmi/tunnel`. Both are under `/api/`, so a proxy that
   already serves Home Assistant (including its `/api/websocket`) needs no change. In
   `configuration.yaml`, `http:` must trust the proxy (`use_x_forwarded_for: true` and
   `trusted_proxies: [...]`), otherwise a wrong token from the car could get your proxy's IP
   banned.
6. **Optional test from a PC** (replace the token and the address; a *wrong* token counts as a
   failed login in Home Assistant):

   ```sh
   curl -i -H "Authorization: Bearer YOUR_CAR_TOKEN" -H "Content-Type: application/json" \
        -d '{"v":1,"car_id":"a4b9","seq":1,"boot":0,"uptime_s":0,"event":"update","sensors":{}}' \
        https://ha.example.com/api/ha_mmi/push
   ```

   Expected: `HTTP/1.1 200` and `{"ok": true, "interval_s": 30, "commands": []}`.

Everything the integration offers (entities, services, events, tunnel options):
[HOME_ASSISTANT.md](HOME_ASSISTANT.md).

---

## 3. Prepare the SD card

1. Get **`sd_installer.zip`**: from the release page of this repository, or build it yourself
   ([DEVELOPMENT.md](DEVELOPMENT.md#building-the-sd-card-folder)).
2. **Back up the card**, at least any `mod/command.sh` and `mod/custom.sh` already on it: the
   zip contains its own versions of these two files.
3. **Unzip to the root of the M.I.B. SD card.** The card then contains, next to the M.I.B. files:

   ```
   README.txt
   mod/command.sh            launcher (M.I.B. "Run individual script")
   mod/custom.sh             the same launcher (M.I.B. "Run Custom Script")
   ha_mmi/action.txt         what to do: install (default), uninstall, status, ...
   ha_mmi/usb_eth_ids.txt    only for the optional USB Ethernet extra
   ha_mmi/scripts/           main.sh, lib.sh, extras.sh
   hamib/hamib               the daemon (QNX ARM binary)
   hamib/HamibMenu.jar       the HMI module (installed on firmware K3346 only)
   hamib/ha_sensors.map      which car values become which sensors
   hamib/start.sh            boot starter
   hamib/hamib.conf.example  configuration template
   ```

4. **Create `hamib/hamib.conf`**: copy `hamib/hamib.conf.example` to `hamib/hamib.conf` on the
   card and edit three lines (any text editor; Windows line endings are fine):

   ```
   push_url=https://ha.example.com/api/ha_mmi/push    <- your address, keep /api/ha_mmi/push
   car_token=PASTE_THE_TOKEN_FROM_THE_HA_MMI_CONFIG_FLOW  <- the token from step 2.4
   car_id=a4b9                                         <- the Car ID from step 2.3
   ```

   The installer refuses to run with the example values.
5. Check that `ha_mmi/action.txt` starts with the word `install`. To install the bridge
   without the HMI module, add a line `hmi_module=no` to that file
   ([HMI_MODULE.md](HMI_MODULE.md#installing)).
6. Eject the card safely.

`hamib.conf` contains your car token. After a successful install you can delete it from the
card (the unit keeps its own copy); keep it if you want to re-run `install` later.

---

## 4. Run the installer in the car

1. **Ignition on** and wait until the MMI has fully started. For anything longer than a few
   minutes run the engine, or connect a battery charger correctly (see
   [TROUBLESHOOTING.md](TROUBLESHOOTING.md#battery-low-popup-during-long-sessions)).
2. Insert the SD card in the slot M.I.B. uses.
3. Open the **green engineering menu**, then the **M.I.B.** entry, and run the script:
   - **older M.I.B. versions:** *M.I.B. → Advanced Settings → Run individual script*
     (runs `<card>/mod/command.sh`);
   - **newer M.I.B. versions:** *M.I.B. → Run Custom Script* (runs `<card>/mod/custom.sh`).

   Both files are identical launchers, so either menu works.
4. Watch the console. A normal first install prints:

   ```
   ha_mmi 0.2.0: install (log: ha_mmi/log.txt)
   1/5 checking unit and card
   2/5 daemon files -> /mnt/ota/app/hamib
      hamib 0.3.8
   3/5 DSITracer (traceConfig.properties, patched in place)
      created dsitracer_activated
      backup: traceConfig.properties.orig
      14 line(s) changed: use.appender=telnet, =full interfaces on
   4/5 autostart line in lsd.sh
      backup: lsd.sh.pre_hamib
      added at line 7
   5/5 HMI module (Home Assistant menu in the car)
      installed: jars/HamibMenu.jar (cksum 2386373678 149385)
      hmi.conf written: mode=on row_style=submenu
   ALL OK. Now restart the MMI: both rocker switches up + press the rotary knob.
   ```

   On a firmware other than K3346, step 5 says `skipped: this firmware is not K3346 ...` and
   the rest is the same.

   The last line is always either **`ALL OK...`** or **`FAILED: <reason>`**. On a failure
   nothing is left half-written: every file is either changed and verified, or untouched. Fix
   the reason (it is usually the config on the card) and run the script again: every step can
   be repeated safely.
5. **Restart the MMI: push both rocker switches (left and right of the control panel) up and
   press the rotary knob at the same time**, holding them until the screen goes black and the
   MMI reboots.

The full log of every run is on the card in `ha_mmi/log.txt` (with copies of the files as they
were before each change in `ha_mmi/backup/`).

---

## 5. Verify

1. After the restart, wait about a minute (the LTE data connection needs ~45 s after boot).
2. In Home Assistant: *Settings → Devices & services → MMI Bridge* → the car's device. You
   should see the sensors appear and `sensor.<car>_last_seen` update; `binary_sensor.<car>_ignition`
   is on. Not every sensor has a value at once: some only arrive when the car sends them
   (see [SENSORS.md](SENSORS.md)).
3. Switch the ignition off: within 10 s the car sends one last update (ignition off), then
   stays silent until the next drive.
4. In the car (K3346): *MENU → Car → Servicing & checks* (Italian: *Auto → Servizio e
   controllo*) ends with a **Home Assistant** row that opens the module's page with the live
   status ([HMI_MODULE.md](HMI_MODULE.md#what-you-see-in-the-car)).

If nothing arrives, run the **status** action:

1. Put `status` as the first word of `ha_mmi/action.txt` on the card.
2. Run the script from the green menu again (ignition on, MMI running for a minute).
3. The console shows `installed: yes, running: yes, state: ok` when all is well. The file
   `ha_mmi/status.txt` on the card has the details: installed files, the autostart line, the
   tracer settings, the HMI module (installed, `cksum`, `hmi.conf`, the first line of its log
   and its last 40 lines, positions hidden), the daemon's status file `/tmp/hamib_status`, the
   last 80 log lines of `/tmp/hamib.log` and the network state. The car token is never written
   there. The console also prints a `hmi module: ...` line and, when the module has run since
   the MMI start, `hmi log: start, hmi 0.9 (K3346), mode on ...`.

The **check** action sends one test push to Home Assistant from the car and writes the answer
to `ha_mmi/check.txt`. Then see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

---

## 6. Everyday use, updates, switching it off

- **Nothing to do day to day.** The daemon starts with every MMI start, sends changes while the
  ignition is on (a small HTTPS request every few seconds to minutes), sends one final update at
  ignition off and then does nothing until the ignition is on again. It never keeps the MMI
  awake ([HOW_IT_WORKS.md](HOW_IT_WORKS.md#power-rules)).
- **Update to a new release:** unzip the new `sd_installer.zip` over the card (your
  `hamib/hamib.conf` stays, the zip does not contain one), keep `install` in `action.txt`, run
  the script, restart the MMI. Only changed files are replaced.
- **Switch it off without uninstalling:**
  - `disable` action: stops the daemon and creates `/mnt/ota/app/hamib/off`, so it does not
    start with the MMI; `enable` removes that file again;
  - or put an empty file named `hamib_off` in the root of an SD card or USB stick: while it is
    inserted at MMI start, the daemon does not start (handy for a quick test);
  - in Home Assistant you can also disable the integration entry: the car then gets 403 and
    backs off.
- **Switch the HMI module off without uninstalling:** `hmi_off` action (the stock Car menu
  from the next MMI start, the jar stays); `hmi_on` turns it on again. More switches:
  [HMI_MODULE.md](HMI_MODULE.md#switches).
- **After an MMI firmware update** (or an M.I.B. operation that rewrites `/mnt/app`), the
  `lsd.sh` line, the tracer settings and the HMI module may be gone: run `install` again (it
  repairs exactly what is missing, and installs the module only on K3346). Before a firmware
  update it is cleanest to run `uninstall` first.

### Optional extras

The same SD card can also enable a USB Ethernet adapter, write a USB/network diagnosis, and
make the M.I.B. SSH server key-only. See [EXTRAS.md](EXTRAS.md). They are independent of the
bridge.

---

## Uninstall

1. Put `uninstall` as the first word of `ha_mmi/action.txt`.
2. Run the script from the green menu (same menu entry as for the install).
3. The console shows:

   ```
   1/5 stopping hamib
   2/5 removing the lsd.sh line
      removed (1 line)
   3/5 DSITracer back to the original
      traceConfig.properties restored from .orig
      dsitracer_activated removed
   4/5 HMI module out of the HMI's jars/ folder
      HamibMenu.jar moved to jars_off/ (stock Car menu from the next MMI start)
   5/5 removing /mnt/ota/app/hamib (with hmi.conf)
      removed
   ALL OK. Now restart the MMI: both rocker switches up + press the rotary knob.
   ```

4. Restart the MMI (both rocker switches up and the rotary knob pressed, until the screen goes
   black).
5. In Home Assistant, delete the *MMI Bridge* entry (and the integration, if you like).

What `uninstall` does exactly:
- removes the `lsd.sh` line (only that line; if `lsd.sh` then equals `lsd.sh.pre_hamib`, the
  backup is deleted, otherwise it is kept because something else changed `lsd.sh` meanwhile);
- puts `traceConfig.properties.orig` back (or, on a unit set up by hand without a backup,
  re-comments the 13 lines and sets `use.appender=client` again);
- deletes `dsitracer_activated`, unless it already existed before the first install;
- moves `jars/HamibMenu.jar` to `/mnt/app/eso/hmi/lsd/jars_off/`, outside the HMI's class
  path (the stock Car menu is back after the restart; the folder can be deleted by hand);
- deletes `/mnt/ota/app/hamib` with its configuration and state, `hmi.conf` included.

Running `uninstall` on a unit where nothing is installed changes nothing and ends with `ALL OK`.
