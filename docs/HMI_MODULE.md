# The HMI module: Home Assistant in the car's own menu

The HMI module (`HamibMenu.jar`, version 1.0) is the part of the bridge that lives inside the
MMI's own user interface. It adds a **"Home Assistant" page** to the Car menu, shows **messages
from Home Assistant as pop-ups**, and gives the daemon the car's **GPS position**, the
**AdBlue** data and whether the **engine is running**, which the stock HMI does not provide. The SD installer installs it with the
daemon on firmware **K3346**; on any other firmware it skips it and the rest of the bridge works
without it.

How it works inside, its files and how to build it: [hmi_module/README.md](../hmi_module/README.md).

> **Firmware K3346 only** (MHI2_ER_AUG22_K3346, tested in one Audi A4 B9). The module replaces
> one class of the HMI; it checks the firmware itself at every start and the installer checks it
> too. Read [Rollback](#rollback) before installing.

## What you see in the car

**Where:** at the end of the *Servicing & checks* list of the Car menu, a row **Home Assistant**
with the sub-menu arrow.

| HMI language | path |
|---|---|
| English | *MENU → Car → Servicing & checks → Home Assistant* |
| Italian | *MENU → Auto → Servizio e controllo → Home Assistant* |

(The menu names are the car's own; the exact English wording can differ slightly between
language packs.) Pressing it opens the page **Home Assistant**; BACK returns to the list. The
rotary knob moves the usual red frame over the rows.

**Which stock page it borrows:** the MMI shows only pages that its own state machine knows, so
the module borrows the page of a function this car does not have and fills it with its own
rows. From 1.0 that is the **timer 2 page of the parking heater** (screen 600140): the car has
no fuel-fired parking heater, so the MMI never opens that page by itself, whatever the coding;
BACK from it returns to *Servicing & checks* like from any sub-page. Up to 0.9 it was the
**AdBlue page** (screen 600068), which a coding change could make reachable from the stock
AdBlue row, because the car does have AdBlue. `host=adblue` in `hmi.conf` brings the 0.9 page
back. The evidence for the choice is in
[hmi_module/README.md](../hmi_module/README.md#host-page).

The page, top to bottom (the module's own texts are English on an English HMI, Italian
otherwise):

| row (English / Italian) | what it shows or does |
|---|---|
| **Active** / *Attivo* (checkbox) | the daemon on or off (`enabled` in its `settings.conf`, like `hamib enable/disable`); off = no pushes, no position, no extra data |
| State / *Stato* | `Online`, `offline (network): ...`, `disabled`, `access error (token): ...`, `error: ...`, `daemon not running` |
| Last push / *Ultimo invio* | how long ago Home Assistant last accepted data |
| Connection / *Connessione* | the HTTPS connection to Home Assistant (`HA open`) and the link to the car data (`car data connected`) |
| Ignition / *Quadro* | on, off or not known yet |
| SSH tunnel / *Tunnel SSH* | open, opening, closed (or not allowed) |
| Version / *Versione* | daemon and module versions |
| **Send location** / *Invia posizione* (checkbox) | send the GPS position to Home Assistant (`send_location`) |
| **Show pop-ups** / *Mostra popup* (checkbox) | messages from Home Assistant as pop-ups (`show_popups`) |
| **Allow SSH tunnel** / *Tunnel SSH consentito* (checkbox) | allow the on-demand SSH tunnel (`tunnel_allowed`) |
| Message / *Messaggio* | the three newest messages from Home Assistant, newest first, with their age; `Messages: none` when there are none |
| Location / *Posizione* | whether the module receives a position (`fix, update 3 s ago`, `no fix`, `waiting for navigation`, `paused (ignition off)`, `not sent (option off)`, ...) |

The status rows update every 2 s while the page is open. The checkboxes act at once: the daemon
reads `settings.conf` within about a second.

**Pop-ups:** when Home Assistant sends a message (`ha_mmi.send_message`, see
[HOME_ASSISTANT.md](HOME_ASSISTANT.md)), a stock pop-up shows `HA: <text>` within a couple of
seconds of the car receiving it. It closes by itself after 10 s, or with BACK, OK (pressing the
rotary knob) or by turning the knob. At most one pop-up every 5 s: messages that arrive together
show as the newest with `(+N)`. No pop-up with *Show pop-ups* off, with the ignition off, or for
messages that were already there when the MMI started. More important pop-ups of the car (and
screens that allow none) take precedence. Characters the MMI font lacks (most emoji) show as
boxes.

**What you do not see:** with the ignition on, the module subscribes to the navigation position
(no map needs to be open) and to the AdBlue data, samples the engine speed for a moment every
few seconds, and hands all of it to the daemon through files in `/tmp`. In Home Assistant they
become the `device_tracker`, the `adblue_*` sensors and the `engine_running` binary sensor
([SENSORS.md](SENSORS.md)). A start or stop of the engine reaches Home Assistant a few seconds
later (about 1 to 8 s with the default `engine_period=4`); no engine speed is published.

No photo of the in-car page is included in this repository yet.

## Installing

The module is part of the normal `install` ([INSTALL.md](INSTALL.md)): step **5/5** of the
installer copies `hamib/HamibMenu.jar` from the card to `/mnt/app/eso/hmi/lsd/jars/` when
`/ifs/lsd.jxe` has the K3346 size (58131096 bytes), and writes `/mnt/ota/app/hamib/hmi.conf`
with `mode=on` and `row_style=submenu` if that file does not exist yet (an existing one is never
changed). A previous jar is kept as `jars_off/HamibMenu.jar.prev` and in `ha_mmi/backup/` on the
card. The page appears after the MMI restart.

The console then shows one of:

```
5/5 HMI module (Home Assistant menu in the car)
   installed: jars/HamibMenu.jar (cksum 2761691080 152228)
   hmi.conf written: mode=on row_style=submenu
```

```
5/5 HMI module (Home Assistant menu in the car)
   skipped: this firmware is not K3346, the only one the module is built for
   (/ifs/lsd.jxe: 58125000 bytes, expected 58131096); the bridge works without it
```

**Installing without the module:** add a line `hmi_module=no` to `ha_mmi/action.txt` on the
card (anywhere; the action is still the first word that is not an option):

```
install
hmi_module=no
```

`install` then skips step 5 and leaves an earlier module as it is. Removing
`hamib/HamibMenu.jar` from the card has the same effect.

**Check:** the `status` action prints, for example,

```
hmi module: yes (cksum 2761691080 152228), firmware K3346: yes, hmi.conf: mode=on row_style=submenu
hmi log: start, hmi 1.0 (K3346), mode on (hmi.conf), target_screen 600003, ...
```

The second line is the first line of the module's log since the MMI start: it says what the
module decided (`mode on`, or `mode off (...)` with the reason). No such line means the module
has not run since the MMI started (not installed, or the MMI not restarted yet).
`ha_mmi/status.txt` has the details and the last 40 lines of the module's log (positions
hidden).

## Switches

| how | effect | when it applies |
|---|---|---|
| the page's checkboxes | daemon on/off, position, pop-ups, SSH tunnel | at once |
| `hmi_off` action (SD card) | stock Car menu, the module does nothing; the jar stays installed | next MMI start |
| `hmi_on` action (SD card) | undoes `hmi_off` (and writes the default `hmi.conf` if there is none) | next MMI start |
| empty file `hamib_hmi_off` in the root of an SD card or USB stick | stock Car menu while it is inserted at the MMI start (only if the medium is mounted in time; prefer `hmi_off`) | next MMI start |
| `hmi.conf` (SSH) | single features: `popups=off`, `gps=off`, `extra=off`, `engine=off` (no engine sampling, no `engine_running`), `engine_period=<2..60>` (seconds between two engine samples, default 4), `cursor=off`, `host=adblue` (the page on the AdBlue page, as up to 0.9; default `host=auto` = the parking-heater timer page), `row_style=checkbox` (a single checkbox row instead of the page), `mode=off` | next MMI start |
| `uninstall` action | removes the bridge and moves the jar out of the HMI's class path | next MMI start |

All `hmi.conf` keys: [hmi_module/README.md](../hmi_module/README.md#switches).

With `host=adblue` the page reuses the stock transition of the *Clean Diesel (AdBlue)* row of
*Servicing & checks*: on a car whose coding shows that row, it would open the Home Assistant page
too. The default host (the parking-heater timer page) has no such row on a car without a
parking heater. On a car that has a parking heater, use `row_style=checkbox`.

## Rollback

From the lightest to the complete one:

1. **Stock Car menu, module still installed:** run the `hmi_off` action from the SD card.
2. **Remove the module and the bridge:** run the `uninstall` action. It moves the jar to
   `/mnt/app/eso/hmi/lsd/jars_off/` (outside the HMI's class path) and deletes
   `/mnt/ota/app/hamib` with `hmi.conf`.
3. **By SSH**, the module alone:

   ```sh
   mount -uw /mnt/app
   mkdir -p /mnt/app/eso/hmi/lsd/jars_off
   mv /mnt/app/eso/hmi/lsd/jars/HamibMenu.jar /mnt/app/eso/hmi/lsd/jars_off/
   mount -ur /mnt/app
   ```

After each of them, **restart the MMI: push both rocker switches up and press the rotary knob**
at the same time, holding them until the screen goes black. The stock Car menu is back after
the restart.

**If the MMI screen does not come up** after installing the module: the green menu is part of
the HMI, so the SD card cannot help. Restart the MMI once more; then use SSH (the M.I.B. SSH
server does not need the HMI; [EXTRAS.md](EXTRAS.md) covers a USB Ethernet adapter) and step 3.
A firmware update from SD rewrites `/mnt/app` and removes the jar as well. Details in
[TROUBLESHOOTING.md](TROUBLESHOOTING.md#the-hmi-module).

## Firmware updates

A firmware update usually rewrites `/mnt/app`, the module included. Run `install` again
afterwards: it puts the module back on K3346 and skips it on any other firmware. If a jar is
still there on another firmware, the module keeps the stock menu by itself (firmware guard) and
`install` says so; `uninstall` removes it.

## What it does and does not do

It reads car data the HMI already receives (DSI notifications), shows texts and pop-ups in the
MMI, and writes the daemon's `settings.conf` (only the four keys behind its checkboxes) and
three files in `/tmp`. It sends no command to the car, opens no network connection, and never
keeps the MMI awake: its subscriptions exist only with the ignition on. Details:
[SECURITY.md](SECURITY.md#the-hmi-module).
