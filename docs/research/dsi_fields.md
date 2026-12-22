# DSI fields: meanings, enums, and what the test car delivers

Field names, types and enum constants come from the class layouts in the HMI's Java image (`lsd.jxe`,
dumped with a small J9 ROM reader). Values come from DSITracer captures on the test car: eight at
standstill (engine off, engine running, light switch, selector lever, climate) and three while
driving. The VIN-masked versions are the fixtures in `daemon/tests/fixtures/`. The format of the
lines is in [dsitracer.md](dsitracer.md); the sensor map that `hamib` uses is `ha_sensors.map`.

Confidence tags: **verified on car**, **from firmware**, **inferred**.
"Index" below is the 0-based position of a field inside the struct, which is also the field path
used in the sensor map.

## Power state (DSIPowerManagement)

Needs `org.dsi.ifc.powermanagement.DSIPowerManagement=full` in the tracer config.

### ClampSignal: the ignition signal

`DSIPowerManagementListener#updateClampSignal(ClampSignal, int validity)`

`ClampSignal {0 clampS, 1 clamp15, 2 clampX, 3 clamp50}`, all booleans. **from firmware**

| Terminal | Meaning (VAG convention) |
|---|---|
| clampS | key present / "S contact" |
| clamp15 | ignition on |
| clampX | load-relief terminal (consumers on while not cranking) |
| clamp50 | starter cranking |

Observed: **off = `0:0:0:0`, on = `1:1:0:0`**. **verified on car**

`clamp15` is the ignition trigger of `hamib`. It is only sent on change, so a reader that starts
mid-drive does not know the ignition state until the next transition. The unit's own system log
shows the same signals (`Clamp 15: on -> off`, `KL15(0) KLS(0)`); in one probe the ignition went off
and back on within two seconds, which is why `hamib` waits a short grace time before it believes an
"off" seen right after connecting. **verified on car**

### PowerManagementState

`updatePowerManagementState(int state, int, int)`. The first integer is a `POWERSTATE_*` value
**from firmware**:

| Value | Name |
|---|---|
| 0 | OFF |
| 1 | ON |
| 2 | STANDBY |
| 3 | CRIT_TEMPR (critical temperature) |
| 4 | STANDBY_RESTRICTED |
| 5 | ON_DIAG |
| 6 | CUSTOMER_SWDL |
| 7 | ON_TEL |
| 8 | ON_SWDL |
| 9 | STANDBY_PWR_SAVE |
| 10 | ON_DELAY |

Observed: `2|7|1` at ignition off, `1|7|1` at ignition on. The meaning of the second integer (7) is
unknown; the third behaves like a validity flag. **verified on car**

### BEMState (battery energy management)

`updateBEMState(int bem, int validity)`. `BEM` is the car's battery energy management. The enum
**from firmware** is not a plain 0..n range:

| Value | Constant |
|---|---|
| 0..4 | `BEMSTATE_0` .. `BEMSTATE_4` |
| 5 | `BEMSTATE_7` |
| 6 | `BEMSTATE_21` |

One capture with the engine off showed `int:6` (= `BEMSTATE_21`), valid. **verified on car**.
`hamib` publishes the level as an enum: `bem_0` .. `bem_4`, `bem_7`, `bem_21`. What
each level means (which consumers are shed, when the "battery low" popup appears) is not documented
in the strings. The popup itself is described in [power.md](power.md). **inferred**: the
higher constants are stages of the energy management's shutdown sequence.

The same listener also has `updateTStandbyPopup`, `updateTelMaxPopup`, `updateLastOn`,
`updateRVCActive` and `updateChildLockState`; their contents are not examined. **from firmware**

### Indirect ignition signals: view options and KeyData

