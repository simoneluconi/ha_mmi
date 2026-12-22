# The stock DSITracer

The MHI2 HMI is a Java application (`lsd`, IBM J9). It talks to the car-side services through
**DSI** interfaces (`org.dsi.ifc.*`). Audi left a developer tool in the firmware, the
**DSITracer**, which logs DSI calls and callbacks. `hamib` reads one of its outputs, a plain text
telnet stream on `127.0.0.1:1798`, and turns selected lines into Home Assistant sensors.

Confidence tags: **verified on car**, **from firmware**, **inferred** (see [README](README.md)).

## Files involved

| Path on the unit | What it is | Tag |
|---|---|---|
| `/eso/hmi/lsd/DSITracer.jar` (about 1.1 MB) | the tracer bundle | from firmware, verified on car (present) |
| `/eso/hmi/lsd/bundles_dsitracer_enabled.properties`, `bundles_dsitracer_disabled.properties`, `bundles.properties` | OSGi bundle lists; the "enabled" one adds the tracer | from firmware |
| `/eso/hmi/lsd/traceConfig.properties` | tracer configuration (the JVM finds it through the system property `de.audi.tghu.traceConfig`) | from firmware |
| `/eso/hmi/lsd/dsitracer_activated` | empty marker file; if it exists, `lsd.sh` starts the HMI with the tracer bundle list | from firmware |

`/eso` is the same tree as `/mnt/app/eso` (both paths show the same `traceConfig.properties` in
the probe output). **verified on car**

For Audi, the stock GEM (green menu) scripts `activateDSITracer.sh` / `deactivateDSITracer.sh`
only create or delete the marker file, so creating it by hand over SSH has the same effect.
**from firmware**

## How it is enabled

1. Create the empty file `/mnt/app/eso/hmi/lsd/dsitracer_activated`.
2. Edit `traceConfig.properties` (keep a copy of the original):
   - change `use.appender=client` to `use.appender=telnet`;
   - uncomment the `=full` line of every interface you want to trace. The test car uses these
     thirteen:
     `DSICarAirCondition`, `DSICarAuxHeaterCooler`, `DSICarComfort`, `DSICarDriverAssistance`,
     `DSICarDrivingCharacteristics`, `DSICarEco`, `DSICarKombi`, `DSICarLight`,
     `DSICarParkingSystem`, `DSICarSeat`, `DSICarVehicleStates`, `DSIGeneralVehicleStates`,
     `DSIPowerManagement` (all under `org.dsi.ifc.<lowercase name>.`).
3. Restart the HMI (reboot the MMI).

Undo: delete the marker file and restore the original config. **verified on car**

### What the stock config contains (described, not copied)

