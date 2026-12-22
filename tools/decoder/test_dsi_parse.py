#!/usr/bin/env python3
"""Unit tests for dsi_parse.py and dsi_sensors.py.

    python -I test_dsi_parse.py -v

The capture tests read the VIN-masked fixtures in ../../daemon/tests/fixtures/ and the
daemon's map ../../daemon/conf/ha_sensors.map (the single copy of the map in this repo).
No capture content (and never the VIN) is copied into this file.
"""
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dsi_parse as P  # noqa: E402
import dsi_sensors as S  # noqa: E402

DAEMON = os.path.join(HERE, "..", "..", "daemon")
CAP_DIR = os.path.join(DAEMON, "tests", "fixtures")
CAP1 = os.path.join(CAP_DIR, "capture1.txt")
CAP_LONG = os.path.join(CAP_DIR, "capture_long.txt")
MAP = os.path.join(DAEMON, "conf", "ha_sensors.map")
HAVE_CAPS = os.path.exists(CAP1) and os.path.exists(CAP_LONG)

# Field counts of the firmware classes (lsd.jxe ROM class layouts). If the trace ever
# shows a different count, the firmware changed and the field indices must be rechecked.
EXPECTED_FIELDS = {
    "org.dsi.ifc.global.CarBCDistance": 3,
    "org.dsi.ifc.global.CarBCSpeed": 3,
    "org.dsi.ifc.global.CarBCTime": 2,
    "org.dsi.ifc.global.CarBCConsumption": 3,
    "org.dsi.ifc.global.CarBCCurrentRange": 3,
    "org.dsi.ifc.global.CarViewOption": 2,
    "org.dsi.ifc.carkombi.BCTankLevel": 2,
    "org.dsi.ifc.carkombi.BCShortTermGeneralData": 3,
    "org.dsi.ifc.carkombi.BCLongTermGeneralData": 3,
    "org.dsi.ifc.carkombi.SIAServiceData": 5,
    "org.dsi.ifc.carkombi.SIAOilInspection": 5,
    "org.dsi.ifc.carkombi.BCViewOptions": 77,
    "org.dsi.ifc.carvehiclestates.KeyData": 3,
    "org.dsi.ifc.carvehiclestates.OilLevelData": 5,
    "org.dsi.ifc.carvehiclestates.DynamicVehicleInfoMidFrequent": 22,
    "org.dsi.ifc.carcomfort.RDKTireDisplayData": 4,
    "org.dsi.ifc.carcomfort.RDKWheelStates": 6,
}


def walk(v):
    yield v
    if isinstance(v, P.Struct):
        for f in v.fields:
            yield from walk(f)
    elif isinstance(v, P.Array):
        for f in v.items:
            yield from walk(f)


