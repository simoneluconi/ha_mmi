# HMI module (`HamibMenu.jar`)

A small Java module for the MHI2 head unit's HMI, **for firmware K3346 only**, that brings the
bridge into the car's own screens and gives the daemon two data sources the stock HMI does not
provide. It is version **1.0**. The SD installer installs it together with the daemon
([docs/INSTALL.md](../docs/INSTALL.md)); the user guide is
[docs/HMI_MODULE.md](../docs/HMI_MODULE.md). This file explains how it works, its switches and
files, and how to build and check it.

What it does:

- **"Home Assistant" submenu** at the end of *MENU → Car → Servicing & checks* (Italian HMI:
  *MENU → Auto → Servizio e controllo*). The page has an *Active* checkbox (`enabled` in the
  daemon's `settings.conf`), live status rows from `/tmp/hamib_status` (state, last push,
  connection, ignition, SSH tunnel, versions), the option checkboxes *Send location*, *Show
  pop-ups* and *Allow SSH tunnel*, the three newest messages from Home Assistant and a position
  row. Texts follow the HMI language (English for an English HMI, Italian otherwise). The page
  has the stock red focus cursor.
- **Pop-ups**: a new message from Home Assistant (`ha_mmi.send_message`) appears as a stock
  partial pop-up `HA: <text>`, which closes by itself after 10 s or with BACK, OK or a turn of
  the rotary knob. Only messages that arrive while the HMI runs, at most one pop-up per 5 s
  (several together: the newest with "(+N)"), only with *Show pop-ups* on and the ignition on.
- **GPS position**: with the ignition on, the daemon enabled and *Send location* on, it
  subscribes to the navigation position (`DSINavigation` attribute 28, `SoPosPosition`; no map
  needs to be open) and writes `/tmp/hamib_location`, which the daemon sends to Home Assistant
  as `location`.