**from firmware** (Audi's `traceConfig.properties`, K3346):

- A global section: `use.appender` lists the active appenders (comma separated; commenting the line
  out disables the tracer). Stock value: `client`. The comment lists `client` and `bluepirat` as
  the possible appenders; `telnet` is defined further down and works the same way.
- `activate.extension=ctrl` is **active** in the stock file. A second variant,
  `ctrl,DSIKeyPanelEx`, is present but commented out.
- One line per DSI interface, each in two variants: `=small` (method name only) and `=full`
  (method plus every argument). All are commented out in the stock file, so nothing is traced.
  A per-instance syntax also exists (`=0:small,1:full`).
- Appender and extension sections:

| Name | Class (short) | Port | Purpose |
|---|---|---|---|
| `telnet` | `TelnetAppender` | **1798** | "normal" telnet appender, plain text. This is what `hamib` reads. |
| `bluepirat` | `BufferedTelnetAppender` | 20991 | for the "blue PiraT" vehicle data logger; the comment tells the logger to use the unit's fixed Ethernet address 172.16.250.248 |
| `client` | `ClientAppender` | 1800 | binary protocol for Audi's PC tool "DSIClient", with an in-memory buffer for when no client is connected |
| extension `ctrl` | `ExternallyControlExtension` | **1797** | "internal controller": a control channel into the tracer |
| extension `DSIKeyPanelEx` | `EmulatorExtension` + `KeyPanelTelnetService` | (not set) | "DSIKeyPanel simulation from DSITracer-client": key panel emulation; commented out in the stock file |

Port 1797 deserves care: it is open whenever the tracer runs with the stock `activate.extension`
line, and it is meant for remote control of the HMI (the owner's notes describe it as able to
simulate key presses; the exact command set is not examined here). See [security.md](security.md).
Port role **from firmware**; key simulation **inferred**.

With the configuration above, the unit listens on `*.1798` (all addresses, not only
127.0.0.1). **verified on car** (`netstat -an`). Whether that port, or 1797, can be reached from
outside depends on pf; see [security.md](security.md).

## Line format

**verified on car** (eight captures at standstill, three while driving), field meanings **from
firmware** (class layouts in the HMI's Java image):

```
<n>#<interface>#<method>#<ts>|<arg1>|<arg2>...        (lines end with CRLF)
```

- The first line of each connection is a banner: `TelnetAppender v1.0 (<k> active connections)`.
  Several clients may be connected at once (`2 active connections` was seen while a recorder and
  the daemon both read the stream).
- `n` is the **listener handle**. `DSIxxx#setNotification({int[]:<attribute ids>}|int:<n>)`
  registers listener `n` for some attributes, and the matching `update*` callbacks carry the same
  `n`. The same update often arrives once per subscribed listener (for example four times, one per
  HMI component), so consumers must de-duplicate by value.
- `interface` is the full class name. `org.dsi.ifc.<svc>.DSI<Svc>` lines are HMI-to-service calls
  (`setNotification`, `setHMIIsReady`, setters); `...DSI<Svc>Listener` lines are service-to-HMI
  callbacks (`update*`, `response*`, `acknowledge*`).
- `ts` is a millisecond counter, monotonic; it behaves like the HMI uptime. **inferred**

### Argument encoding

| Text | Meaning |
|---|---|
| `$` | null / no value |
| `int:5`, `boolean:1`, `byte:0` | typed scalar; booleans are 0/1 |
| `java.lang.String:<base64>` | string, base64 encoded (in the captures only the VIN) |
| `{pkg.Class:f1:f2:{...}}` | struct: fields in Java declaration order, **without names or types** |
| `{int[]:1:2}`, `{int[]}`, `{pkg.X[]:{pkg.X:..}:..}` | arrays |

Inside structs:

- `int` and `boolean` fields print as decimals;
- **`float` fields print as their IEEE-754 bit pattern** (Java `Float.floatToIntBits`):
  `1108869120` is 38.0;
- **`double` fields print as their 64-bit pattern** (`Double.doubleToLongBits`):
  `4681608360884174848` is 100000.0.

Field names are not in the stream. They come from the class layouts in the HMI image (the
`lsd.jxe` J9 ROM image still contains every `org.dsi.ifc.*` class with field names, field types and
`static final` constants), and the field count of every struct seen matched those layouts.
**from firmware**

### Validity flags

Every `update*` callback ends with an `int:<flag>`: `0` = unknown, `1` = valid, `2` = invalid
(`DSIListener.ATTRVALIDFLAG_*`). An invalid update usually carries `$` or a placeholder. Many trip
computer structs also contain their own value-state field (`BCVALUESTATE_INVALID=0, VALID=1, MAX=2,
NOT_CALCULATED=3, INIT=4, NOT_SUPPORTED=5`); a sensor should check both. **from firmware**,
**verified on car**

Exception: a few callbacks have more trailing integers than the validity flag, for example
`updatePowerManagementState(int, int, int)`. A generic parser that treats the last integer as the
validity flag works only as long as that value stays 1. **verified on car**

### View options

Each service publishes `CarViewOption {state, reason}` records that say which features exist:

- state `0` NOT_EXISTING, `1` NOT_ACCESSIBLE, `2` NORMAL_OPERATION;
- reason `0` normal, `1` error, `2` KL15 (ignition off), `3` speed, `4` engine, `5` bus not active,
  `6` system off, and more (39 values).

State 0 means the car does not offer that feature to the MMI. This is the quickest way to learn what
a given car can deliver. **from firmware** (enums), **verified on car** (values). What the test car
offers is in [dsi_fields.md](dsi_fields.md).

## The tracer is passive

The tracer shows only calls that actually happen between the HMI and the services. It does not
subscribe to anything by itself. Consequences, all **verified on car**:

- An attribute appears only if some HMI component subscribed to it. The car components subscribe
  when they start, in the HMI start-up burst, and stay subscribed while the HMI runs; opening a
  screen adds no subscription. Which components exist depends on the MMI coding (Car Function
  Adaptations): see [dsi_fields.md](dsi_fields.md#who-subscribes-what).
- Some interfaces carry data that the HMI on this car never subscribes to, because the component
  that would is not coded (`DynamicVehicleInfoHighFrequent` with engine speed and vehicle speed,
  `DynamicVehicleInfoSCR` with AdBlue). A tracer-based reader cannot see them.
- A subscribed value can still be unavailable: the view options say which features the car offers
  to the MMI at all (outside, oil and coolant temperature, current consumption, doors, locks and
  windows are NOT_EXISTING on the test car).
- The tracer does not replay state to a client that connects late. A client that connects after
  the HMI's initial burst sees only changes. `hamib` therefore starts early and reports
  "unknown" (not "off") for values it has not seen yet.
- The stream stops when the MMI shuts down.

## Cost

The tracer runs inside the HMI's JVM, so a crash there would restart the HMI (the HMI supervision
watchdog is 70 s, **from firmware**). With thirteen interfaces in `full` mode there is no
noticeable slowdown of the HMI, and the data rate is small: a full capture from start to ignition
off is in the tens to low hundreds of kilobytes. CPU impact: negligible in practice. **verified on
car** (observation during the test drives; there is no formal CPU benchmark of the tracer).

## Privacy

`DSICarVehicleStatesListener#updateVINData` carries the VIN as a base64 string. Any capture of the
stream contains it. `hamib` refuses map lines for VIN methods and ignores them in the parser; mask
captures before sharing them. **verified on car**
