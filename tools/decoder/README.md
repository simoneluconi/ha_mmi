# DSITracer decoder: Audi MHI2 car data to Home Assistant

Decoder spec and reference decoder for the text stream of the stock **DSITracer**
(telnet `TelnetAppender`) in the MHI2 HMI of an Audi A4 B9 2.0 TDI, firmware K3346.
Offline tools, built from captures taken on the test car. No contact with the
car or with Home Assistant.

The full list of published sensors, with confidence and notes, is
[`docs/SENSORS.md`](../../docs/SENSORS.md); the map itself is
[`daemon/conf/ha_sensors.map`](../../daemon/conf/ha_sensors.map) (the only copy in this
repository). Research notes by topic: [`docs/research/`](../../docs/research/README.md).

| File | What it is |
|---|---|
| `dsi_parse.py` | Line and argument parser (nested structs, arrays, `$`, base64 strings). CLI pretty-printer that masks the VIN. |
| `dsi_sensors.py` | Reference implementation of `ha_sensors.map`: capture in, sensor state changes out. The C daemon behaves the same. Accepts the hamib extensions (`na_le`, `na_ge`, `b64`, `hold`, trailing `@slow` / `@diag`) and refuses VIN methods. |
| `test_dsi_parse.py` | Unit tests (synthetic lines plus the VIN-masked captures in `daemon/tests/fixtures/`). `python -I test_dsi_parse.py -v` |
| `j9_romdump.py` | Dumps field layouts, constants and listener methods from the HMI's `lsd.jxe` (you need your own copy, pulled from your own unit; it is not part of this repository). Source of every field name below. |

Python 3.8+, standard library only. Examples (from this folder):

    python -I dsi_parse.py ../../daemon/tests/fixtures/capture1.txt --updates --grep Kombi
    python -I dsi_sensors.py ../../daemon/conf/ha_sensors.map ../../daemon/tests/fixtures/capture_long.txt
    python -I dsi_sensors.py ../../daemon/conf/ha_sensors.map ../../daemon/tests/fixtures/capture1.txt --final
    python -I j9_romdump.py <path-to-your>/lsd.jxe org/dsi/ifc/carkombi/SIA

**Privacy.** `updateVINData` carries the VIN as a base64 string. `dsi_parse.mask_line()`
replaces it, the CLI tools print it masked, and the tests check that neither the base64
nor the decoded VIN appears in the output. The daemon's map loader refuses VIN methods and
its parser ignores them.

## How the field meanings are established

1. **Firmware class layouts (main source).** The tracer prints struct fields in Java
   declaration order, without names. `lsd.jxe` (the HMI's Java image, an IBM
   J9 `rom.classes`) still holds every `org.dsi.ifc.*` class with field names, field types and
   the `static final` constants (enums). `j9_romdump.py` reads them. Example:
   `CarBCDistance = {int distanceValueState, double distanceValue, int distanceUnit}`, and
   `CarConstants.DISTANCEUNIT_KM = 0`.
   The `lsd.jxe` used here comes from firmware P3241; the test car runs K3346, whose `lsd.jxe`
   has the same `org/dsi/**` and Car application classes (fields, constants, listener methods).
   For every struct in the captures the field count matches the P3241 layout (`test_field_counts_match_firmware`).
   If a firmware update changes a layout, that test fails.
2. **Values and their changes** in the captures from the test car, at standstill and while
   driving (odometer, trip arithmetic, ignition off and on, selector, gears, tyres).
3. **Public VAG knowledge** where the firmware gives no unit. For example, the cluster's
   service-interval display (SIA) counts km and days.

Confidence tags used below and in the map:
- **verified**: field name and unit/enum from the firmware, and the value is consistent with the car;
- **likely**: field name from the firmware, but the unit or the exact meaning comes from
  one observation or from convention;
- **unknown**: we only have the field name, or not even that.

## Line format

    <n>#<interface>#<method>#<ts>|<arg1>|<arg2>...      (CRLF)

- `n`: **listener handle** (verified). `DSIxxx#setNotification({int[]:attrs}|int:<n>)` registers
  listener `n` for the given attribute IDs, and the matching `update*` lines carry the same `n`.
  The same update often arrives once per subscribed listener (e.g. `updateBCViewOptions` on
  n = 4, 15, 25, 27), so de-duplicate by value.
- `interface`: `org.dsi.ifc.<svc>.DSI<Svc>` = HMI to service (requests: `setNotification`,
  `setHMIIsReady`, setters); `...DSI<Svc>Listener` = service to HMI (`update*`, `response*`,
  `acknowledge*`). The map uses the short name, e.g. `DSICarKombiListener#updateBCTankLevel1`.
- `ts`: milliseconds, monotonic, likely the HMI uptime (capture1 starts at 47 s).
- The first line of a connection is a banner, `TelnetAppender v1.0 (1 active connections)`.

### Arguments

| Text | Parsed as | Notes |
|---|---|---|
| `$` | `None` | null / value not available |
| `int:5`, `boolean:1`, `byte:0` | `Scalar(type, int)` | booleans are 0/1 |
| `java.lang.String:<base64>` | `Scalar` with decoded text (`raw` keeps the base64) | only the VIN in the captures |
| `{pkg.Class:f1:f2:{...}}` | `Struct(cls, fields)` | fields untyped, declaration order |
| `{int[]:1:2}`, `{int[]}`, `{pkg.X[]:{pkg.X:..}:..}` | `Array(elem_type, items)` | |

Inside structs, fields carry no type: `int`/`boolean` print as decimals, **`float` prints
as its IEEE-754 int bits**, **`double` as its long bits** (Java `Float.floatToIntBits` /
`Double.doubleToLongBits`). Example: `CarBCSpeed:1:1108869120:0` gives speed 38.0;
`CarBCDistance:1:4685091304483323904:0` gives 170295.0. No struct in the captures holds a string.

### Update validity