class TestValues(unittest.TestCase):
    def test_scalars(self):
        self.assertEqual(P.parse_value("int:5"), P.Scalar("int", 5, "5"))
        self.assertEqual(P.parse_value("int:-3").value, -3)
        self.assertEqual(P.parse_value("boolean:1").value, 1)
        self.assertEqual(P.parse_value("byte:0").value, 0)
        self.assertIsNone(P.parse_value("$"))

    def test_string_is_base64(self):
        v = P.parse_value("java.lang.String:SGVsbG8gQXVkaQ==")
        self.assertEqual(v.value, "Hello Audi")
        self.assertEqual(v.raw, "SGVsbG8gQXVkaQ==")

    def test_struct_nested(self):
        v = P.parse_value("{a.b.Outer:1:{a.b.Inner:2:-60}:$:{int[]:4:5}}")
        self.assertIsInstance(v, P.Struct)
        self.assertEqual(v.name, "Outer")
        self.assertEqual(v.fields[0], 1)
        self.assertEqual(v.fields[1].fields, [2, -60])
        self.assertIsNone(v.fields[2])
        self.assertEqual(v.fields[3].items, [4, 5])
        self.assertEqual(P.resolve_path(v, "1.1"), -60)
        self.assertEqual(P.resolve_path(v, "3.0"), 4)
        with self.assertRaises(KeyError):
            P.resolve_path(v, "1.5")
        with self.assertRaises(KeyError):
            P.resolve_path(v, "0.0")

    def test_arrays(self):
        self.assertEqual(P.parse_value("{int[]}"), P.Array("int", []))
        self.assertEqual(P.parse_value("{int[]:1:13:14}").items, [1, 13, 14])
        v = P.parse_value("{x.Foo[]:{x.Foo:0:5}:{x.Foo:1:3}}")
        self.assertEqual(v.elem_type, "x.Foo")
        self.assertEqual([i.fields for i in v.items], [[0, 5], [1, 3]])

    def test_empty_struct(self):
        self.assertEqual(P.parse_value("{x.Empty}"), P.Struct("x.Empty", []))

    def test_malformed(self):
        for bad in ("{x.Foo:1", "{x.Foo:1}}", "{x.Foo:1}x", "{:1}", "int", "{x.Foo:{y:1}2}"):
            with self.assertRaises(P.ParseError, msg=bad):
                P.parse_value(bad)

    def test_bits(self):
        self.assertEqual(P.double_bits(4685091304483323904), 170295.0)
        self.assertEqual(P.float_bits(1108869120), 38.0)
        self.assertAlmostEqual(P.float_bits(1096181350), 13.4, places=5)

    def test_roundtrip_format(self):
        s = "{a.b.Outer:1:{a.b.Inner:2:-60}:$:{int[]:4:5}:{int[]}}"
        self.assertEqual(P.format_value(P.parse_value(s), full=True), s)
        self.assertEqual(P.format_value(P.parse_value(s)), "{Outer:1:{Inner:2:-60}:$:{int[]:4:5}:{int[]}}")


class TestLines(unittest.TestCase):
    LINE = ("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#59423"
            "|{org.dsi.ifc.carkombi.BCTankLevel:1:60}|int:1\r\n")

    def test_line(self):
        t = P.parse_line(self.LINE)
        self.assertEqual((t.n, t.method, t.ts), (27, "updateBCTankLevel1", 59423))
        self.assertEqual(t.iface_short, "DSICarKombiListener")
        self.assertEqual(t.key, "DSICarKombiListener#updateBCTankLevel1")
        self.assertTrue(t.is_update)
        self.assertEqual(t.validity, 1)
        self.assertEqual(t.args[0].fields, [1, 60])

    def test_no_args_and_banner(self):
        self.assertIsNone(P.parse_line("TelnetAppender v1.0 (1 active connections)\r\n"))
        self.assertIsNone(P.parse_line("\r\n"))
        t = P.parse_line("0#org.dsi.ifc.x.DSIX#setHMIIsReady#47116|boolean:1")
        self.assertIsNone(t.validity)
        t = P.parse_line("0#org.dsi.ifc.x.DSIX#ping#1")
        self.assertEqual(t.args, [])

    def test_truncated_line(self):
        with self.assertRaises(P.ParseError):
            P.parse_line("5#a.DSIXListener#updateX#1|{a.Foo:1:{a.Bar:2")
        # lenient iterator skips it
        lines = ["5#a.DSIXListener#updateX#1|{a.Foo:1:{a.Bar:2\n", self.LINE]
        self.assertEqual(len(list(P.iter_lines(lines))), 1)

    def test_mask(self):
        t = P.parse_line("21#org.dsi.ifc.carvehiclestates.DSICarVehicleStatesListener#updateVINData#1"
                         "|java.lang.String:WFhYWFhYWFhYWFhYWFhYWFg=|int:1")
        m = P.mask_line(t)
        self.assertNotIn("WFhY", m.raw)
        self.assertNotIn("XXXX", P.format_value(m.args[0]))
        self.assertEqual(m.validity, 1)