- **Extra data**: with the ignition on and the daemon enabled, it subscribes to a few DSI
  attributes the stock HMI does not ask for on every car (`DSICarVehicleStates` 11/18/13/12,
  `DSICarEco` 1/3/12/8, `DSICarAuxHeaterCooler` 1, `DSICarKombi` 4: AdBlue, start/stop,
  efficiency-program consumption and their view options) and writes `/tmp/hamib_extra`, from
  which the daemon publishes the `adblue_*` sensors ([daemon/README.md](../daemon/README.md#adblue-extra-file)).
- **Engine running** (0.9): with the extra subscriptions on, it samples the engine speed in
  short windows and writes `engine_running=0|1|-1` to the same file, from which the daemon
  publishes the `engine_running` binary sensor; see [Engine sampler](#engine-sampler).

The module sends nothing to the car: it only reads (DSI notifications) and shows things on the
screen. See [What it never does](#what-it-never-does).

## How it hooks in

- The HMI (`lsd`, a J9 Java VM) is started by `/mnt/app/eso/hmi/lsd/lsd.sh`. Its boot class path
  is every `*.jar` / `*.zip` that `find /mnt/app/eso/hmi/lsd/jars/` lists, then `/ifs/lsd.jxe`
  (the firmware's own classes). A class in a jar there is loaded instead of the one with the
  same name in `lsd.jxe`. Nothing else is needed: no HMI configuration file
  (`bundles.properties`, `hmi_startup.json`, `lsd.sh`) is changed for the module.
- `HamibMenu.jar` holds **one** class with a stock name, `de.audi.tghu.car.hmi.Activator` (the
  HMI bundle of the Car menu), and the module's own classes in `local.hamib.hmi`. The
  Activator is the stock K3346 one rewritten member for member, flag for flag
  (`tools/linkage_audit.py` checks that every member of the stock class is still there), with
  one change: it asks `HaCarUi` for the model bank and the screen factory, and falls back to
  the stock `CarModelBank` / `CarScreenFactory` on any `Throwable`.
- The module's factory subclasses the stock `CarScreenFactory`:
  - screen **600003** (*Servicing & checks*): one submenu row "Home Assistant" is added after
    the last stock row. It fires a stock state-machine event of a function the car does not
    have, so that the state machine opens that function's page: the **host** of the module's
    page (`host` in `hmi.conf`, see [Host page](#host-page));
  - the host's screen, by default **600140** (the timer 2 page of the parking heater): the
    stock screen is built as usual, then its own row and widgets are replaced by the module's
    rows, its title becomes "Home Assistant" and its breadcrumb the one of the *Servicing &
    checks* pages. BACK works as on every sub-page (the stock state machine);
  - partial pop-up **600298** (a stock hint of the auxiliary A/C of hybrid cars, never shown on
    other cars): its label shows the module's text, it hides after 10 s instead of 3 s, BACK,
    OK and the knob hide it, it never brings up a fallback screen;
  - **every other screen and pop-up id**: the stock object, unchanged (with the default host
    also the AdBlue page 600068).

  New are only rows, models (ids 602900–602932) and texts (ids 609500–609540), none of which
  the K3346 firmware uses. No state, transition or event is added to the HMI's state machine.
- **Threads**: on the HMI thread the module only builds its rows and pages when the HMI asks
  for a screen, and runs short jobs (set a text or a checkbox, show a pop-up) when something
  changed. All file reads and writes, the log included, happen on its own thread `HamibHmi`.
  The status and messages are re-read every 2 s **only while the page is on screen**. The DSI
  listener methods only copy numbers into fields (`check.sh` scans their bytecode: no I/O, no
  allocation, no other call).
- **Failure**: every hook catches every `Throwable` and leaves the stock screen, pop-up or
  bank in place, with a line in the log.

## Host page

A screen appears only when a state of the Car state machine (`de.audi.tghu.car.sm.CarSMM`, a
separate bundle with generated tables) shows it, so the module's page needs a stock state and
screen it can borrow. The host must be a page that this car can never show by itself: else that
function's stock entry would open the module's page. `host` in `hmi.conf` chooses it:

| `host` | event (fired in state 600004) | state | screen | stock page |
|---|---|---|---|---|
| `auto` (default), `auxheat` | 600153 `RD_CAR_AUXHEAT_PROGRAM_TIMER2` | 600166 | 600140 | timer 2 of the parking heater (`CarScreenBag2.cAROPTAUXHEATTIMER2MAIN`) |
| `adblue` (0.4 to 0.9) | 600019 `CAR_SERVICE_MAIN_ADBLUE` | 600044 | 600068 | AdBlue (`CarScreenBag4.cARSERVICECLEANDIESEL`) |

Why the parking heater (read with `javap -c` from the K3346 classes; the details are in the
project notes):

- **The function is absent**: the car (a diesel A4 B9) has no fuel-fired parking heater, only
  an electric auxiliary heater. The car has AdBlue, so with `adblue` a coding change (the AdBlue
  display) would make the stock AdBlue row open the module's page; with `auxheat` no coding of
  this car makes the parking-heater timer reachable without the heater.
- **Only one stock way in**: event 600153 is set only on one row of the Car options drawer
  (600042, timer 2 of the parking heater). That row shows only in the parking-heater contexts and
  only when the parking-heater menu entry is available (the visibility condition reads the same
  model as the parking-heater row of the Car menu). Screen 600140 is shown only by state 600166;
  state 600166 is entered only by the root transition 600334 (event 600153), not by the search.
- **No guard**: transition 600334 has no guard; its action only sets the screen animation.
  State 600166 has no actions; its parent 600153 (the options layer of the Car menu) pushes an
  empty options drawer and the options screen mode on entry and restores them on exit.
- **BACK as today**: BACK in 600153 (and the BACK key at the root) leads to 600084, which
  returns with its deep history to state 600004, i.e. *Servicing & checks*, as the stock options
  pages return to the page under them.
- **A plain page**: the screen is a `ScreenWidgetEVO` with a title bar, a list (glass plate, a
  stock focus cursor, scrollbar, one `AuxHeaterProgrammingWidgetController` row bound to model
  600729) and a `DisclaimerController` (600731); no condition, no text replacement, no component
  that listens to the screen. The module removes the timer row and the disclaimer with their
  views, keeps the stock cursor, gives the title text 609500, the breadcrumb (602339) the text
  601836 (*Serv. & contr.*) and the scrollbar and glass plate the bounds of the AdBlue list
  (933/12/5/302 and 0/0/100/100: the stock list is laid out for the narrower timer widget). The
  text rows get the stock text-row insets (7/6, as on the oil page).
- **Not chosen**: the hybrid and e-tron pages (charging, statistics, range monitor, auxiliary
  A/C) are first-level Car menus entered with guarded transitions, and their BACK goes to the Car
  menu, not to *Servicing & checks*; the charging and A/C timers are screens of another bundle
  (EarlyApps), which the Car factory cannot refill; the statistics reset prompt returns to the
  hybrid statistics. There are no natural-gas pages in K3346. The other *Servicing & checks*
  pages are functions the car has or may have.

`host=adblue` keeps the 0.9 behaviour (with it, a car whose coding shows the stock AdBlue row
would open the module's page from that row too). `row_style=checkbox` uses no host at all.

## Engine sampler

Whether the engine runs comes from `DynamicVehicleInfoHighFrequent.engineSpeed` (rpm),
`DSICarVehicleStates` attribute 14. The car offers no low-rate signal for it (the evidence is in
[docs/research/dsi_fields.md](../docs/research/dsi_fields.md#engine-running)), and attribute 14
updates at a high rate: the stock Sport page draws its gauges from it, with no throttle on the
Java side. `DSICarVehicleStates` is traced at `full`, so every update is also a line of the
DSITracer stream that the daemon reads. The module therefore subscribes it only in short
windows:

- **When**: with the extra subscriptions on (ignition on, daemon enabled, `extra` and `engine`
  not off) and the engine speed view option (attribute 12, subscribed with the other extra
  attributes) at 2. The first window of an ignition cycle opens as soon as the subscriptions
  are made; then one window every `engine_period` seconds (default 4).
- **Window**: `setNotification({14})` with the same `HaVsListener` as attributes 11, 18, 13 and
  12, from the worker thread; `clearNotification({14})` 0.6 s later if a value came, after
  1.5 s if none came. The worker wakes for the window's end (also while the page is shown).
  Never two windows at once. Released at once at ignition off, with the daemon disabled, on an
  `asyncException` of the service and on any error, like the other extra subscriptions.
- **Value**: the **last** value of the window counts (a first value may be the provider's cached
  one). Running at `engineSpeed` >= 400 rpm (idle is about 700), stopped at <= 100 rpm; in
  between (cranking, spinning down) the previous state, stopped if there is none. A window
  without a valid value (no update, validity not 1, a null value) keeps the previous state; 3 in
  a row make it unknown (`-1`). With the view option at 0 (not existing) it is `-1` and no
  window opens.
- **File**: `engine_running=0|1|-1` in `/tmp/hamib_extra`, left out until the first window of
  an ignition cycle and while paused; a change is written in the same round, not after the 5 s
  of the other values. Counters (`engine_windows`, `engine_n` = windows with a value,
  `engine_updates`) are written with the file but never cause a write.
- **Load**: per window the updates that arrive in 0.6 s (plus the first one). The firmware does
  not tell the rate: the log shows the update count of the first window and, every 100 windows,
  the total and the maximum per window (`engine: window N: ...`), so the car test measures it.
  At 10 updates/s that is about 7 lines per 4 s; at 50/s about 31. The DSI listener method only
  copies the number, its validity and a counter (`check.sh` scans it). `engine_period` (2 to
  60 s) trades the delay of a start or stop against that load; `engine=off` turns it off.
- **Ignition off**: with the sampler on, the worker re-reads `/tmp/hamib_status` every 4 s
  instead of 10 s while the ignition is off, so the first window follows the ignition within
  about 4 s. Nothing is subscribed while the ignition is off.

## Switches

The module decides **once, when the Car bundle starts** (about 50 s after the MMI starts), in
this order; the first that applies wins:

1. **Firmware guard**: `/ifs/lsd.jxe` missing or not exactly **58131096 bytes** (K3346) →
   stock behaviour.
2. **Off files**: `/mnt/ota/app/hamib/hmi_off` (the installer's `hmi_off` action), or a file
   named `hamib_hmi_off` in the root of an SD card or USB stick (`/fs/sda0`, `/fs/sda1`,
   `/fs/sdb0`, `/fs/sdb1`, `/fs/usb0`, `/fs/usb1`) → stock behaviour.
3. **`/mnt/ota/app/hamib/hmi.conf`**, one `key=value` per line:

| key | values | default | effect |
|---|---|---|---|
| `mode` | `on`, `probe`, `off` | `probe` (no file, no key, anything else) | `on`: the module works; `off`: stock behaviour; `probe`: nothing is added, the Car screens are only logged (diagnostics) |
| `row_style` | `submenu`, `checkbox` | `submenu` | `checkbox`: no page, one "Home Assistant" checkbox row (= *Active*) in 600003, with the daemon state in its info line; every host screen stays stock |
| `host` | `auto`, `auxheat`, `adblue` | `auto` (no key, anything else) = `auxheat` | the stock page that hosts the module's page ([Host page](#host-page)): `auxheat` the parking-heater timer 2 (screen 600140), `adblue` the AdBlue page (screen 600068, the host of 0.4 to 0.9) |
| `target_screen` | screen id, `-1` | `600003` | list that gets the row (`-1`: none); the submenu works only with 600003 (another id = checkbox row) |
| `target_drawer` | drawer id | none | a checkbox row in this options drawer (e.g. `600042`, the Car menu's *Options*); `target_drawer` without `target_screen` = no row in a list |
| `popups` | `off` | on | no pop-ups; `messages.log` is not read while the page is closed |
| `gps` | `off` | on | no `DSINavigation` subscription, `/tmp/hamib_location` not touched |
| `extra` | `off` | on | no extra subscriptions, `/tmp/hamib_extra` not touched (and no engine sampler) |
| `engine` | `off` | on (with `extra` on) | no engine sampler: `DSICarVehicleStates` attribute 14 never subscribed, no `engine_*` keys in `/tmp/hamib_extra` |
| `engine_period` | seconds, 2 to 60 | `4` (no key, not a whole number, out of range) | time between two engine windows |
| `cursor` | `off` | on | no focus cursor added to the page (with `host=auxheat` the stock page has its own cursor, which stays) |

4. Any error while deciding → stock behaviour.

The installer writes `mode=on` and `row_style=submenu` when there is no `hmi.conf`, and never
changes an existing one (an `hmi.conf` of 0.9 has no `host` key: 1.0 uses `auxheat` there too).
Changes to `hmi.conf` and to the off files apply at the next MMI start.

While the MMI runs, the page's checkboxes are live switches: *Active* (`enabled`: with 0 the
daemon pauses and the module releases its subscriptions), *Send location* (`send_location`: with
0 the GPS subscription is released and `/tmp/hamib_location` is deleted), *Show pop-ups*
(`show_popups`), *Allow SSH tunnel* (`tunnel_allowed`). They write the daemon's
`settings.conf`, which `hamib enable|disable` and the daemon use too.

## Firmware guard

The jar is compiled and audited against the classes of one firmware, MHI2_ER_AUG22 **K3346**
(`/ifs/lsd.jxe` of 58131096 bytes). On any other `lsd.jxe` size the module builds the stock
objects and logs `mode off (firmware guard: /ifs/lsd.jxe N bytes, built for 58131096)`; the
SD installer does not install the jar there at all. The guard runs inside the replaced
Activator, which is loaded in any case: on a firmware whose stock Car Activator differs, the jar
must be removed (`uninstall`). A firmware update usually rewrites `/mnt/app`, jar included; run
`install` again afterwards (it skips the module on another firmware).

## Files

| file | access | what |
|---|---|---|
| `/ifs/lsd.jxe` | size only | firmware guard |
| `/mnt/ota/app/hamib/hmi.conf`, `hmi_off`, `<SD/USB>/hamib_hmi_off` | read at start | switches |
| `/mnt/ota/app/hamib/settings.conf` | read, written | only the keys `enabled`, `send_location`, `show_popups`, `tunnel_allowed`, when a checkbox is pressed; the other lines stay as they are; atomic (temp file in the same folder + rename) |
| `/tmp/hamib_status` | read | daemon state for the status rows and the pop-up/subscription conditions |
| `/mnt/ota/app/hamib/messages.log` | read (last 8 KB) | messages from Home Assistant |
| `/tmp/hamib_location` | written | GPS position, one line, at most every 5 s and only when it changed ([format](../daemon/README.md#location)) |
| `/tmp/hamib_extra` | written | extra DSI data, `key=value` lines, at most every 5 s and only when something changed, a change of `engine_running` at once ([format](../daemon/README.md#adblue-extra-file), [engine](../daemon/README.md#engine-running)) |
| `/tmp/hamib_hmi.log` | written | the module's log |

## Logs

`/tmp/hamib_hmi.log` (RAM, gone after a restart; at most 64 KB, then it starts again; one byte
per character, ISO-8859-1). Each line starts with the HMI's clock in ms. The first line says
what the module decided:

```
49648 start, hmi 1.0 (K3346), mode on (hmi.conf), target_screen 600003, target_drawer -1, row_style submenu, popups on, gps on, extra on, engine on, cursor on, host auxheat (auto): event 600153 -> state 600166 -> screen 600140
```

(`engine on (every 10 s)` with `engine_period=10`; `engine off (hmi.conf)` with `engine=off`,
`engine off (extra off)` with `extra=off`; `host adblue (hmi.conf): event 600019 -> state 600044
-> screen 600068` with `host=adblue`), or, for example,
`start, hmi 1.0 (K3346), mode off (off file /mnt/ota/app/hamib/hmi_off)` or
`mode off (firmware guard: /ifs/lsd.jxe 58125000 bytes, built for 58131096)`. No log at all
after an MMI start means the jar is not loaded (not in `jars/`). Other lines: the row and the
page being built (`submenu row added to screen 600003 at index N (host auxheat: event 600153 ->
state 600166 -> screen 600140) ...`, `submenu screen 600140 built (host auxheat, state 600166,
event 600153): 1 stock rows (AuxHeaterProgrammingWidgetController) and 1 stock widgets
(DisclaimerController) removed, ...`, `submenu breadcrumbs: 601836 (stock 602339) visible ...`),
`submenu shown` / `submenu hidden`, checkbox presses (`toggle send_location=0`,
`settings.conf send_location=0`), pop-ups (`popup shown id=...`, `popup skipped (...)`), the
subscriptions (`gps subscribed: DSINavigation ATTR 28 ...`, `gps released (ignition off) ...`,
`extra ...`), the engine sampler (`engine: window 1: 3 updates in 600 ms, engineSpeed 742,
valid 1; ...` for the first window and every 100 windows; `engine: running (engineSpeed 742,
valid 1, 3 updates in 600 ms)`, `engine: stopped (...)`, `engine: unknown (...)` on each change;
`engine: view option engineSpeed 0 (not existing), not sampled`) and every caught error. The
position lines contain coordinates; the SD installer's `status` action copies the last 40 lines
to the card with the coordinates hidden.

## Rollback

From the lightest to the complete one; each applies at the next MMI start.

1. **Single features**, same jar: `popups=off`, `gps=off`, `extra=off`, `engine=off`,
   `cursor=off`, `host=adblue` (the 0.9 page) or `row_style=checkbox` in `hmi.conf` (SSH).
2. **Stock Car menu, jar stays**: the SD card's `hmi_off` action (`hmi_on` undoes it), or by SSH
   `touch /mnt/ota/app/hamib/hmi_off`, or `mode=off` in `hmi.conf`. Without a PC: a file
   `hamib_hmi_off` in the root of an SD card or USB stick that is inserted before the MMI
   starts (it counts only if the medium is mounted when the Car bundle starts).
3. **Jar out of the class path**: the SD card's `uninstall` action (it removes the bridge too),
   or by SSH:

   ```sh
   mount -uw /mnt/app
   mkdir -p /mnt/app/eso/hmi/lsd/jars_off
   mv /mnt/app/eso/hmi/lsd/jars/HamibMenu.jar /mnt/app/eso/hmi/lsd/jars_off/
   mount -ur /mnt/app
   ```

Then **restart the MMI: push both rocker switches up and press the rotary knob**, holding them
until the screen goes black. By SSH, only when no update is running
(`ls /net/rcc/dev/shmem/*.mib` finds nothing): `sync; on -f rcc /usr/apps/mib2_ioc_flash reboot`.

If the HMI does not come up after installing the jar, the green menu (part of the HMI) is not
available either: use SSH (the M.I.B. sshd does not depend on the HMI) and step 3. A
firmware update from SD rewrites `/mnt/app` and removes the jar too.

## What it never does

- No DSI setter, no request to any car function: only `setNotification` / `clearNotification`
  on the services named above, from its own thread, through a stock `ServiceTracker`. The
  high-frequency `DSICarVehicleStates` attribute 14 only in the engine sampler's short windows.
- Never keeps the MMI awake: no power-management call (`IPowerManager`, OOC,
  `setCarMenuState`), no `startDSIService` / `stopDSIService`; subscriptions only with the
  ignition on, released at ignition off.
- No network: no socket, no server, no process started.
- No new state in the HMI's state machine, no change to any HMI configuration file.
- Writes only the four `settings.conf` keys above and its three files in `/tmp`.

## Building

`build.sh` compiles the module **against your own unit's firmware classes**. They are Audi/Harman
code: this repository contains no stock class, no stock bytecode and no part of `lsd.jxe`, and
the converted jar must never be committed or published. Releases attach the built
`HamibMenu.jar`, so you only need this to change the module.

You need Docker, Python 3, and the `/ifs/lsd.jxe` of a **K3346** unit (58131096 bytes; copy it
from the unit by SSH, or extract it from your own K3346 firmware image). Convert it with
[jxe2jar](https://github.com/luka-dev/jxe2jar) (its README lists what it needs), outside this
repository:

```sh
git clone https://github.com/luka-dev/jxe2jar
python3 jxe2jar/src/jxe2jar.py lsd.jxe lsd.jar        # a couple of minutes
STOCK_JAR=/path/to/lsd.jar sh hmi_module/build.sh
```

`build.sh` (JDK 8 in Docker `eclipse-temurin:8-jdk`, `--network none`; host Python for the rest):

1. `javac -source 1.2 -target 1.2 -bootclasspath lsd.jar`: class version 46 without
   `StackMapTable`, as the unit's J9 (Foundation 1.1) needs, and every `java.*` class comes from
   the unit's own `lsd.jxe`, so an API the unit lacks does not compile;
2. `javap` of every class: version 46, no `StringBuilder`, `invokedynamic`, boxing `valueOf`,
   class literals, generics or annotation attributes;
3. `tools/make_jar.py`: a reproducible jar (only `de/audi/tghu/car/hmi/Activator.class` and
   `local/hamib/hmi/*.class`, sorted, stored, fixed timestamps, no manifest);
4. `tools/linkage_audit.py --j9 --versions 46`: every class, field and method the module uses
   exists in `lsd.jar` with the right kind and access, every override overrides, no abstract
   method is left, the replaced Activator keeps every stock member;
5. SHA-256 of the jar and of each class.

Output: `hmi_module/build/HamibMenu.jar` (git-ignored), `HamibMenu.jar.sha256`,
`linkage_audit.txt`. The same sources give the same bytes: module 1.0 is `cksum`
`2761691080 152228` (as the SD installer's `status` action shows it), SHA-256 `67942723...db50`
(in full in `HamibMenu.jar.sha256` and in the release notes). Then
`sh sd_installer/make_sd.sh` puts the jar on the card ([DEVELOPMENT.md](../docs/DEVELOPMENT.md#building-the-sd-card-folder)).

`STOCK_JAR=... sh hmi_module/tools/selftest/run.sh` checks the audit itself: classes compiled
against deliberately wrong stubs must produce each kind of error.

## Checking without the firmware

`check.sh` needs only Docker and Python 3, no firmware file. It runs in CI:

```sh
sh hmi_module/check.sh                                   # JDK image eclipse-temurin:21-jdk
JDK_IMAGE=eclipse-temurin:25-jdk sh hmi_module/check.sh  # any JDK whose javac has --release 8
```

It compiles `src/` against `stubs_k3346.py` (interoperability stubs: the names, signatures and
modifiers of the stock members the module calls, with empty bodies written here), scans the
bytecode for what J9 cannot run and the DSI listeners for anything but copying numbers, and runs
the tests in `tests/`: the file logic (`settings.conf`, status texts, messages, switches,
firmware guard, `host`), the real Activator in 30 switch scenarios (each in a fresh JVM, with
`/ifs/lsd.jxe`, the off files and `hmi.conf` created in the container, also with the module's
classes deleted from the class path), and the row, the page on both hosts (stand-ins of the stock
screens 600140 and 600068), the focus cursor, the pop-ups, the subscriptions and the engine
sampler's windows against stand-ins of the stock widgets and DSI services. The BACK path belongs
to the state machine of another bundle and is not modelled there.

## Layout

```
src/de/audi/tghu/car/hmi/Activator.java   the replaced stock class (same members as K3346's)
src/local/hamib/hmi/HaCarUi.java          model bank, screen factory, rows, page, pop-up, worker
src/local/hamib/hmi/HamibFiles.java       files shared with the daemon, switches, firmware guard
src/local/hamib/hmi/HaGps.java            DSINavigation subscription, /tmp/hamib_location
src/local/hamib/hmi/HaExtra.java          extra subscriptions, engine sampler, /tmp/hamib_extra
src/local/hamib/hmi/HaMsgWatch.java       which messages are new, pop-up rate limit
src/local/hamib/hmi/HaLog.java            /tmp/hamib_hmi.log
src/local/hamib/hmi/Ha*Listener.java      generated DSI listeners (one empty method per interface method)
stubs_k3346.py                            stub generator for check.sh
tests/                                    offline tests run by check.sh
check.sh, build.sh                        offline check (stubs) / real build (your lsd.jar)
tools/linkage_audit.py, make_jar.py       audit + J9 check, reproducible jar
tools/gen_nav_listener.py, gen_extra_listeners.py   regenerate the listeners from javap output
tools/selftest/                           self-test of the audit
```

The listeners must implement every method of their stock interfaces (J9 runs with `-noverify`,
so a missing method would fail only inside the stock DSI dispatcher). They are generated from
`javap -p` of the interfaces in your `lsd.jar`; see the header of each generator. Another
firmware needs a new conversion, a `javap -c` comparison of its Car Activator, regenerated
listeners, a check of the screen, event and pop-up ids, a new size in the firmware guard
(`HamibFiles.java`, `HMI_JXE_SIZE` in `sd_installer/ha_mmi/scripts/lib.sh`) and a test in a car.

## Credits and licence

GPL-3.0-or-later, like the rest of the repository (SPDX headers in every file). The technique
follows LuKa's **mib2q-carplay-rgi** (GPL-3.0): a rewritten stock HMI Activator with fallback to
the stock classes, subclassed model bank and screen factory, a reused stock screen refilled
with new rows, and the idea of a linkage audit of the patch jar against the stock classes
(`tools/linkage_audit.py` is an independent implementation). Posting work to the HMI thread
with `RunnableEvent` and building class-version-46 jars follow **mib-cluster-map** (GPL-3.0).
**jxe2jar** (luka-dev) converts the firmware's `lsd.jxe` for the build; it is not included.
More in [THIRD_PARTY.md](../THIRD_PARTY.md).