`update*` methods end with `int:<flag>`: `DSIListener.ATTRVALIDFLAG_UNKNOWN=0`, `VALID=1`,
`INVALID=2` (verified, firmware). An invalid update usually carries `$` or a placeholder.
Many BC structs also have their own state field: `BCVALUESTATE_INVALID=0, VALID=1, MAX=2,
NOT_CALCULATED=3, INIT=4, NOT_SUPPORTED=5`. Example: `updateBCShortTermAverageConsumption2`
is valid at the update level but its struct state is 0, value 6554 (junk). The map guards on both.

### View options: what exists in this car

Every feature has a `CarViewOption {state, reason}` (verified, `CarConstants`):
- state `0` NOT_EXISTING, `1` NOT_ACCESSIBLE, `2` NORMAL_OPERATION;
- reason `0` normal, `1` error, `2` **KL15** (ignition off), `3` speed, `4` engine,
  `5` bus not active, `6` system off, ... (39 values).

State 0 means the car does not have the feature or does not offer it to the MMI.
Relevant findings, the same in capture1 (ignition on, engine off) and capture2 (engine running):
- `BCViewOptions` (77 fields): exist = currentRange1, totalDistance, short-term and long-term
  general + average consumption 1, lifeTips, tankLevel1, menu resets, speedWarning,
  factory reset. **Not existing**: currentConsumption, cycle ("since refuelling"), outside
  temperature, oil temperature, coolant temperature, refuel volume, indications, vehicle
  state list, total range, max values. `BCConfiguration.fisAdditionalConfiguration` has
  `oilTemp`, `coolantTemp` and `refuelVolume` = 0.
- `DoorLockingViewOptions`: **message, lockStatus, windowStatus, theftWarning = NOT_EXISTING**.
  Doors, locks and windows are not reported to the MMI on this car. Only lock *settings* exist.
- `RDKViewOptions` (tyres): tireDisplay, pressureChanged, actualState, actualPressure,
  actualTemperature exist; residualBatteryLifetime and requiredPressure do not.
  `RDKConfiguration.systemType = 1` = DIRECT (sensor-based) per the enum.
- `AirconMasterViewOptions`: only factory reset, automatic air recirculation, heater and the
  blower compensation for voice/phone exist; **airconAC = NOT_EXISTING**. Row 1: only system
  on/off (NOT_ACCESSIBLE, reason 6, with the system off). Every zone view option (temperature,
  blower, distribution, seat heating) is NOT_EXISTING.

## Field meanings

Index = 0-based position in the struct (= map field path).

### DSICarKombiListener (trip computer, service intervals)