`DSICarKombiListener#updateBCViewOptions`, field 4 (the view option of "total distance"), also
follows the ignition: `{2, 0}` with ignition on, `{1, 2}` at ignition off, where reason 2 is
literally `VIEWOPTIONREASON_KL15`. At ignition off, every existing view option of the car services
switched to `{1, 2}` within 55 ms. ClampSignal is the direct signal and the one `hamib` uses;
`hamib` publishes the field-4 reason as `ignition_reason`, and the view-option form of the ignition
is kept in the map as a comment. **verified on car**

`DSICarVehicleStatesListener#updateKeyData` field 2 (`activeKey`) went 1 to 0 in the same
millisecond as the view options; its exact meaning (probably the number of the recognised key, for
personalisation) is **inferred**. **verified on car**

Not usable as ignition: the Key/VIN/OilLevel view options flap while the car falls asleep, and
tyre-pressure view options switch to reason 5 (bus not active) a few seconds after ignition off.
**verified on car**

## Trip computer and service (DSICarKombi)

| Method | Fields | Meaning | Tag |
|---|---|---|---|
| `updateBCTotalDistance` | `{0 state, 1 value (double), 2 unit}` | odometer; unit 0 = km | verified on car |
| `updateBCCurrentRange1` | `{0 state, 1 value (int), 2 unit}` | range of the primary engine, km | verified on car |
| `updateBCCurrentRange2`, `updateBCTankLevel2` | same | secondary engine / tank; 0 on a car without one | verified on car |
| `updateBCTankLevel1` | `{0 state, 1 tankLevelValue}` | fuel level in **percent** (matches the cluster; a litre reading would exceed the tank size) | verified on car |
| `updateBCShortTermGeneral` | `{0 distance {state, double, unit}, 1 speed {state, float, unit}, 2 time {state, int}}` | "since start" memory: distance, average speed, driving time in **minutes** (distance / time = average speed; the counter ticks once a minute) | verified on car |
| `updateBCLongTermGeneral` | same | "long-term" memory | verified on car |
| `updateBC{Short,Long}TermAverageConsumption1` | `{0 state, 1 value (float), 2 unit}` | average consumption **in the unit set in the MMI**: unit 0 = l/100 km, 1 = km/l | verified on car |
| `...AverageConsumption2` | same | secondary engine: state 0 and a junk value | verified on car |
| `updateSIAOilInspection` | `{0 distanceStatus, 1 distance, 2 distanceUnit, 3 timeStatus, 4 time}` | oil change service | see below |
| `updateSIAServiceData` | same | inspection service | see below |
| `updateBCViewOptions` | 76 view options + `BCConfiguration` | feature availability; `primaryEngineType = 6` = petrol/diesel engine | verified on car |

SIA status enum (`SIADISTANCESTATUS_*`, `SIATIMESTATUS_*`): 0 undefined, 1 not calculated,
2 `SERVICE_IN` (due in), 3 `SERVICE_AGO` (overdue). **from firmware**. Distance in km is
**verified on car**; time in days is **inferred** (there is no unit field; VAG service interval
displays count days). Which struct is the oil change and which is the inspection is **inferred** from
the names and should be compared with the MMI service screen. `hamib` publishes them as signed
numbers (negative = overdue).

## Vehicle states (DSICarVehicleStates)

| Method | Fields | Meaning | Tag |
|---|---|---|---|
| `updateKeyData` | `{0 targetValue, 1 actualValue, 2 activeKey}` | see the indirect ignition signals above; target/actual unknown | inferred |
| `updateOilLevelData` | `{0 level, 1 refillVolume {value, unit}, 2 warnings, 3 oilsystem, 4 bargraph}` | `warnings`: 0 min, 1 underfill, 2 overfill, 3 sensor error, **4 OK**, 5 check oil, 6 tilt, 7 not under hot running conditions, 8 running engine, 9 not defined, 10 not available, 11 system error. `refillVolume`: the HMI shows it through its refill table (`AbstractOilLevelComponent.oilRefill`), 0 l to 3.875 l in **0.125 l** steps indexed by `value`; `unit` 2 = `VOLUMEUNIT_LITER`. The test car sends `8:2` = 1.0 l (`hamib`: `oil_refill_volume`). `level`: the HMI turns it into bar graph segments; scale not known | enum and units from firmware, values verified on car, refill scale inferred |
| `updateDynamicVehicleInfoMidFrequent` | 22 fields, below | gear selector, current gear, turn signals, brake, gearbox oil temperature | see below |
| `updateVINData` | base64 string | the VIN: **never publish** | verified on car |

