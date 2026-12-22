# Power behaviour, timing, and why there is no timed wake-up

Confidence tags: **verified on car**, **from firmware**, **inferred**.

> **Warnings for anyone poking at power management on these units**
>
> - **Never touch `/dev/ooc/reset`**, not even to read it. The stock scripts write a reset request
>   to it (`hmi-sys-reset` triggers a persistence reset).
> - **Never write to `/dev/ooc/lp`** and never run the stock `set_ulp_*` scripts that switch the
>   "delay bits" (`rtc-delay`, `online-delay`, `uota-delay`, `phone-delay`, `ioc-wakeup`). Their
>   effect is decided by the IO controller, cannot be observed from the head unit, and may keep the
>   unit (and possibly the infotainment bus) awake with the car parked. Never create
>   `/var/ooc_enable_persistent_delaybits`, which would make such bits survive a reboot.
> - **Never run `sloginfo -c`**: it clears the system log, which is the main evidence for any power
>   question. Plain `sloginfo` (optionally piped through `grep`) only reads.
> - **To reboot the unit, use only `on -f rcc /usr/apps/mib2_ioc_flash reboot`** (see
>   [Rebooting the head unit](#rebooting-the-head-unit)). Never call `mib2_ioc_flash` with
>   `updateApp`, `updateAppNow`, `updateBolo` or `updateBoloNow`, or any argument starting with
>   those words: they **flash the IO controller**. Never use `fastReboot`, QNX `shutdown`,
>   `/dev/ooc/reset` or `/dev/ooc/lp` to restart the unit.

## The hard rule: the daemon never keeps the unit awake

`hamib` makes no power requests of any kind: no wake locks, no DSI power-management calls, no
clamp or "power down delay" holds, no writes to `/dev/ooc/*`. The one exception is the reboot that
Home Assistant's "Reboot MMI" button asks for, with the ignition on (see
[Rebooting the head unit](#rebooting-the-head-unit)). It is a plain process that QNX kills
when the unit shuts down. At ignition off it sends one final push within at most 10 s. After
that, with `awake_reporting=0` it stops all network activity until the ignition is on again;
with `awake_reporting=1` (the default since 0.3.9) it keeps sending small pushes while the MMI
runs (at least 10 s apart, a heartbeat every 120 s, at most 30 minutes) and stops when the DSI
stream closes or the MMI power state says the unit goes down. A push cut short by the shutdown
is resent at the next start. Whatever the head unit does after ignition off, it would do the
same without `hamib`. (Design rule; details in the daemon's README, the car test that checks
it in [HOW_IT_WORKS.md](../HOW_IT_WORKS.md#car-test-awake-reporting-must-not-delay-the-shutdown).)

## How long the unit stays on

**verified on car** (owner's observations, a reachability log recorded from a PC, and the unit's
system log):

- After ignition off, the MMI stays on for roughly **1 to 3 minutes** and then shuts down, as long as
  nothing else happens.
- It **wakes up again** when the car is unlocked or a door is opened, and then shuts down again a
  little later.
- The reachability log of one evening (about one hour of switching off, locking, unlocking and
  opening the car) records five separate "down" events, with up-times between them from a few
  seconds to about ten minutes, and ends with a "down" that lasted more than 15 minutes (end of the
  test). Which car action caused each transition was not logged.
- In the DSITracer stream, view options of the car services briefly returned to normal some minutes
  after ignition off (the car woke, for example for a door) and then went to "not accessible"
  again.
- The tracer stream simply stops when the MMI shuts down. A reader should treat a closed socket or a
  long silence as "car asleep" and keep the last values, not publish them as unavailable.

Consequence: **no data while the car is parked and the MMI is off**. The last state reaches Home
Assistant with the ignition-off push, or, with awake reporting, with the last push before the
MMI goes down. The "parked" values in HA are the last snapshot; `sensor.<car>_last_seen` shows
when it was taken, `binary_sensor.<car>_mmi_awake` whether reports are still coming.

### What the unit logs about power

**verified on car** (`sloginfo` output):

- Clamp changes appear as `Clamp  S: on -> off`, `Clamp 15: on -> off`,
  `fsm:iocHandleClampStateChanged KL15(0) KLS(0)`, and the HMI-side state as
  `MMI state: MMI_STATE_ON -> MMI_STATE_STANDBY`.
- At start: `Startup mode: 1` (= normal) and `IOC shutdown request: SHUTDOWN_REQUEST_NONE`.
- In `sloginfo` output the second numeric column (`10002`, `10119`) is the message's "major" code,
  not a process id. **inferred** from the standard `sloginfo` format.
- The on/off controller keeps "ON time", "Standby time" and "Car time" counters in
  `/mnt/ota/system/logs/ooc_power*` (plain files, read with `cat`). **from firmware** (the
  strings in `libooc_fw.so`); their exact format is still to be seen on the car. The car test of
  awake reporting compares them before and after each run.
- In the DSITracer stream, `updatePowerManagementState` gives `POWERSTATE_*` (see
  [dsi_fields.md](dsi_fields.md#powermanagementstate)): `on` with the ignition, `standby` after
  ignition off. **verified on car**. Which values (if any) arrive right before the unit powers
  down is not known yet; awake reporting stops on `off`, `critical_temperature` and
  `standby_power_save`, and on a closed stream. **inferred**

## Rebooting the head unit

**verified on car** (run by hand on the MMX; the unit was back after about 1 to 1.5 minutes).
It is the method M.I.B. uses:

```
sync; sync; sync
on -f rcc /usr/apps/mib2_ioc_flash reboot
```

- `on` is `/bin/on` on the MMX; `-f rcc` runs the program on the RCC node. Seen from the MMX the
  tool is `/net/rcc/usr/apps/mib2_ioc_flash` (43489 bytes on K3346). Its `reboot` argument asks
  the IO controller to restart the whole unit.
- Do not reboot while M.I.B. flashes or backs up the unit. It marks that with files in
  `/net/rcc/dev/shmem`: `flash.mib`, `backup.mib`, `rccd.mib`, `svm.mib`, `vim.mib`,
  `ambient.mib`. If any of them exists, do not reboot.
- **Never use** for a restart:
  - `mib2_ioc_flash updateApp`, `updateAppNow`, `updateBolo`, `updateBoloNow`, or any argument
    that starts with those words: they flash the IO controller;
  - `fastReboot`;
  - QNX `shutdown`;
  - `/dev/ooc/reset` (not even to read it) and `/dev/ooc/lp` (see the warnings at the top).

`hamib` does this for the Home Assistant "Reboot MMI" button (command `reboot_mmi`; guards and
results in [PROTOCOL.md](../PROTOCOL.md#reboot_mmi)). It runs exactly the argument list above,
a constant in the binary, from a detached process without a shell, after the markers and the
tool are checked and Home Assistant has the result. It reboots at most once per 10 minutes, and
never with the ignition off. By hand, pushing both rocker switches up and pressing
the rotary knob at the same time restarts the unit.

## Battery: energy management popup and chargers

- Long sessions with the ignition on and the engine off (for example while testing) end with the
  car's energy management popup, shown in the MMI language ("battery low, system off in 3 min";
  in Italian "Batteria debole"). After that the infotainment switches off. **verified on car**
- The DSI interface `DSIPowerManagement` carries a `BEMState` attribute (battery energy management
  level, see [dsi_fields.md](dsi_fields.md)); it is the likely source of that popup. **inferred**
- **Use a battery charger or maintainer during long tests, but clamp its negative lead to the
  body ground point, not to the battery negative post.** The car's battery sensor sits on the
  negative post; a charger clamped there bypasses the sensor, so the energy management does not see
  the charging current and still counts the battery as draining. **inferred** (standard VAG battery
  monitoring layout), consistent with the popups seen with a charger on the negative post.

## Timed wake-up (ULP): findings, and why hamib has none

The question: can the head unit wake itself up every few hours with the car parked, send a
snapshot over LTE, and sleep again? The findings below come from a read-only study of the K3346
firmware (strings, file names, class names, configuration; no disassembly) plus a few read-only
checks on the unit.

### What exists

- **An "ultra low power" (ULP) start mode.** **from firmware**
  - Startup modes `asi.ooc.sm.StartupMode`: `NORMAL 1`, `DOWNLOAD 2`, ..., `STARTUP_ULP 6`;
    run modes include `ULP_UOTA 101` and `ULP_PHONE 102`.
  - The service manager config has an `on_startup_lowpower` list that starts only three things:
    persistence, `dataconnectionulp` (brings up the LTE data link `ecm0`) and `nad` (the modem
    service). No HMI, navigation, media, audio or Bluetooth. In ULP the modem service does not start
    messaging (no SMS handling).
  - Use case in the stock firmware: online map updates "installed after the ignition is switched
    off" (UOTA), as described in the owner's manual.
- **Delay bits** in the on/off controller (OOC), set by writing words to `/dev/ooc/lp`:
  `rtc-delay`, `online-delay`, `uota-delay`, `phone-delay` (and `-off` variants), plus
  `ioc-wakeup`. Stock GEM scripts exist for some of them (`set_ulp_rtcdelay_on.sh` and friends), but
  **no green-menu screen calls them**. **from firmware**
- **Callers in K3346:** only the map update path (`requestUotaULP` in the update bundle) uses ULP.
  The Java methods `requestRtcULP`, `requestOnlineULP` and `wakeIOC` have no caller anywhere.
  `phone-delay` comes from the phone application (the call continues after ignition off).
  **from firmware**
- **IO controller side** (strings only): the IOC's on/off state machine has a state **`MMI_RTC`**
  next to `MMI_ONLINE`, `MMI_PHONE`, `MMI_STANDBY` and others, and its bring-up script names a line
  `IOC_MMX_ULP` that tells the main processor to start in ULP mode. **from firmware**
- `ioc-wakeup` looks like a pulse from the main processor to the IOC (next to a GPIO named
  `mmx_ioc_irq`), not a way for the IOC to wake the main processor. **inferred**

### What is not known

- Whether `rtc-delay` means "wake me up later from the RTC" or "delay shutdown, limited by a
  clock". The `MMI_RTC` state makes the first reading plausible, but no string gives a duration, a
  repeat count, a battery threshold or a wake-up reason table. The logic is inside the IOC code.
  **inferred**
- Whether a ULP wake also wakes the infotainment CAN bus and the gateway. If only the head unit
  wakes, the cost is moderate; if the bus wakes, other control units wake too, and a bus that does
  not go back to sleep is a documented cause of flat batteries on VAG cars. **inferred**

### Read-only checks on the unit

**verified on car**:

- `ls -l /dev/ooc/` lists `i2c`, `lp`, `pwrstate`, `reset`, `startup`.
- `cat /dev/ooc/startup` returned `normal`.
- `cat /dev/ooc/lp` (the same read the stock `showDelayBits.sh` does) returned: applications
  phone / uota / online / onlinejobs **inactive**; delay bits phone, uota, online, rtc,
  phone-power, navigation-power all **off**.
- `/var/ooc_enable_persistent_delaybits` does not exist.
- `/mnt/ota/system/logs/` holds seven `ulp_irc_<number>` folders. The numbers look like Unix
  millisecond timestamps from 2017 to 2019, so the unit did start in ULP mode in its past (probably
  map updates or factory/dealer activity, **inferred**); none are recent.

### Rough cost estimate

**inferred** (no measurement on this car; public figures for a MIB2 unit that failed to go to
standby are 1.2-1.5 A):

| Scenario | Current | Per wake (2-5 min) | 4 wakes a day for 14 days |
|---|---|---|---|
| Only the head unit in ULP, bus asleep | ~0.8-1.5 A | ~0.03-0.08 Ah | ~1.5-4 Ah (2-5 % of a 70-80 Ah battery) |
| Head unit + infotainment CAN + gateway awake | ~2-5 A | ~0.1-0.4 Ah | ~6-22 Ah (up to ~30 %) |

### Consequence for hamib

`hamib` has **no periodic wake-up**, because:

- there is no ready-made, user-facing timed wake; the only mechanism is undocumented IOC behaviour
  behind delay bits that nothing in the firmware uses;
- its effect on the vehicle bus and the battery cannot be observed from the head unit and could
  only be learned by experimenting on a parked car;
- an abnormal parked current is exactly what a workshop checks first after a flat battery.

For data while parked, a dedicated low-power device on permanent 12 V with its own LTE-M modem and a
voltage cut-off is the safer design. It wakes no bus and does not involve the head unit.