| Method | Fields | Meaning, confidence |
|---|---|---|
| `updateBCTotalDistance` | `CarBCDistance {0 state, 1 value(double), 2 unit}` | Odometer, 170295 km. **verified** (unit 0 = KM) |
| `updateBCCurrentRange1` | `CarBCCurrentRange {0 state, 1 value(int), 2 unit}` | Range of the primary engine, 520 km. **verified** |
| `updateBCCurrentRange2` | same | Secondary engine, 0. `BCConfiguration.secondaryEngineType = 0` (not installed). verified |
| `updateBCTankLevel1` | `BCTankLevel {0 state, 1 tankLevelValue}` | Fuel level, 60 = **60 %** (owner reads 60 % on the cluster; 60 l would exceed the 54-58 l tank). **verified** |
| `updateBCTankLevel2` | same | Secondary tank (none), 0 |
| `updateBCShortTermGeneral` | `BCShortTermGeneralData {0 distance: CarBCDistance, 1 speed: CarBCSpeed{state, float, unit}, 2 timeValue: CarBCTime{state, int}}` | "Since start" memory: 15.6 km, 8 km/h, 121 min. **verified**: time is in minutes, since 15.6 km / 121 min = 7.7 km/h, and the counter ticks once per ~60 s (121, 122, 123). |
| `updateBCLongTermGeneral` | `BCLongTermGeneralData`, same layout | "Long-term" memory: 1497.3 km, 38 km/h, 2348 min. 1497.3 / 39.1 h = 38.3. **verified** |
| `updateBCShortTermAverageConsumption1` / `LongTerm...1` | `CarBCConsumption {0 state, 1 value(float), 2 unit}` | 15.2 / 13.4 with **unit 1 = KMPL (km/l)** (`CONSUMPTIONUNIT_LP100KM=0, KMPL=1, ...`). Equals 6.6 / 7.5 l/100 km. **verified** (unit follows the MMI display setting) |
| `...AverageConsumption2` | same | Secondary engine: state 0, value 6554 = junk |
| `updateBCCurrentConsumption1/2`, `updateBCCycleAverageConsumption1/2`, `updateBCOutsideTemperature`, `updateBCOilTemperatureValue`, `updateBCRefuelVolume1/2`, `updateBCComfortPowerConsumption` | `$` + `int:2` | Subscribed but not available on this car: view options NOT_EXISTING, with the engine running too. Temperatures use `CarBCTemperature {state, float value, unit}`; refuel volume `BCRefuelVolume {state, int value, unit}`. `updateBCCoolantTemperature` is not subscribed at all. **verified** |
| `updateSIAOilInspection` | `{0 distanceStatus, 1 distance, 2 distanceUnit, 3 timeStatus, 4 time}` | **Oil change** service: `3:800:0:3:26` = overdue by 800 km and by 26 days. Status enum **verified** (`SIADISTANCESTATUS_/SIATIMESTATUS_`: 0 undefined, 1 not calculated, 2 SERVICE_IN = due in, 3 SERVICE_AGO = overdue). km **verified**; days **likely** (no unit field; VAG SIA counts days). Oil change vs inspection naming is **likely**. |
| `updateSIAServiceData` | same | **Inspection**: `2:11200:0:3:26` = due in 11200 km, but overdue by 26 days. **likely**; to be confirmed against MMI > Car > Service intervals (open question 7). |
| `updateBCViewOptions` | 76 × CarViewOption + `BCConfiguration` | Feature availability. `BCConfiguration.primaryEngineType = 6` = PETROL_DIESEL (diesel), verified. Index 4 (totalDistance) follows the ignition (see [Power state](#power-state-car-switched-off)). |
| `updateSIAViewOptions` | 3 × CarViewOption | (2,0) on, (1,2) at ignition off |
| `updateBCSpeedWarning` | `{state(bool), speedValue, speedUnit}` | Speed warning setting: off |
| `updateBCLifeTipsDisplay` | boolean | Setting |

### DSICarVehicleStatesListener

| Method | Fields | Meaning, confidence |
|---|---|---|
| `updateKeyData` | `KeyData {0 targetValue, 1 actualValue, 2 activeKey}` | `3:3:1` with ignition on, `3:3:0` at the same ms as ignition off. activeKey = recognised key, **likely** the key number (personalisation), 0 = none. target/actual = 3: **unknown** (perhaps `SERVICEKEYID_SK2 = 3`). |
| `updateOilLevelData` | `OilLevelData {0 level, 1 refillVolume{value, unit}, 2 warnings, 3 oilsystem(bool), 4 bargraph(bool)}` | warnings 4 = `OILLEVELWARNINGS_OILOK` **verified** (enum: 0 min, 1 underfill, 2 overfill, 3 sensor error, 4 ok, 5 check oil, 6 tilt, 7 not under hot running conditions, 8 running engine, 9 not defined, 10 not available, 11 system error). refill `8:2` = **1.0 l**: the HMI's refill table (`AbstractOilLevelComponent.oilRefill`) runs from 0 l to 3.875 l in 0.125 l steps indexed by `value`, and unit 2 = `VOLUMEUNIT_LITER` (constant **verified**, scale **likely**). level 8: the HMI turns it into bar graph segments, scale **unknown**. |
| `updateDynamicVehicleInfoMidFrequent` | 22 fields, see below | Arrives on an HMI listener (handle 1 or 3 in the captures) that is already subscribed before the captures start. |
| `updateVINData` | String (base64) | VIN. **Never publish.** |
| `updateKeyViewOption`, `updateOilLevelViewOption`, `updateVINViewOption` | CarViewOption | After ignition off: (1,1) error once the bus sleeps, briefly (2,0) again at 221 s (car woke, e.g. a door), then (1,1). Not a clean ignition signal. |

`DynamicVehicleInfoMidFrequent` (field names and enums verified from firmware):
`0 coastingIsActive, 1 gearboxOilTemperature, 2 blinkingState (0 off, 1 left, 2 right, 3 both),
3 currentGear, 4 recommendedGear, 5 clutch, 6 acceleratorKickDown, 7 driverIsBraking, 8 aCCIsActive,
9 automaticGearShiftTransMode (0 none, 1 P, 2 R, 3 N, 4 D, 5 S, 6 M tap, 7 M brief, 8 E, 9 B, 10 MS, 11 S+, 12 MS+, 13 offroad),
10 recuperationLevel, 11 hdcColor, 12 hdcSpeed(float), 13 edsDisplay, 14 valetParkingState, 15 highwayBlinkingState,
16 batteryVoltage(float), 17 lowBeamHeadlightIsActive, 18 highBeamHeadlightIsActive, 19 fogLightFrontIsActive,
20 fogLightRearIsActive, 21 daytimeRunningLightIsActive`.
Observed:
- field 1 gearbox oil: 43, then 42 three minutes after ignition off (°C, **likely**); -58 for a
  moment after start (capture3), so the map treats ≤ -50 as not available;
- field 9 selector: 1 = P with brake pressed, then 3 = N with brake still pressed, then 1 = P with
  brake released (capture1); moving the lever with the brake pressed gave 1, 4, 3, 2, 3, 4, 5, 1 =
  P, D, N, R, N, D, S, P (capture5). **verified**. It reads 0 while the car is moving;
- field 7 driverIsBraking: 1 while shifting (capture5). **verified**;
- field 2 blinkingState: toggles 0 ↔ 2 every 400 ms with the indicator on (drive1). **verified**;
- field 3 currentGear: 1 → 2 → 4 → 3 ... while driving, 0 at a stop or in neutral (drive1/3).
  **verified**;
- field 16 batteryVoltage: 0.0 in every update of every capture, while driving too; its view
  option (`DynamicVehicleInfoMidFrequentViewOptions` index 15) is never subscribed, so whether
  the car offers it is **unknown**;
- fields 17..21 (lights) and 8 (ACC): always 0, also with low beam, high beam and fog lights on
  (capture3_lights, owner confirmed). Not the light or ACC states on this car; the map leaves
  them disabled.

Also in the interface but never subscribed in the captures (the daemon only sees what some HMI
component subscribes to, and the components that would are not coded on this car; see
[`docs/research/dsi_fields.md`](../../docs/research/dsi_fields.md#who-subscribes-what)):
`DynamicVehicleInfoHighFrequent` (engineSpeed, vehicleSpeed, accelerations, torque, boost,
accelerator position; Sport component, coding channel 52), `SemiStaticVehicleData`, and
`DynamicVehicleInfoSCR` = attribute 18, `updateDynamicVehicleInfoSCR` (**AdBlue**: `0 range,
1 rangeUnit, 2 level(byte), 3 refillLevelMin(float), 4 refillLevelMax(float), 5 tankVolume(float),
6 volumeUnit, 7 status` with `SCRSTATE_*` 0 init, 1 normal, 2-3 and 7 warnings, 4 system error,
5 tilt, 6 frozen; AdBlue component, coding channel 53).

### DSICarComfortListener

| Method | Meaning, confidence |
|---|---|
| `updateRDKTireDisplay` | `RDKTireDisplayData {0 wheelStates{FL, FR, RL, RR, spare, collectedState}, 1 wheelPressures{unit, FL, FR, RL, RR, spare}, 2 requiredWheelPressures, 3 wheelTemperatures{unit, FL..spare}}`. Subscribed by the HMI at start-up (the tyre component does not follow the screens); in drive1 the values arrived when the owner opened the tyre-pressure menu, with no new subscription. Parked (capture1): states 1 = NOT_DISPLAYED, spare 5 = UNKNOWN (enum verified, 25 values), pressures 32768 (0x8000) and temperatures -60 = "no value" sentinels. Menu open while driving (drive1): states `0:0:0:0:5:0` (0 = ok), pressures `0:28:28:26:26:32768` = unit 0 (BAR per `PRESSUREUNIT_*`) in **0.1 bar** (2.8 / 2.8 / 2.6 / 2.6 bar), temperatures `0:16:15:14:14:-60` °C; wheel order FL, FR, RL, RR per the owner. **verified** |
| `updateRDKSpeedLimit`, `updateRDKPressureLevel`, `updateRDKDifferentialPressure`, `updateRDKTireSetup*` | Invalid / settings |
| `updateDoorLocking*` (MirrorProtection, ClBootLock, ComfortOpenSettings, UnlockingMode 3 = ALLDOORS, Confirmation, AutoLock, RearBlind) | Comfort **settings**, not states. verified names |
| `updateWiperServicePosition`, `updateWiperRainSensorOnOff`, `updateRGSPreSense*` (warning 3 = LATE), `updateRGSBeltPretensionDataFront`, `updateEasyEntrySteeringColumn` | Settings |

### DSICarAirConditionListener

`updateAirconSystemOnOffRow1(boolean)`: Climatronic front row on/off; false in capture1, both
values seen across the captures (**verified**).
`updateAirconAirCirculationAuto` = true (setting), `updateAirconHeater` = true, valid
(meaning **unknown**: residual heat? heater enabled?), `updateAirconBlowerCompensation {sds, tel}`
(blower lowered for voice and phone, settings). Everything else (AC, MaxAC, EcoAC, TempZone1-4
`AirconTemp {tempValue, tempUnit}`, AirVolumeZone `{airVolume, airVolumeRegulated, airVolumeAuto}`,
AirDistribution, FootwellTemp, seat heater/ventilation distribution, ClimateStyle, Ionisator,
Solar, Synchronisation, SteeringWheelHeater) is `int:2`, with the engine running too: the view
options of the A/C flag and of every zone item (set temperature, blower, distribution, seat
heating) are NOT_EXISTING, and no capture has a valid `updateAirconTempZone`.
`AirconMasterConfiguration`: 3 zones.

### DSICarDrivingCharacteristicsListener (Audi drive select = "Charisma")

`updateCharismaActiveProfile(int)` = 2 = `CHARISMAPROFILES_AUTO_NORMAL` (**likely**; enum 1 comfort,
2 auto, 3 dynamic, 4 offroad/allroad, 5 efficiency, 6 sport/race, 7 individual, ..., 255 none).
`updateCharismaProgButton`, `updateCharismaListUpdateInfo`, `updateCharismaContent`: menu plumbing.

### DSICarLightListener, DSICarEcoListener, DSICarDriverAssistanceListener, DSICarParkingSystemListener

- Light: only **settings** (coming home 20 s, leaving home 60 s, daytime lights on, masked high beam,
  switch-on sensitivity, ambient light profile values). The light fields of
  `DynamicVehicleInfoMidFrequent` stay 0; the only light-state signal is the MMI night design
  (`DSIGeneralVehicleStatesListener#updateDisplayDayNightDesign`, below).
- Eco: `updateEASystem` (efficiency assist on), `updateEAFreeWheeling` (coasting on): settings.
- Driver assistance: `updateHCAInterventionStyle` 1 = TORQUEVIBRATION, `updateMKESystemOnOff`: settings.
- Parking: `updatePDCDistanceValuesFront/Rear {left, leftMiddle, rightMiddle, right}` and
  `Left/Right {front, frontMiddle, rearMiddle, rear}`: `$` with PDC off. Scale **unknown**.
- `DSICarSeat`, `DSICarAuxHeaterCooler`: never subscribed in any capture. The parking heater
  component needs MMI coding channel 9; probably no parking heater on this car.

### DSIPowerManagementListener, DSIGeneralVehicleStatesListener

Traced with `DSIPowerManagement=full` and `DSIGeneralVehicleStates=full`. Details and enums:
[`docs/research/dsi_fields.md`](../../docs/research/dsi_fields.md).

- `updateClampSignal`: `ClampSignal {0 clampS, 1 clamp15, 2 clampX, 3 clamp50}`; off `0:0:0:0`,
  on `1:1:0:0` (capture6). Terminal 15 is the ignition (below). **verified**
- `updatePowerManagementState(int, int, int)`: `POWERSTATE_*`; `2|7|1` at ignition off, `1|7|1` on.
  **verified**
- `updateBEMState(int)`: battery energy management level, `BEMSTATE_*` (0..4 = `BEMSTATE_0..4`,
  5 = `BEMSTATE_7`, 6 = `BEMSTATE_21`, **verified** constants). One engine-off capture showed
  `int:6`. Meaning of each level **likely** (stages of the energy management's shutdown).
- `updateDisplayDayNightDesign(boolean)`: MMI night design; toggles with the light switch
  (capture5/6). The only light-state signal on this car, an approximation of "lights on".
  **verified**
- `updateCarVelocityThreshold(boolean)`: true above the HMI's speed threshold; the sibling
  `*VelocityThreshold` callbacks (BT bonding, browser, TV, messaging, ...) flip at the same moment
  (drive1). **verified**
- `updateDimmedHeadlight`, `updateReverseGear`, `updateVehicleStandstill`, `updateParkingBrake`,
  `updateTankInfo {fuelWarning, fuelLevelState, fuelWarningSecondary}`: subscribed, never seen with
  a value. **unknown**

The full inventory of the `update*` methods in capture1 and the long capture is in the appendix.

## Power state: "car switched off"

**The ignition is terminal 15: `DSIPowerManagementListener#updateClampSignal`, field `1`
(`clamp15`).** Off = `0:0:0:0`, on = `1:1:0:0` (capture6). It is only sent on change, so a reader
that connects mid-drive does not know the ignition until the next transition. `hamib` uses it as
its power trigger (sensor `ignition`); see [`docs/HOW_IT_WORKS.md`](../../docs/HOW_IT_WORKS.md#power-rules).

**Indirect signal: `DSICarKombiListener#updateBCViewOptions`, field `4` (totalDistance view
option).**
- `{state 2, reason 0}` = ignition on;
- `{state 1, reason 2}` = ignition off: `VIEWOPTIONREASON_KL15`, terminal 15 = ignition.

At ignition off (ts 189311-189366 in the long capture) **every existing** view option of
these services (Wiper, IntLight, ExtLight, Charisma, LDW/HCA, MKE, RGS, DoorLocking, EA, BC, SIA)
switched from (2,0) to NOT_ACCESSIBLE with reason KL15 within 55 ms. The reason code says *why*, and its
name is literally the ignition terminal. BCViewOptions comes from the cluster, which is awake
whenever the ignition is on, and the HMI always subscribes it (4 listeners). In capture6 field 4
follows ClampSignal both ways: (1,2) about 40 ms after the switch-off, (2,0) about 0.6 s after the
switch-on. The map publishes the reason as `ignition_reason` and keeps the view-option form of
the ignition as a comment.

Secondary signal: `DSICarVehicleStatesListener#updateKeyData` field 2 (`activeKey`) went 1 to 0 in the
same millisecond in the long capture, and goes back to 1 at ignition on (capture3, capture6).
Useful as a cross-check, but its exact meaning is not proven.

Not suitable: Key/VIN/OilLevel view options flap between (1,1) and (2,0) while the car falls asleep
(bus wake-ups), and RDK view options switch to reason 5 = bus not active about 5 s after ignition off.

The telnet stream itself stops when the MMI shuts down (some minutes after ignition off, or
when the car is locked). A reader should treat "socket closed / no line for a while" as car
asleep and keep the last states (the integration never publishes `unavailable` for odometer and
friends while the car is off).

## Sensor map (`ha_sensors.map`)

UTF-8 text (units such as `°C` are UTF-8), one sensor per line, fields separated by spaces or
tabs, and the name is the rest of the line. A line starting with `#` is a comment:

    <interface-short>#<method> <field-path>[?<guard>] <sensor_id> <transforms> <unit|-> <device_class|-> <icon|-> <name with spaces>

hamib extensions (accepted by `dsi_sensors.py` too): the transforms `na_le:<f>` / `na_ge:<f>`
(value ≤ / ≥ f becomes unavailable) and `b64` (base64-decode the value), the timing rule
`hold:<ms>` (a change back to 0/off/false waits `<ms>` after the last other value, e.g. for
blinking turn signals), and optional last tokens after the name, in any order: **`@slow`**
(the daemon pushes changes of that sensor with the regular interval instead of at once) and
**`@diag`** (the daemon's schema marks the entity `diagnostic`). The decoder parses `hold`,
`@slow` and `@diag` but does not apply them (they only affect timing and the schema). Methods that carry the VIN
(`updateVINData`, `updateVIN`, `updateVehicleIdentificationNumber`) are refused by both.

- **key**: `<interface-short>#<method>`, interface without package, exactly as traced,
  e.g. `DSICarKombiListener#updateBCTotalDistance`.
- **field-path**: dot separated 0-based indices into the **first argument** (struct fields or
  array items), e.g. `1` or `0.1`. `-` = the first argument itself (for `int:`/`boolean:` arguments).
  The path must end at a leaf.
- **guard** (optional, after `?`): `cond[&cond...]`, `cond = <path>=<v>[,<v>...]` (decimal
  values, OR within a cond, AND between conds). If a guard fails the sensor is `unavailable`.
  Used for value-state fields (`0=1`) and unit fields (`2=0`), so a changed MMI unit setting can
  never yield a wrong number.
- **transforms**: `step[|step...]` applied left to right:

  | step | effect |
  |---|---|
  | `raw` | unchanged |
  | `int` | integer |
  | `bool` | 0 to `OFF`, else `ON` |
  | `float_bits` | 32-bit int to IEEE float, then rounded to 7 significant digits (`%.7g`) |
  | `double_bits` | 64-bit int to IEEE double (`%.15g`) |
  | `scale:<f>` / `offset:<f>` | multiply / add |
  | `recip:<k>` | `k / x` (x = 0 gives unavailable); km/l from/to l/100km with k = 100 |
  | `round:<n>` | round to n decimals |
  | `neg_if:<path>=<v>[,<v>]` | negate when the field at `path` (in the first argument) equals a value |
  | `enum:<a=b,c=d>` | map; unmapped values pass through as the number |

- **Output**: a float with no fractional part prints as an integer, other floats as `%.10g`.
- **binary_sensor** if the last transform is `bool`, or an `enum` whose targets are only `ON`/`OFF`.
  Everything else is a `sensor`. `device_class enum` sensors take their options from the enum.
- **Several lines may share a sensor_id**: for one update, the first line whose guard holds wins.
  If none holds, the sensor is unavailable. Used for consumption in either MMI unit.
- **Validity**: if the update's trailing flag is not 1, or the first argument is `$`, all sensors
  of that line become `unavailable`.
- Publish on change only (the same update arrives once per listener handle).

### Sensors in the default map, with values from the captures

The complete list (every id, unit, kind, confidence and note) is
[`docs/SENSORS.md`](../../docs/SENSORS.md). The examples here are values from the captures.

| sensor_id | Source | Example | Confidence |
|---|---|---|---|
| `ignition` (binary, power) | ClampSignal[1] (clamp15) | OFF, ON (capture6) | verified |
| `clamp_s` (binary) | ClampSignal[0] (clampS) | OFF, ON (capture6) | likely |
| `mmi_power_state` | PowerManagementState | standby, on | verified |
| `battery_energy_state` | BEMState | bem_21 | likely |
| `ignition_reason` | BCViewOptions[4].reason | normal / kl15_off | verified |
| `active_key` | KeyData.activeKey | 1, 0 | likely |
| `odometer` | BCTotalDistance | 170295 km | verified |
| `range` | BCCurrentRange1 | 520 km | verified |
| `fuel_level` | BCTankLevel1 | 60 % | verified |
| `trip_short_distance` / `_avg_speed` / `_time` | BCShortTermGeneral | 15.6 km / 8 km/h / 121 min | verified |
| `trip_long_distance` / `_avg_speed` / `_time` | BCLongTermGeneral | 1497.3 km / 38 km/h / 2348 min | verified |
| `trip_short_avg_consumption`, `trip_long_avg_consumption` | BC*AverageConsumption1 | 15.2 / 13.4 km/L (L/100km block commented in the map) | verified |
| `oil_change_due_km` / `_days` | SIAOilInspection | -800 km / -26 d (negative = overdue) | km verified, days likely, naming likely |
| `inspection_due_km` / `_days` | SIAServiceData | 11200 km / -26 d | as above |
| `oil_level_status` | OilLevelData.warnings | ok | verified |
| `oil_level` | OilLevelData.level | 8 (raw) | unknown scale |
| `oil_refill_volume` | OilLevelData.refillVolume (× 0.125 l, unit 2 = litre) | 1 L | likely |
| `gearbox_oil_temperature` | MidFrequent[1] | 43 °C | likely |
| `gear_selector` | MidFrequent[9] | P / N | verified |
| `brake_pressed` (binary) | MidFrequent[7] | ON while shifting | verified |
| `turn_signal` | MidFrequent[2] with `hold:1500` | right, then off 1.5 s after the last blink (drive1) | verified |
| `current_gear` | MidFrequent[3] | 1, 2, 4, 3 (drive1/3) | verified |
| `lights_on` (binary) | DisplayDayNightDesign | ON / OFF with the light switch | verified |
| `speed_above_threshold` (binary) | CarVelocityThreshold | ON (drive1) | verified |
| `dimmed_headlight`, `reverse_gear`, `standstill`, `parking_brake`, `fuel_warning`, `fuel_level_state`, `fuel_warning_secondary` | DSIGeneralVehicleStates | never seen | unknown |
| `climate_on` | AirconSystemOnOffRow1 | OFF / ON | verified |
| `drive_select` | CharismaActiveProfile | auto | likely |
| `tyre_state` | RDKTireDisplay.wheelStates.collectedState | not_displayed | likely |
| `tyre_pressure_fl/fr/rl/rr` | RDKTireDisplay.wheelPressures (0.1 bar, 32768 = n/a) | 2.8 / 2.8 / 2.6 / 2.6 bar (drive1) | verified |
| `tyre_temp_fl/fr/rl/rr` | RDKTireDisplay.wheelTemperatures (-60 = n/a) | 16 / 15 / 14 / 14 °C (drive1) | verified |
| `tyre_state_fl/fr/rl/rr` | RDKTireDisplay.wheelStates | ok (drive1) | likely |

Not available on this car (commented out in the map, view option NOT_EXISTING with the engine
running too): outside temperature, engine oil temperature, current consumption, refuel volume,
A/C flag (`climate_ac`), climate set temperature.

Disabled candidates (commented out in the map): low beam, high beam, front and rear fog lights,
daytime running lights and ACC (the MidFrequent fields stay 0), battery voltage (always 0.0),
AdBlue range (not subscribed by the stock HMI), PDC distance. Enable one only after a capture
shows real values.

Left out on purpose: lock, wiper, light and assistance *settings* (they change only in the
menu), PDC distances (very chatty, and PDC is only active while parking), the VIN.

Check against the captures: `python -I dsi_sensors.py ../../daemon/conf/ha_sensors.map ../../daemon/tests/fixtures/capture1.txt --final`
(asserted in `test_capture1_final_state`).

## Open questions

The best evidence is a capture from HMI start, through a drive of 10+ minutes with a stop, to
ignition off. Opening MMI screens adds no subscription (the HMI subscribes its car data at
start-up), but it lets you compare the values on screen with the stream.

1. **View options**: do they report reason 4 (engine) with the ignition on and the engine off?
2. **Temperatures**: is gearbox oil temp °C? (Outside, engine oil and coolant temperature are
   NOT_EXISTING on this car, with the engine running too.)
3. **Trip computer**: does the trip `timeValue` stop counting with ignition off? When does
   "short term" reset (Audi: after 2 h off)?
4. **Update rate** of `DynamicVehicleInfoMidFrequent` while driving (the daemon pushes `@slow`
   fields with the regular interval). batteryVoltage stays 0.0 while driving; its view option
   (attribute 13) is never subscribed.
5. **AdBlue (SCR)**, **engine speed / vehicle speed (HighFrequent)**: the stock HMI subscribes
   them only when MMI coding channels 53 (AdBlue) and 52 (Sport) are set. Does the car deliver
   them?
6. **Doors, locks, windows**: NOT_EXISTING in the view options. A capture where a door is opened
   with the ignition on would close the question for DSI on this car.
7. **Service intervals**: compare oil change "-800 km / -26 days" and inspection "11200 km / -26 days"
   with the MMI service screen; confirm days, and which struct is oil vs inspection.
8. **Oil level**: meaning of `level 8` (MMI oil level bar), and the refill reading `8 × 0.125 l =
   1.0 l` against the MMI oil level screen.
9. **KeyData** targetValue/actualValue (3/3): test with a second key.
10. **Climate**: meaning of `updateAirconHeater`.
11. **Firmware**: the K3346 `lsd.jxe` has the same `org/dsi/**` and Car application classes as
    P3241 (fields, constants and listener methods); untested classes could still differ.

## Appendix: every `update*` method seen

n = count in capture1 / long capture. validity = trailing flag(s) seen. View-option methods carry
one `CarViewOption {state, reason}` per feature of that service (struct sizes in brackets).

View options: `DSICarKombiListener#updateBCViewOptions` [77], `#updateSIAViewOptions` [3];
`DSICarVehicleStatesListener#updateKeyViewOption`, `#updateOilLevelViewOption`, `#updateVINViewOption` [single];
`DSICarComfortListener#updateRDKViewOptions` [15], `#updateDoorLockingViewOptions` [27], `#updateWiperViewOptions` [8], `#updateRGSViewOptions` [11];
`DSICarAirConditionListener#updateAirconViewOptionsMaster` [33], `#updateAirconViewOptionsRow1` [8], `#updateAirconViewOptionsRow2` [8], `#updateAirconViewOptionsRow3` [`$`];
`DSICarLightListener#updateExtLightViewOptions` [16], `#updateIntLightViewOptions` [30];
`DSICarDriverAssistanceListener#updateLDWHCAViewOptions` [7], `#updateMKEViewOptions` [2];
`DSICarEcoListener#updateEAViewOptions` [5];
`DSICarDrivingCharacteristicsListener#updateCharismaViewOptions` [26], `#updateSuspensionControlViewOptions` [`$`].

| interface#method | n | validity | example first argument (short class names) |
|---|---|---|---|
| DSICarKombiListener#updateBCTotalDistance | 1/0 | 1 | `{CarBCDistance:1:4685091304483323904:0}` |
| DSICarKombiListener#updateBCCurrentRange1 | 2/0 | 1 | `{CarBCCurrentRange:1:520:0}` |
| DSICarKombiListener#updateBCCurrentRange2 | 1/0 | 1 | `{CarBCCurrentRange:1:0:0}` |
| DSICarKombiListener#updateBCTankLevel1 | 1/0 | 1 | `{BCTankLevel:1:60}` |
| DSICarKombiListener#updateBCTankLevel2 | 1/0 | 1 | `{BCTankLevel:1:0}` |
| DSICarKombiListener#updateBCShortTermGeneral | 2/1 | 1 | `{BCShortTermGeneralData:{CarBCDistance:1:4624971637328130867:0}:{CarBCSpeed:1:1090519040:0}:{CarBCTime:1:121}}` (then 122, 123) |
| DSICarKombiListener#updateBCLongTermGeneral | 2/0 | 1 | `{BCLongTermGeneralData:{CarBCDistance:1:4654300010487427891:0}:{CarBCSpeed:1:1108869120:0}:{CarBCTime:1:2348}}` (then 2349) |
| DSICarKombiListener#updateBCShortTermAverageConsumption1 | 1/0 | 1 | `{CarBCConsumption:1:1098068787:1}` |
| DSICarKombiListener#updateBCShortTermAverageConsumption2 | 1/0 | 1 | `{CarBCConsumption:0:1171049472:1}` |
| DSICarKombiListener#updateBCLongTermAverageConsumption1 | 1/0 | 1 | `{CarBCConsumption:1:1096181350:1}` |
| DSICarKombiListener#updateBCLongTermAverageConsumption2 | 1/0 | 1 | `{CarBCConsumption:0:1171049472:1}` |
| DSICarKombiListener#updateBCCurrentConsumption1 / 2 | 1/0 | 2 | `$` |
| DSICarKombiListener#updateBCCycleAverageConsumption1 / 2 | 1/0 | 2 | `$` |
| DSICarKombiListener#updateBCOutsideTemperature | 1/0 | 2 | `$` |
| DSICarKombiListener#updateBCOilTemperatureValue | 1/0 | 2 | `$` |
| DSICarKombiListener#updateBCRefuelVolume1 / 2 | 1/0 | 2 | `$` |
| DSICarKombiListener#updateBCComfortPowerConsumption | 1/0 | 2 | `$` |
| DSICarKombiListener#updateBCSpeedWarning | 1/0 | 1 | `{BCSpeedWarningSettings:0:0:0}` |
| DSICarKombiListener#updateBCLifeTipsDisplay | 1/0 | 1 | `boolean:1` |
| DSICarKombiListener#updateSIAServiceData | 3/0 | 1 | `{SIAServiceData:2:11200:0:3:26}` |
| DSICarKombiListener#updateSIAOilInspection | 3/0 | 1 | `{SIAOilInspection:3:800:0:3:26}` |
| DSICarVehicleStatesListener#updateKeyData | 2/2 | 1 | `{KeyData:3:3:1}`, long: `{KeyData:3:3:0}` |
| DSICarVehicleStatesListener#updateOilLevelData | 2/0 | 1 | `{OilLevelData:8:{OilLevelRefillVolume:8:2}:4:1:1}` |
| DSICarVehicleStatesListener#updateDynamicVehicleInfoMidFrequent | 3/1 | 1 | `{DynamicVehicleInfoMidFrequent:0:43:0:0:0:0:0:1:0:1:0:0:0:0:0:0:0:0:0:0:0:0}` (+3 variants: selector 3, braking 0, oil 42) |
| DSICarVehicleStatesListener#updateVINData | 3/0 | 1 | *masked* |
| DSICarComfortListener#updateRDKTireDisplay | 1/0 | 1 | `{RDKTireDisplayData:{RDKWheelStates:1:1:1:1:5:1}:{RDKWheelPressures:0:32768:32768:32768:32768:32768}:{RDKWheelPressures:0:0:0:0:0:0}:{RDKWheelTemperatures:0:-60:-60:-60:-60:-60}}` |
| DSICarComfortListener#updateRDKTireSetupTireList | 1/0 | 2 | `$` |
| DSICarComfortListener#updateRDKTireSetupSelectedTire | 1/0 | 2 | `int:0` |
| DSICarComfortListener#updateRDKSpeedLimit | 1/0 | 2 | `int:0` |
| DSICarComfortListener#updateRDKPressureLevel | 1/0 | 2 | `byte:0` |
| DSICarComfortListener#updateRDKDifferentialPressure | 1/0 | 2 | `$` |
| DSICarComfortListener#updateDoorLockingMirrorProtection | 1/0 | 1 | `boolean:1` |
| DSICarComfortListener#updateDoorLockingClBootLock | 1/0 | 1 | `boolean:0` |
| DSICarComfortListener#updateDoorLockingComfortOpenSettings | 1/0 | 1 | `{DoorLockingComfortOpenSettings:1:1:1:1:0:0}` (driverWindow, codriverWindow, driverRearWindow, codriverRearWindow, sunRoof, rearBlind) |
| DSICarComfortListener#updateDoorLockingRearBlind | 1/0 | 2 | `$` |
| DSICarComfortListener#updateDoorLockingAutoLock | 1/0 | 2 | `int:0` |
| DSICarComfortListener#updateDoorLockingUnlockingMode | 1/0 | 1 | `int:3` |
| DSICarComfortListener#updateDoorLockingConfirmation | 1/0 | 1 | `boolean:1` |
| DSICarComfortListener#updateWiperServicePosition | 1/0 | 1 | `boolean:0` |
| DSICarComfortListener#updateWiperRainSensorOnOff | 1/0 | 2 | `boolean:0` |
| DSICarComfortListener#updateRGSPreSenseSystem | 1/0 | 1 | `boolean:1` |
| DSICarComfortListener#updateRGSPreSenseWarning | 1/0 | 1 | `int:3` |
| DSICarComfortListener#updateRGSBeltPretensionDataFront | 1/0 | 2 | `$` |
| DSICarComfortListener#updateEasyEntrySteeringColumn | 1/0 | 2 | `boolean:0` |
| DSICarAirConditionListener#updateAirconBlowerCompensation | 1/0 | 1 | `{AirconBlowerCompensation:0:0}` |
| DSICarAirConditionListener#updateAirconSystemOnOffRow1 | 1/0 | 1 | `boolean:0` |
| DSICarAirConditionListener#updateAirconSystemOnOffRow2 | 1/0 | 2 | `boolean:0` |
| DSICarAirConditionListener#updateAirconAirCirculationAuto | 1/0 | 1 | `boolean:1` |
| DSICarAirConditionListener#updateAirconHeater | 1/0 | 1 | `boolean:1` |
| DSICarAirConditionListener#updateAirconAC, EcoAC, MaxAC, IndirectVentilation, FrontWindowHeaterAuto, Solar, RearControlFondPlus | 1/0 | 2 | `boolean:0` |
| DSICarAirConditionListener#updateAirconSynchronisation, SteeringWheelHeater | 1/0 | 2 | `$` |
| DSICarAirConditionListener#updateAirconAirCirculationSensitivity | 1/0 | 2 | `int:0` |
| DSICarAirConditionListener#updateAirconTempZone1..4, AirVolumeZone1..4, AirDistributionZone1..4 | 1/0 each | 2 | `$` |
| DSICarAirConditionListener#updateAirconFootwellTempZone1..4, ClimateStyleZone1..4, IonisatorZone1..4 | 1/0 each | 2 | `int:0` |
| DSICarAirConditionListener#updateAirconSeatHeaterDistributionZone1..4, SeatVentilationDistributionZone1..4 | 1/0 each | 2 | `int:0` |
| DSICarLightListener#updateExtLightDaylight | 1/0 | 1 | `boolean:1` |
| DSICarLightListener#updateExtLightMaskedHighBeam | 1/0 | 1 | `boolean:1` |
| DSICarLightListener#updateExtLightSwitchOnSensitivity | 1/0 | 1 | `int:1` |
| DSICarLightListener#updateExtLightComingHome | 1/0 | 1 | `{TimeState:20:1}` (time, state) |
| DSICarLightListener#updateExtLightLeavingHome | 1/0 | 1 | `{TimeState:60:1}` |
| DSICarLightListener#updateExtLightAdaptive, GlidingSystem, HeadLightSystem, Tourist, LaserLight | 1/0 each | 2 | `boolean:0` |
| DSICarLightListener#updateIntLightIlluminationProfile1 | 1/0 | 1 | `int:60` |
| DSICarLightListener#updateIntLightIlluminationProfile2..8 | 1/0 each | 2 | `int:0` |
| DSICarLightListener#updateIntLightIlluminationSet2 / Set3 / Set4 | 1/0 each | 1 | `int:0` / `int:100` / `int:100` |
| DSICarLightListener#updateIntLightIlluminationSet1, Set5..8 | 1/0 each | 2 | `int:0` |
| DSICarLightListener#updateIntLightActiveProfile, RGBColorListTotalNumberOfElements | 1/0 each | 2 | `int:0` |
| DSICarLightListener#updateIntLightRGBColorListUpdateInfo, AmbientLightColor, ContourLightColor, Brightness | 1/0 each | 2 | `$` |
| DSICarParkingSystemListener#updatePDCDistanceValuesFront, Left, Rear, Right | 1/0 each | 2 | `$` |
| DSICarDriverAssistanceListener#updateHCAToleranceLevel | 1/0 | 2 | `int:0` |
| DSICarDriverAssistanceListener#updateHCAInterventionStyle | 1/0 | 1 | `int:1` |
| DSICarDriverAssistanceListener#updateMKESystemOnOff | 1/0 | 1 | `boolean:0` |
| DSICarEcoListener#updateEASystem | 1/0 | 1 | `boolean:1` |
| DSICarEcoListener#updateEAPedalJerk | 1/0 | 2 | `boolean:0` |
| DSICarEcoListener#updateEAFreeWheeling | 1/0 | 1 | `boolean:1` |
| DSICarDrivingCharacteristicsListener#updateCharismaActiveProfile | 1/0 | 1 | `int:2` |
| DSICarDrivingCharacteristicsListener#updateCharismaListUpdateInfo | 1/0 | 1 | `{CharismaListUpdateInfo:255:1:1:0:56}` |
| DSICarDrivingCharacteristicsListener#updateCharismaProgButton | 2/0 | 1 | `{CharismaProgButton:1:0:0:0:0}`, then all 0 |
| DSICarDrivingCharacteristicsListener#updateCharismaContent | 1/0 | 1 | `int:0` |

Non-update lines seen: `setNotification`, `setHMIIsReady`, `setAirconHMIIsReady`, `requestCharismaList`,
`setCharismaProgButton`, `setRGSLocalHazardInformation`, `setCarMenuState(boolean:0)` (after ignition
off: Car menu closed), and listener `acknowledgeCharismaPopup`, `responseCharismaListWithOptionMask`.

Sources for the SIA km/days convention:
[Skoda Superb manual, service interval display](https://www.manualslib.com/manual/865823/Skoda-Superb.html?page=52),
[vis4vag, Kombi SIA adaptation channels](https://diagnostics.vis4vag.com/en/skoda/citigo-aa/a-3880-17-dashboard-kombi-ev-kombiudsmm9rm10-a05803/o-21-change-to-fixed-oil-change-interval-qi).