@unittest.skipUnless(HAVE_CAPS, "captures not present")
class TestCaptures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines = {}
        for path in (CAP1, CAP_LONG):
            with open(path, "r", encoding="utf-8", newline="") as fh:
                raw = fh.readlines()
            cls.lines[path] = (raw, list(P.iter_lines(raw, strict=True)))

    def test_every_line_parses_and_roundtrips(self):
        for path, (raw, parsed) in self.lines.items():
            trace_raw = [r for r in raw if r[:1].isdigit()]
            self.assertEqual(len(parsed), len(trace_raw), path)
            for r, t in zip(trace_raw, parsed):
                rest = r.rstrip("\r\n").split("|", 1)
                if len(rest) == 2:
                    again = "|".join(P.format_value(a, full=True) for a in t.args)
                    self.assertEqual(again, rest[1], t.key)

    def test_field_counts_match_firmware(self):
        seen = set()
        for _raw, parsed in self.lines.values():
            for t in parsed:
                for a in t.args:
                    for v in walk(a):
                        if isinstance(v, P.Struct) and v.cls in EXPECTED_FIELDS:
                            self.assertEqual(len(v.fields), EXPECTED_FIELDS[v.cls], v.cls)
                            seen.add(v.cls)
        self.assertEqual(seen, set(EXPECTED_FIELDS))

    def _first(self, path, key):
        return next(t for t in self.lines[path][1] if t.key == key)

    def test_known_values(self):
        k = "DSICarKombiListener#"
        t = self._first(CAP1, k + "updateBCTotalDistance")
        self.assertEqual(P.double_bits(t.args[0].fields[1]), 170295.0)
        t = self._first(CAP1, k + "updateBCCurrentRange1")
        self.assertEqual(t.args[0].fields, [1, 520, 0])
        t = self._first(CAP1, k + "updateBCTankLevel1")
        self.assertEqual(t.args[0].fields, [1, 60])
        t = self._first(CAP1, k + "updateSIAServiceData")
        self.assertEqual(t.args[0].fields, [2, 11200, 0, 3, 26])
        t = self._first(CAP1, k + "updateBCOutsideTemperature")
        self.assertIsNone(t.args[0])
        self.assertEqual(t.validity, 2)

    def test_key_data_at_ignition_off(self):
        vals = [t.args[0].fields for p in (CAP1, CAP_LONG) for t in self.lines[p][1]
                if t.key == "DSICarVehicleStatesListener#updateKeyData"]
        self.assertEqual(vals[0], [3, 3, 1])
        self.assertEqual(vals[-1], [3, 3, 0])

    def test_vin_never_printed(self):
        out = io.StringIO()
        sys_stdout, sys.stdout = sys.stdout, out
        try:
            P.main([CAP1])
        finally:
            sys.stdout = sys_stdout
        # The fixtures are already masked (base64 "MASKED"); this checks that the CLI masks
        # the updateVINData payload again instead of printing it.
        vin_raw = [t.args[0].raw for t in self.lines[CAP1][1] if t.method == "updateVINData"]
        self.assertTrue(vin_raw)
        vin_out = [ln for ln in out.getvalue().splitlines() if "updateVINData" in ln]
        self.assertTrue(vin_out)
        for ln in vin_out:
            for r in vin_raw:
                self.assertNotIn(r, ln)
                self.assertNotIn(P.parse_value("java.lang.String:" + r).value, ln)