### DynamicVehicleInfoMidFrequent

Layout **from firmware**:

```
 0 coastingIsActive            8 aCCIsActive                    16 batteryVoltage (float)
 1 gearboxOilTemperature       9 automaticGearShiftTransMode    17 lowBeamHeadlightIsActive
 2 blinkingState              10 recuperationLevel              18 highBeamHeadlightIsActive
 3 currentGear                11 hdcColor                       19 fogLightFrontIsActive
 4 recommendedGear            12 hdcSpeed (float)               20 fogLightRearIsActive
 5 clutch                     13 edsDisplay                     21 daytimeRunningLightIsActive
 6 acceleratorKickDown        14 valetParkingState
 7 driverIsBraking            15 highwayBlinkingState
```

Enums **from firmware**: `blinkingState` 0 off, 1 left, 2 right, 3 both;
`automaticGearShiftTransMode` 0 none, 1 P, 2 R, 3 N, 4 D, 5 S, 6 M (tip), 7 M, 8 E, 9 B, 10 MS,
11 S+, 12 MS+, 13 offroad.

What the test car fills:

- **field 9 (selector)**: moving the lever with the brake pressed gave P, D, N, R, N, D, S, P in that
  order. It reads 0 while the car is moving. **verified on car**
- **field 3 (current gear)**: the engaged gear while driving (1, 2, 4, 3, ...), 0 at a stop or in
  neutral. **verified on car**
- **field 2 (turn signals)**: with the indicator on while driving it toggles 0 ↔ 2 (right) every
  400 ms, so a reader has to debounce it (`hamib` holds the last direction until 1.5 s after the
  last blink). **verified on car**
- **field 7 (brake pressed)**: 1 while shifting. **verified on car**
- **field 1 (gearbox oil temperature)**: plausible °C values (low 40s after a short drive); it reads
  -58 for a moment after start, so values at or below -50 are treated as "not available". Unit °C
  is **inferred**.
- **fields 8 and 16..21 (ACC, battery voltage, lights)**: **always 0**. A capture with low beam,
  high beam and fog lights switched on (owner confirmed) left them at 0, and they are 0 in the
  drive captures too. These fields are not the light or ACC states on this car (or they need a
  subscription the HMI never makes). `hamib` does not publish them: no sensor is better than a wrong
  "off". **verified on car**. Battery voltage (field 16) is 0.0 in every update of every capture,
  while driving too; its view option (`DynamicVehicleInfoMidFrequentViewOptions`, attribute 13,
  index 15: the view options are not in the data order) is not subscribed by the stock HMI; the
  HMI module (jar 0.8) subscribes it and reads NOT_EXISTING (state 0): the car does not offer
  the value. **verified on car**

The struct arrives on an HMI listener that is subscribed before the tracer client connects (handle
1 or 3 in the captures). Its rate while driving should be rate-limited by the reader. **verified on
car**

## Lights: DisplayDayNightDesign is the only usable signal

`DSIGeneralVehicleStatesListener#updateDisplayDayNightDesign(boolean night, int validity)` (needs
`DSIGeneralVehicleStates=full`). The MMI switches to its night design when the headlights are
switched on, and back when they are switched off; in the light-switch captures it toggled with the
switch every time. **verified on car**

It is an **approximation of "lights on"**: there is no low/high/fog distinction, and it reflects the
MMI's display design rather than a lamp state. **inferred**: with the light switch on "auto", it
probably follows the car's light sensor decision.

