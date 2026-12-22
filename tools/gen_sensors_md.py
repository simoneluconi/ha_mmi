#!/usr/bin/env python3
"""Generate docs/SENSORS.md from daemon/conf/ha_sensors.map.

    python -I tools/gen_sensors_md.py > docs/SENSORS.md

The map is parsed with the reference decoder (tools/decoder/dsi_sensors.py), so the table
always matches what the daemon publishes. Confidence levels and notes live in CONFIDENCE
below; a sensor missing there is listed as "see map". Standard library only.
"""
from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "decoder"))
import dsi_sensors as S  # noqa: E402

MAP = os.path.join(REPO, "daemon", "conf", "ha_sensors.map")

# id -> (confidence, note). verified = field name/unit from the firmware and the value is
# consistent with the test car; likely = one observation or convention; unknown = subscribed,
# never seen with a value on the test car.
CONFIDENCE = {
    "ignition": ("verified", "Terminal 15 from ClampSignal (off 0:0:0:0, on 1:1:0:0). The daemon's power trigger. Shown as the built-in `binary_sensor.<car>_ignition`, no entity of its own."),
    "clamp_s": ("likely", "Terminal S (key present / comfort access), first ClampSignal field."),
    "mmi_power_state": ("verified", "POWERSTATE_*: `on` with the ignition, `standby` after ignition off."),
    "battery_energy_state": ("likely", "Battery energy management level, `BEMSTATE_*` enum (`bem_0`..`bem_4`, `bem_7`, `bem_21`). Rises before the \"battery low, system off\" popup; `bem_21` seen with the engine off."),
    "ignition_reason": ("verified", "Why the trip-computer view is unavailable: `kl15_off` = ignition off."),
    "active_key": ("likely", "Number of the recognised key (personalisation), 0 = none."),
    "odometer": ("verified", ""),
    "range": ("verified", "Range of the primary engine."),
    "fuel_level": ("verified", "Percent, as on the cluster."),
    "trip_short_distance": ("verified", "\"Since start\" memory."),
    "trip_short_avg_speed": ("verified", ""),
    "trip_short_time": ("verified", "Minutes."),
    "trip_long_distance": ("verified", "\"Long-term\" memory."),
    "trip_long_avg_speed": ("verified", ""),
    "trip_long_time": ("verified", "Minutes."),
    "trip_short_avg_consumption": ("verified", "Published in km/L whatever the MMI shows (an L/100km variant is in the map, commented)."),
    "trip_long_avg_consumption": ("verified", "As above."),
    "oil_change_due_km": ("likely", "km verified; \"oil change\" vs \"inspection\" naming likely. Negative = overdue."),
    "oil_change_due_days": ("likely", "Days (no unit field in the struct). Negative = overdue."),
    "inspection_due_km": ("likely", "As oil change."),
    "inspection_due_days": ("likely", "As oil change."),
    "oil_level_status": ("verified", "Warning enum from the firmware."),
    "oil_level": ("unknown", "Raw bargraph value; scale unknown."),
    "oil_refill_volume": ("likely", "Oil to top up: `refillVolume` × 0.125 L (the HMI's refill table, 0 to 3.875 L), guarded on unit 2 = litre. 1 L in the captures."),
    "gearbox_oil_temperature": ("likely", "Reads -58 for a moment after start; values <= -50 are dropped."),
    "gear_selector": ("verified", "P/R/N/D/S/... from the selector lever."),
    "brake_pressed": ("verified", "Sent with the regular pushes only (@slow)."),
    "lights_on": ("verified", "MMI night design. An approximation of \"headlights on\": no low/high/fog distinction."),
    "dimmed_headlight": ("unknown", "Subscribed, never seen on the test car."),
    "reverse_gear": ("unknown", "Subscribed, never seen on the test car."),
    "standstill": ("unknown", "Subscribed, never seen on the test car."),
    "parking_brake": ("unknown", "Subscribed, never seen on the test car."),
    "fuel_warning": ("unknown", "Subscribed, never seen on the test car."),
    "fuel_level_state": ("unknown", "Raw; subscribed, never seen on the test car."),
    "fuel_warning_secondary": ("unknown", "Subscribed, never seen on the test car."),
    "climate_on": ("verified", "Climatronic front row on/off."),
    "drive_select": ("likely", "Audi drive select profile."),
    "tyre_state": ("likely", "Tyre pressure monitoring summary state."),
    "turn_signal": ("verified", "Blinks 0 <-> left/right every 400 ms; the daemon holds the last direction until 1.5 s after the last blink (`hold:1500`)."),
    "current_gear": ("verified", "Engaged gear while driving, 0 at a stop or in neutral."),
    "speed_above_threshold": ("verified", "True above the HMI's own speed threshold (the one that locks some menus while driving)."),
}
for _w, _n in (("fl", "front left"), ("fr", "front right"), ("rl", "rear left"), ("rr", "rear right")):
    _tm = "Subscribed at HMI start; values seen with the tyre menu open (other times unknown). Keeps the last reading."
    CONFIDENCE[f"tyre_pressure_{_w}"] = ("verified", f"{_tm} 0.1 bar units, guarded on unit = bar.")
    CONFIDENCE[f"tyre_temp_{_w}"] = ("verified", _tm)
    CONFIDENCE[f"tyre_state_{_w}"] = ("likely", f"{_tm} RDKWHEELSTATE enum.")


def kind(sl) -> str:
    return "binary_sensor" if sl.is_binary else "sensor"


def source(sl) -> str:
    iface, method = sl.key.split("#", 1)
    iface = iface.replace("Listener", "")
    return f"`{iface}.{method}` [{sl.path}]"