class TestSensorMap(unittest.TestCase):
    def test_map_loads(self):
        lines = S.load_map(MAP)
        ids = {sl.sensor_id for sl in lines}
        for sid in ("ignition", "odometer", "range", "fuel_level", "oil_change_due_km",
                    "inspection_due_days", "trip_long_avg_consumption"):
            self.assertIn(sid, ids)
        ign = next(sl for sl in lines if sl.sensor_id == "ignition")
        self.assertTrue(ign.is_binary)
        self.assertFalse(next(sl for sl in lines if sl.sensor_id == "odometer").is_binary)

    def test_bad_map_lines(self):
        for bad in ("X#update 1 id int - - - ",            # too few columns
                    "Xupdate 1 id int - - - Name",          # no '#'
                    "X#update a.1 id int - - - Name",       # bad path
                    "X#update 1 id frob - - - Name",        # unknown transform
                    "X#update 1?0 id int - - - Name"):      # bad guard
            with tempfile.NamedTemporaryFile("w", suffix=".map", delete=False, encoding="utf-8") as fh:
                fh.write(bad + "\n")
            try:
                with self.assertRaises((S.MapError, ValueError), msg=bad):
                    S.load_map(fh.name)
            finally:
                os.unlink(fh.name)

    def test_transforms(self):
        a0 = P.parse_value("{x.SIA:3:800:0:3:26}")
        self.assertEqual(S.apply_transforms(800, a0, [("int", ""), ("neg_if", "0=3")]), -800)
        self.assertEqual(S.apply_transforms(800, a0, [("neg_if", "0=2")]), 800)
        self.assertEqual(S.apply_transforms(1098068787, a0, [("float_bits", ""), ("recip", "100"), ("round", "2")]), 6.58)
        self.assertIsNone(S.apply_transforms(0, a0, [("recip", "100")]))
        self.assertEqual(S.apply_transforms(2, a0, [("enum", "1=a,2=b")]), "b")
        self.assertEqual(S.apply_transforms(9, a0, [("enum", "1=a,2=b")]), "9")
        self.assertEqual(S.apply_transforms(1, a0, [("bool", "")]), "ON")
        self.assertEqual(S.format_state(170295.0), "170295")
        self.assertEqual(S.format_state(None), "unavailable")

    def test_hamib_extensions(self):
        a0 = P.parse_value("{x.T:1:-58}")
        self.assertIsNone(S.apply_transforms(-58, a0, [("int", ""), ("na_le", "-50")]))
        self.assertEqual(S.apply_transforms(43, a0, [("int", ""), ("na_le", "-50")]), 43)
        self.assertIsNone(S.apply_transforms(255, a0, [("na_ge", "255")]))
        self.assertEqual(S.apply_transforms("SGVsbG8=", a0, [("b64", "")]), "Hello")
        self.assertIsNone(S.apply_transforms("not base64!", a0, [("b64", "")]))
        body = ("X#updateA 1 odo int km distance - Odometer @slow\n"
                "X#updateB 1 temp int|na_le:-50 C temperature - Gearbox temp\n")
        with tempfile.NamedTemporaryFile("w", suffix=".map", delete=False, encoding="utf-8") as fh:
            fh.write(body)
        try:
            lines = S.load_map(fh.name)
        finally:
            os.unlink(fh.name)
        self.assertEqual((lines[0].name, lines[0].slow), ("Odometer", True))
        self.assertEqual((lines[1].name, lines[1].slow), ("Gearbox temp", False))
        lines = S.parse_lines(["X#updateA - a int L - - Tank @slow @diag",
                               "X#updateA - b int L - - Tank two @diag @slow",
                               "X#updateA - c int L - - Not@diag"])
        self.assertEqual([(sl.name, sl.slow, sl.diag) for sl in lines],
                         [("Tank", True, True), ("Tank two", True, True), ("Not@diag", False, False)])
        body = "X#updateT 2 turn enum:0=off,1=left|hold:1500 - enum - Turn\n"
        with tempfile.NamedTemporaryFile("w", suffix=".map", delete=False, encoding="utf-8") as fh:
            fh.write(body + "X#updateT 2 bad int|hold:0 - - - Bad\n")
        try:
            with self.assertRaises(S.MapError):
                S.load_map(fh.name)
            with open(fh.name, "w", encoding="utf-8") as fw:
                fw.write(body)
            sl = S.load_map(fh.name)[0]
        finally:
            os.unlink(fh.name)
        self.assertEqual((sl.hold_ms, sl.transforms), (1500, [("enum", "0=off,1=left")]))

    def test_vin_method_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".map", delete=False, encoding="utf-8") as fh:
            fh.write("DSICarVehicleStatesListener#updateVINData - vin raw - - - VIN\n")
        try:
            with self.assertRaises(S.MapError):
                S.load_map(fh.name)
        finally:
            os.unlink(fh.name)

    def test_daemon_map_uses_slow(self):
        lines = S.load_map(MAP)
        self.assertTrue(next(sl for sl in lines if sl.sensor_id == "odometer").slow)
        self.assertFalse(next(sl for sl in lines if sl.sensor_id == "fuel_level").slow)

    def test_first_matching_line_wins(self):
        body = ("X#updateC 1?2=1 cons float_bits|round:1 km/L - - C\n"
                "X#updateC 1?2=0 cons float_bits|recip:100|round:1 km/L - - C\n")
        with tempfile.NamedTemporaryFile("w", suffix=".map", delete=False, encoding="utf-8") as fh:
            fh.write(body)
        try:
            out = io.StringIO()
            st = S.run(fh.name, [
                "1#a.X#updateC#1|{a.C:1:1096181350:1}|int:1",       # 13.4 km/l
                "1#a.X#updateC#2|{a.C:1:1089392212:0}|int:1",       # 7.4627 l/100km
                "1#a.X#updateC#3|{a.C:1:1089392212:5}|int:1",       # unknown unit
                "1#a.X#updateC#4|$|int:2"], out=out)
            # ts 2 converts 7.46 l/100km back to 13.4 km/l: unchanged, so nothing printed
            self.assertEqual(out.getvalue().split(),
                             ["1", "cons=13.4", "km/L", "3", "cons=unavailable", "km/L"])
            self.assertEqual(st["cons"], "unavailable")
        finally:
            os.unlink(fh.name)

    @unittest.skipUnless(HAVE_CAPS, "captures not present")
    def test_capture1_final_state(self):
        with open(CAP1, "r", encoding="utf-8", newline="") as fh:
            st = S.run(MAP, fh, final=True, out=io.StringIO())
        # capture1 has no ClampSignal line (the tracer only sends it on change), so the
        # "ignition" sensor never appears here; see test_capture6_clamp_signal.
        self.assertNotIn("ignition", st)
        expect = {
            "odometer": "170295", "range": "520", "fuel_level": "60",
            "trip_short_distance": "15.6", "trip_short_avg_speed": "8", "trip_short_time": "122",
            "trip_long_distance": "1497.3", "trip_long_avg_speed": "38", "trip_long_time": "2349",
            "trip_short_avg_consumption": "15.2", "trip_long_avg_consumption": "13.4",
            "oil_change_due_km": "-800", "oil_change_due_days": "-26",
            "inspection_due_km": "11200", "inspection_due_days": "-26",
            "oil_level_status": "ok", "active_key": "1", "drive_select": "auto",
            "gear_selector": "P", "climate_on": "OFF", "oil_refill_volume": "1",
        }
        for k, v in expect.items():
            self.assertEqual(st.get(k), v, k)
        # view option NOT_EXISTING on the test car: commented out in the map
        self.assertNotIn("climate_ac", st)

    @unittest.skipUnless(HAVE_CAPS, "captures not present")
    def test_long_capture_ignition_off(self):
        with open(CAP_LONG, "r", encoding="utf-8", newline="") as fh:
            st = S.run(MAP, fh, final=True, out=io.StringIO())
        self.assertEqual(st["ignition_reason"], "kl15_off")
        self.assertEqual(st["active_key"], "0")

    @unittest.skipUnless(os.path.exists(os.path.join(CAP_DIR, "capture6_lightswitch.txt")),
                         "capture6 not present")
    def test_capture6_clamp_signal(self):
        # ClampSignal: off 0:0:0:0, then on 1:1:0:0 (terminal 15 = ignition).
        out = io.StringIO()
        with open(os.path.join(CAP_DIR, "capture6_lightswitch.txt"), "r",
                  encoding="utf-8", newline="") as fh:
            st = S.run(MAP, fh, out=out)
        seq = [ln.split()[1] for ln in out.getvalue().splitlines()
               if ln.split()[1].startswith("ignition=")]
        self.assertEqual(seq[:2], ["ignition=OFF", "ignition=ON"])
        self.assertEqual(st["ignition"], "ON")


if __name__ == "__main__":
    unittest.main()