The other light-related data on the car side are **settings**, not states: coming-home and
leaving-home times, daytime running lights enabled, masked high beam, switch-on sensitivity,
ambient light profile. **verified on car**

## Other DSIGeneralVehicleStates callbacks

- `updateCarVelocityThreshold(boolean)`: true above the HMI's own speed threshold (the one that
  locks some menus while driving). Several sibling `*VelocityThreshold` callbacks (BT bonding,
  browser, TV, messaging, ...) flip at the same moment. **verified on car** (drive capture)
- Subscribed by the HMI, signatures **from firmware**, never seen with real values in a capture:
  `updateDimmedHeadlight`, `updateReverseGear`, `updateVehicleStandstill`, `updateParkingBrake`, and
  `updateTankInfo {0 fuelWarning, 1 fuelLevelState, 2 fuelWarningSecondary}` (fuel reserve
  warning). `hamib` maps them; they stay unknown on the test car.

## Climate, drive select, tyres, settings

- `DSICarAirConditionListener#updateAirconSystemOnOffRow1(boolean)`: Climatronic front row on/off;
  both values seen. **verified on car**
- `updateAirconAC` (A/C compressor flag): `AirconMasterViewOptions.airconAC` is NOT_EXISTING in
  every capture, with the engine running too, and the update is always invalid (`int:2`). Not
  available on this car. **verified on car**
- Set temperatures (`updateAirconTempZone1..4`, `AirconTemp {tempValue, tempUnit}`) and seat
  heating / ventilation (`updateAirconSeatHeaterZone1..6`, `...SeatVentilationZone1..6`): every
  zone view option (`AirconZoneViewOptions`: temperature, blower, distribution, seats) is
  NOT_EXISTING, and no capture has a valid `updateAirconTempZone`. Not available on this car.
  **verified on car**
- `AirconMasterConfiguration`: 3 zones. Of the master view options only factory reset,
  automatic air recirculation, heater and the blower compensation for voice and phone exist;
  of row 1 only `systemOnOffRow`. **verified on car**
- `DSICarDrivingCharacteristicsListener#updateCharismaActiveProfile(int)`: Audi drive select profile,
  `CHARISMAPROFILES_*` 1 comfort, 2 auto, 3 dynamic, 4 offroad/allroad, 5 efficiency, 6 sport/race,
  7 individual, ..., 255 none. Value 2 seen. Enum **from firmware**, value **verified on car**.
- `DSICarComfortListener#updateRDKTireDisplay`: tyre pressure monitoring, `{0 wheelStates {FL, FR, RL,
  RR, spare, collectedState}, 1 wheelPressures {unit, FL..spare}, 2 requiredWheelPressures,
  3 wheelTemperatures {unit, FL..spare}}`. `RDKConfiguration.systemType = 1` (direct, sensor-based)
  per the enum. **from firmware**
  - The HMI subscribes it at start-up, like the rest of the car data: the tyre component
    (`AbstractRDKComponent`) does not follow the screens. **from firmware**. In the drive captures
    the values arrived when the owner opened the tyre-pressure menu, with no new subscription;
    whether the car sends them only then or only when they change is not known, so a reader keeps
    the last reading. **verified on car**
  - `RDKViewOptions`: `tireDisplay`, `pressureChanged`, `actualState`, `actualPressure`,
    `actualTemperature` exist; `residualBatteryLifetime` (sensor batteries) and `requiredPressure`
    are NOT_EXISTING. **verified on car**
  - With the menu open while driving: states `0:0:0:0:5:0` (FL, FR, RL, RR ok, spare unknown),
    pressures `0:28:28:26:26:32768` = unit 0 (bar per `PRESSUREUNIT_*`) and values in **0.1 bar**
    (2.8 / 2.8 / 2.6 / 2.6 bar), temperatures `0:16:15:14:14:-60` in °C. Wheel order FL, FR, RL, RR
    per the owner. **verified on car**
  - 32768 (0x8000) for a pressure and -60 for a temperature mean "no value" (the spare wheel, and
    every wheel with the car parked). **verified on car**
  - `wheelStates` use the 25-value `RDKWHEELSTATE_*` enum (0 ok, 1 not displayed, 5 unknown, ...).
    **from firmware**. `hamib` publishes the per-wheel pressures, temperatures and states, and the
    summary `collectedState`.