def main() -> int:
    lines = S.load_map(MAP)
    seen, rows = set(), []
    for sl in lines:
        if sl.sensor_id in seen:
            continue
        seen.add(sl.sensor_id)
        rows.append(sl)

    # Commented-out map lines. Those in the map section "not available on this car" (view
    # option NOT_EXISTING) are listed apart from the candidates that a capture may still confirm.
    disabled, not_here = [], []
    section = ""
    with open(MAP, encoding="utf-8") as fh:
        for ln in fh:
            h = re.match(r"#\s*={10,}\s*(.*)$", ln.strip())
            if h:
                section = h.group(1).lower()
                continue
            m = re.match(r"#(DSI\S+#\S+)\s+(\S+)\s+(\S+)\s+\S+\s+\S+\s+\S+\s+\S+\s+(.*)$", ln.strip())
            if m and m.group(3) not in seen and m.group(3) not in [d[0] for d in disabled + not_here]:
                name = m.group(4).replace(" @slow", "")
                dest = not_here if section.startswith("not available") else disabled
                dest.append((m.group(3), name, m.group(1).split("#", 1)[1]))

    out = []
    w = out.append
    w("# Sensors")
    w("")
    w("<!-- Generated by tools/gen_sensors_md.py from daemon/conf/ha_sensors.map. Edit the map or the")
    w("     generator, then run: python -I tools/gen_sensors_md.py > docs/SENSORS.md -->")
    w("")
    w("What the bridge publishes, as tested on **one Audi A4 B9 (MHI2, firmware K3346)**. Other cars")
    w("and firmware may deliver more, less or different values. Every entity belongs to one device")
    w("(the name you gave the car in Home Assistant, e.g. \"Audi A4\"), so `odometer` becomes")
    w("`sensor.audi_a4_odometer`.")
    w("")
    w("Confidence:")
    w("- **verified**: field name and unit/enum from the firmware, and the value matches the car;")
    w("- **likely**: field name from the firmware, unit or exact meaning from one observation or convention;")
    w("- **unknown**: subscribed by the HMI, but never seen with a value on the test car.")
    w("")
    w("Values are only as fresh as the DSITracer stream: the HMI only receives (and the tracer only")
    w("shows) what some HMI component subscribes to. The car components subscribe when they start")
    w("with the HMI, if the MMI coding enables them; opening a screen adds no subscription. `@slow`")
    w("sensors change often while driving; their changes go out with the regular push (every 30 s)")
    w("instead of at once.")
    w("")
    w("| id | name | unit | kind | confidence | source (interface.method [field]) | notes |")
    w("|---|---|---|---|---|---|---|")
    for sl in rows:
        conf, note = CONFIDENCE.get(sl.sensor_id, ("see map", ""))
        unit = sl.unit or ""
        name = sl.name + (" (@slow)" if any(x.slow for x in lines if x.sensor_id == sl.sensor_id) else "")
        w(f"| `{sl.sensor_id}` | {name} | {unit} | {kind(sl)} | {conf} | {source(sl)} | {note} |")
    w("")
    w("Plus the entities the integration adds itself: `binary_sensor.<car>_ignition` (from the push's")
    w("`ignition` field, the same signal as the map's `ignition`), `sensor.<car>_last_seen`,")
    w("`switch.<car>_ssh_tunnel`, `binary_sensor.<car>_tunnel`, and a `device_tracker` when a push")
    w("carries a location. Details: [HOME_ASSISTANT.md](HOME_ASSISTANT.md).")
    w("")
    w("The GPS position does not come from this map (no line feeds the `_gps_*` ids): an HMI module")
    w("reads it from `DSINavigation` and writes it to a file that the daemon sends as `location`, see")
    w("[daemon/README.md](../daemon/README.md#location).")
    w("")
    w("## Not available on the test car")
    w("")
    w("These are **not** delivered to the MMI on the test car, or no source is proven. Better no")
    w("entity than a wrong \"off\":")
    w("")
    w("- **headlight beam states** (low / high / fog / daytime running lights): the fields exist in")
    w("  `DynamicVehicleInfoMidFrequent` but stay 0 with the lights on; `lights_on` (night")
    w("  design) is the only light signal;")
    w("- **not provided to the MMI** (view option NOT_EXISTING, also with the engine running; the")
    w("  cluster keeps them): outside, engine oil and coolant temperature, current consumption,")
    w("  refuel volume, the **A/C compressor flag**, the climate set temperatures, seat heating,")
    w("  interior temperature (no DSI field at all), **doors, locks, windows** (only the lock")
    w("  *settings* exist);")
    w("- **AdBlue** (`DSICarVehicleStates` attribute 18, `updateDynamicVehicleInfoSCR`): exists, but")
    w("  the stock HMI on this car does not subscribe it (its AdBlue component needs MMI coding")
    w("  channel 53); the same holds for engine speed and vehicle speed (`DynamicVehicleInfoHighFrequent`);")
    w("- adaptive cruise control state; battery voltage (0.0 in every capture, availability unverified);")
    w("")
    w("## Disabled lines in the map")
    w("")
    w("Commented out in `daemon/conf/ha_sensors.map`. Not available on the test car (view option")
    w("NOT_EXISTING), kept as reference for other cars:")
    w("")
    for sid, name, method in not_here:
        w(f"- `{sid}`: {name} (`{method}`)")
    w("")
    w("Candidates: enable one only after a capture shows real values")
    w("(see [DEVELOPMENT.md](DEVELOPMENT.md#adding-a-sensor)):")
    w("")
    for sid, name, method in disabled:
        w(f"- `{sid}`: {name} (`{method}`)")
    w("")
    # bytes, so the file has LF line endings on Windows too
    sys.stdout.buffer.write("\n".join(out).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