- Door locking, wiper, pre-sense, lane assist, efficiency assist, parking system: the callbacks seen
  are **settings** (unlocking mode, auto lock, rain sensor, warning time, ...), not states. PDC
  distances are `$` while PDC is off; scale unknown. **verified on car**

## Who subscribes what

The tracer shows only what the stock HMI subscribes to ([dsitracer.md](dsitracer.md#the-tracer-is-passive)).
In the HMI's Car application every function is a component (`AbstractCarComponent`). When the
component starts and its DSI service appears, it subscribes its attributes; the subscriptions
then stay for as long as the HMI runs, across ignition cycles. **from firmware**. In the captures
every `setNotification` comes in the HMI start-up burst; none appears later, also with menus
opened while driving. **verified on car**

Opening a screen adds nothing for the data in this document: only five components follow the
screen state (auxiliary heater, drive select, manual speed warning, interior lights, seats), and
the tyre and climate components are not among them. **from firmware**

A component exists only if its bit in the MMI coding (Car Function Adaptations,
`de.audi.atip.sysapp.carcoding.CarFuncAdap`, 56 channels) is set. **from firmware**. The ones
that matter here:

| Channel | Constant | HMI component | DSI data it would subscribe |
|---|---|---|---|
| 9 | `CAR_FUNCTION_AUXILIARY_HEATING` | `AuxheaterComponentEvo` | `DSICarAuxHeaterCooler` (parking heater) |
| 18 | `CAR_FUNCTION_OIL_LEVEL` | `OilLevelComponentEvo` | `OilLevelData` |
| 36 | `CAR_FUNCTION_BCME` | `BCmEVehicleDataComponentEvo`, `ConsumerDisplayComponentEvo` | efficiency program: MidFrequent view options, `DSICarEco` BCmE |
| 52 | `CAR_FUNCTION_SPORT_HMI` | `SportComponentEvo`, `SportKombiComponentEvo` | `DynamicVehicleInfoHighFrequent`, `SemiStaticVehicleData`, oil temperature |
| 53 | `CAR_FUNCTION_AD_BLUE` | `AdBlueComponentEvo` | `VehicleInfoViewOptions`, `DynamicVehicleInfoSCR` |

On the test car only the oil level component of this table is active: none of the others'
attributes is subscribed in any capture. **verified on car** (absence), coding state
**inferred**.

## Not available on the test car

"NOT_EXISTING" = the view option that the car sends to the MMI says the feature does not exist.
The values below stay in the cluster: the car does not provide them to the MMI, with the engine
running too.

| Item | Evidence | Tag |
|---|---|---|
| Doors, locks, windows, theft warning | `DoorLockingViewOptions`: message, lockStatus, windowStatus, theftWarning = NOT_EXISTING. Only lock *settings* exist. | verified on car |
| Outside temperature | BC view option NOT_EXISTING, also through the HMI module's own subscription of `BCViewOptions` (`view_outside_temp=0`); `updateBCOutsideTemperature` (subscribed) = `$`, invalid | verified on car |
| Engine oil temperature | view option NOT_EXISTING, also through the module's subscription (`view_oil_temp=0`), `BCFISAdditionalConfiguration.oilTemp = 0`; `updateBCOilTemperatureValue` invalid | verified on car |
| Coolant temperature | view option NOT_EXISTING, also through the module's subscription (`view_coolant_temp=0`), `coolantTemp = 0`; `updateBCCoolantTemperature` is not even subscribed; no other DSI struct carries it | verified on car |
| Current consumption, "since refuelling" (cycle) values, refuel volume | NOT_EXISTING, also while driving; updates `$`, invalid | verified on car |
| Interior temperature | no DSI field for it | from firmware |
| Seat heating and ventilation, climate set temperatures, A/C compressor flag | zone view options and `airconAC` NOT_EXISTING; updates invalid | verified on car |
| Headlight low/high/fog, daytime running lights, ACC | MidFrequent fields always 0 (see above); only night design usable | verified on car |
| Engine speed / vehicle speed (`DynamicVehicleInfoHighFrequent`) as values | their view options exist: `engineSpeed` and `vehicleSpeed` are state 2 (normal) in `DynamicVehicleInfoHighFrequentViewOptions` (attribute 12, subscribed by the HMI module). The data attribute (14) is not subscribed by the stock HMI (its Sport and driving school components are not active on this car); the HMI module 0.9 subscribes it only in short windows for [engine running](#engine-running) and publishes no speed | view options verified on car, values not yet seen |
| Torque / boost (`DynamicVehicleInfoHighFrequent`), `SemiStaticVehicleData` | the interfaces exist, but their HMI components (Sport, driving school) are not active on this car, so the passive tracer never shows them | verified on car (absence), layout from firmware, coding inferred |
| Battery voltage | MidFrequent field 16 always 0.0; its view option (`DynamicVehicleInfoMidFrequentViewOptions` field 15 `batteryVoltage`) is NOT_EXISTING through the HMI module's active subscription (`view_batt_voltage=0`) | verified on car |
| Start/stop state | `DSICarEco` `StartStopViewOptions` and `updateStartStopState`, subscribed by the HMI module: both arrive with the validity flag *invalid* (`ssview_valid=2`, `startstop_valid=2`) | verified on car |
| BCmE consumption (efficiency program) | `DSICarEco` `BCmEViewOptions` and `updateBCmEConsumption`, subscribed by the HMI module: both invalid (`bcmeview_valid=2`, `bcme_valid=2`); MMI coding channel 36 | verified on car |
| 12 V state of charge | no DSI field; only the energy management level (`BEMState`) | from firmware |

**AdBlue** exists in DSI as `DSICarVehicleStates` attribute 18 (`ATTR_DYNAMICVEHICLEINFOSCR`),
`updateDynamicVehicleInfoSCR(DynamicVehicleInfoSCR, int)`, with its availability in attribute 11
(`VehicleInfoViewOptions {0 drvSchoolSystem, 1 scrInfo}`). It is **not** in the table above: the
car delivers it, but the stock HMI on this car does not subscribe it (the component that would,
`AdBlueComponentEvo`, needs MMI coding channel 53), so neither attribute appears in any tracer
capture. The HMI module (jar 0.8) subscribes both and writes them to `/tmp/hamib_extra`; hamib
publishes them as `adblue_*` (daemon/README.md, "AdBlue"). First values, ignition on, engine off:
`scrInfo` state 2 (normal), data valid, range 4000 (`rangeUnit` 0 = km), level 45, refill
min = max = 6.00, tank volume 12.00 (`volumeUnit` 2 = litre), status 0 (init). **verified on
car** (delivery), values not yet compared with the cluster.
Layout (**from firmware**): `DynamicVehicleInfoSCR {0 range, 1 rangeUnit, 2 level (byte),
3 refillLevelMin (float), 4 refillLevelMax (float), 5 tankVolume (float), 6 volumeUnit,
7 status}`, with `SCRSTATE_*` 0 init, 1 normal, 2/3/7 warnings, 4 system error, 5 tilt, 6 frozen.
The stock component shows km for `rangeUnit` 0 and miles for 1, gallons for `volumeUnit` 4, and
turns `level` into tank segments with the thresholds 0/16/33/50/66/83/100 (12 l tank, 6
segments) or 0/8/16/25/33/41/50/58/66/75/83/91/100 (24 l, 12 segments) (**from firmware**): so
`level` is a percent, **inferred** (consistent with 45 % of a 12 l tank and 6 l to refill; the
car shows no level to compare with).

## Engine running

There is no low-rate "engine running" signal on this car. Checked in the K3346 classes (`javap`
of the converted image: listener methods, struct fields, constants) and in the saved captures
(`capture1`, ignition on with the engine off, against `capture2_engine`, engine running at a
standstill; plus the light, climate and drive captures):

| Candidate | Finding | Tag |
|---|---|---|
| `DSICarVehicleStatesListener` (15 `update*`) | no engine state. `OilLevelData.warnings` has `OILLEVELWARNINGS_RUNNINGENGINE` (8), but it is 4 (OK) in `capture2_engine` with the engine running, as with the engine off | from firmware, verified on car |
| `DynamicVehicleInfoMidFrequent` (22 fields, subscribed by the stock HMI) | no engine field; between the engine-off and the engine-running captures only the gearbox oil temperature, the brake and the selector differ | verified on car |
| `DSIPowerManagementListener` | `ClampSignal {clampS, clamp15, clampX, clamp50}`: ignition and starter (`clamp50` = cranking only); `PowerManagementState` 1 with the ignition on; `BEMState`. The stock `PowerEventDispatcher` and `Navigation` use only the clamps. No capture has an engine start with `DSIPowerManagement` traced, but nothing in the API says "running" | from firmware |
| `DSIGeneralVehicleStatesListener` (25 methods) | standstill, reverse gear, parking brake, velocity thresholds, day/night design; no engine state (`TLOSTARTSTOPINFO_*` belong to the traffic-light setter `setTLOData`) | from firmware |
| `DSICarEcoListener` | `updateStartStopState` (`STARTSTOPSTATE_*`) and its view options: subscribed by the HMI module, both arrive *invalid* on this car | verified on car |
| `DSICarKombiListener` (~100 methods) | trip computer, service, HUD, displays: no engine state. Indirect only: while idling, `updateBCShortTermAverageConsumption1` (unit km/l) drops every ~30 s (fuel used, no distance); the "since start" time ticks once a minute with the engine off too. Too slow and only at a standstill | verified on car |
| `DSICarDrivingCharacteristicsListener`, `DSICarComfortListener` | drive select (`CHARISMAFUNCTIONS_ENGINESTARTSTOP` is a profile setting), suspension, tyres, locks, wipers, brakes: settings, no engine state | from firmware |
| `DSICarHybridListener` | `HybridEnergyFlowState.iCEState` (combustion engine state) exists, for hybrids; the interface is not traced, no stock component subscribes it on this car | from firmware, inferred not available |
| `DynamicVehicleInfoHighFrequent` (`DSICarVehicleStates` attribute 14) | `engineSpeed` (int, rpm; a published log of the stock Sport page shows 699 at idle). View option state 2 on the test car (HMI module, attribute 12). The stock users (`SportComponentEvo`, `AbstractDrivingSchoolComponent`, `AbstractAddInfoTADComponent`) draw gauges from each update; there is no throttle on the Java side, so the rate is set by the native service and is not known from the firmware | from firmware, view option verified on car |

So `engine_running` comes from `engineSpeed`, sampled by the HMI module 0.9 in short windows
(0.6 s, at most 1.5 s, every `engine_period` = 4 s by default) to bound the extra DSITracer
lines: running at >= 400 rpm, stopped at <= 100 rpm, the previous state in between. Details:
[hmi_module/README.md](../../hmi_module/README.md#engine-sampler),
[daemon/README.md](../../daemon/README.md#engine-running). The thresholds, the update rate (the
module logs the updates per window) and the behaviour at a stall are to be checked in the car.
**inferred** until then.

Other trains and other cars may well differ: a car with door status on the infotainment bus, or an
HMI build that subscribes the high-frequent data, would show more. Check the view options first.
