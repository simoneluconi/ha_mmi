/*
 * Offline tests of the 0.6 pure logic (any desktop JDK, no stock class): compiled by check.sh with
 * src/local/hamib/hmi/HamibFiles.java and HaMsgWatch.java only.
 *   - popups: HaMsgWatch (new lines only, never the lines present at start, the 5 s rate limit,
 *     several messages -> newest + "(+N)", the off case drops instead of keeping), the popup
 *     text, the hmi.conf switches popups=off / gps=off;
 *   - location: the int -> degrees scale, the line format, km/h, invalid values, the writer
 *     (atomic temp file + rename, in-place fallback), removeOrEmpty for send_location=0;
 *   - 0.8 extra: the hmi.conf switch extra=off, the /tmp/hamib_extra value texts (viewPairs,
 *     floatText); 0.9: engine=off and engine_period (2..60 s, default 4).
 * String "+" is fine here (desktop JDK only).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.util.Hashtable;

public class HaFeaturesTest {
    static int fails = 0, checks = 0;

    static void eq(String what, Object want, Object got) {
        checks++;
        if (want == null ? got != null : !want.equals(got)) {
            fails++;
            System.out.println("FAIL " + what + ": want [" + want + "] got [" + got + "]");
        }
    }

    static void ok(String what, boolean cond) {
        eq(what, Boolean.TRUE, Boolean.valueOf(cond));
    }

    static String file(String... lines) {
        StringBuffer sb = new StringBuffer();
        for (int i = 0; i < lines.length; i++) {
            sb.append(lines[i]).append('\n');
        }
        return sb.toString();
    }

    public static void main(String[] a) throws Exception {
        switches();
        watch();
        location();
        extra();
        System.out.println("0.6/0.8 features (pure): " + checks + " checks, " + fails + " failed");
        System.exit(fails == 0 ? 0 : 1);
    }

    static void switches() {
        eq("popups default on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn(null, "popups")));
        eq("gps default on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("mode=on\n", "gps")));
        eq("popups=off", Boolean.FALSE, Boolean.valueOf(HamibFiles.featureOn("mode=on\npopups=off\n", "popups")));
        eq("gps=off", Boolean.FALSE, Boolean.valueOf(HamibFiles.featureOn("mode=on\ngps = off\n", "gps")));
        eq("popups=off leaves gps on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("popups=off\n", "gps")));
        eq("typo = on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("popups=of\n", "popups")));
        Hashtable st = HamibFiles.parse("show_popups=0\nsend_location=1\nignition=x\n");
        eq("status flag 0", Integer.valueOf(0), Integer.valueOf(HamibFiles.statusFlag(st, "show_popups", 1)));
        eq("status flag 1", Integer.valueOf(1), Integer.valueOf(HamibFiles.statusFlag(st, "send_location", 0)));
        eq("status flag not a number", Integer.valueOf(-1), Integer.valueOf(HamibFiles.statusFlag(st, "ignition", -1)));
        eq("status flag missing", Integer.valueOf(1), Integer.valueOf(HamibFiles.statusFlag(st, "enabled", 1)));
    }

    static void watch() {
        // parsing
        eq("id", "4f2c-uuid", HamibFiles.messageId("123 4f2c-uuid Ciao mondo"));
        eq("id of a malformed line", "nonsense", HamibFiles.messageId("nonsense"));
        eq("popup text", "HA: Porta aperta", HamibFiles.popupText("10 u1 Porta aperta", 0));
        eq("popup text +N", "HA: Terzo è ok (+2)", HamibFiles.popupText("10 u3 Terzo è ok", 2));
        eq("popup text: controls as spaces", "HA: a b", HamibFiles.popupText("1 u a\tb", 0));
        StringBuffer lng = new StringBuffer();
        for (int i = 0; i < 300; i++) {
            lng.append('x');
        }
        String t = HamibFiles.popupText("1 u " + lng, 0);
        eq("popup text: at most 200 chars + ...", 4 + 203 /* "HA: " + 200 chars + "..." */, t.length());

        // baseline: the lines present at start never make a popup
        HaMsgWatch.reset();
        String f0 = file("100 a old one", "101 b old two");
        eq("baseline: 0 new", 0, HaMsgWatch.update(true, f0, false));
        eq("baseline taken", Boolean.TRUE, Boolean.valueOf(HaMsgWatch.hasBaseline()));
        eq("baseline: nothing pending", 0, HaMsgWatch.pending());
        eq("baseline: no popup", null, HaMsgWatch.take(0L, true));
        eq("same file again: 0 new", 0, HaMsgWatch.update(true, f0, false));
        // one new line
        String f1 = file("100 a old one", "101 b old two", "102 c Garage aperto");
        eq("one new line", 1, HaMsgWatch.update(true, f1, false));
        eq("pending id", "c", HaMsgWatch.pendingId());
        eq("popup now", "HA: Garage aperto", HaMsgWatch.take(1000L, true));
        eq("taken id", "c", HaMsgWatch.takenId);
        eq("nothing left", null, HaMsgWatch.take(1001L, true));
        // rate limit: a new line 2 s later waits until 5 s after the last popup
        String f2 = f1 + "103 d Secondo\n";
        eq("second line", 1, HaMsgWatch.update(true, f2, false));
        eq("rate limit: not yet at +2 s", null, HaMsgWatch.take(3000L, true));
        eq("rate limit: wait 3 s", Long.valueOf(3000L), Long.valueOf(HaMsgWatch.gateWait(3000L)));
        String f3 = f2 + "104 e Terzo\n105 f Quarto\n";
        eq("two more meanwhile", 2, HaMsgWatch.update(true, f3, false));
        eq("rate limit: still not at +4.9 s", null, HaMsgWatch.take(5999L, true));
        eq("at +5 s: newest + (+2)", "HA: Quarto (+2)", HaMsgWatch.take(6000L, true));
        eq("taken count", 3, HaMsgWatch.takenCount);
        eq("1 popup per 5 s: next allowed at +11 s", Long.valueOf(5000L), Long.valueOf(HaMsgWatch.gateWait(6000L)));
        // several together -> one popup
        String f4 = f3 + "106 g A\n107 h B\n108 i C\n";
        eq("three together", 3, HaMsgWatch.update(true, f4, false));
        eq("one popup with (+2)", "HA: C (+2)", HaMsgWatch.take(20000L, true));
        // off (show_popups=0 / ignition off): dropped, not shown later
        String f5 = f4 + "109 j Non mostrare\n";
        eq("new while off", 1, HaMsgWatch.update(true, f5, false));
        eq("off: no popup", null, HaMsgWatch.take(40000L, false));
        eq("off: skipped id", "j", HaMsgWatch.skippedId);
        eq("off: skipped count", 1, HaMsgWatch.skippedCount);
        eq("off: not kept for later", null, HaMsgWatch.take(50000L, true));
        // trimming of the oldest lines (daemon keeps 50) does not count as new
        String f6 = file("108 i C", "109 j Non mostrare", "110 k Nuovo");
        eq("trimmed head, one new", 1, HaMsgWatch.update(true, f6, false));
        eq("popup of the trimmed file", "HA: Nuovo", HaMsgWatch.take(60000L, true));
        // partial first line of an 8 KB tail is dropped
        eq("partial tail: no new", 0, HaMsgWatch.update(true, "ial line\n109 j x\n110 k Nuovo\n", true));
        // unreadable file: nothing new; file removed then new lines: new
        eq("unreadable: nothing", 0, HaMsgWatch.update(true, null, false));
        eq("removed: nothing", 0, HaMsgWatch.update(false, null, false));
        eq("recreated: all new", 2, HaMsgWatch.update(true, file("1 x uno", "2 y due"), false));
        eq("recreated: one popup", "HA: due (+1)", HaMsgWatch.take(70000L, true));
        // a clock that goes back opens the gate (never blocks for ever)
        eq("clock back: open", Long.valueOf(0L), Long.valueOf(HaMsgWatch.gateWait(10L)));

        // no file at start: baseline empty, the first line later is new
        HaMsgWatch.reset();
        eq("no file at start", 0, HaMsgWatch.update(false, null, false));
        eq("first line after start", 1, HaMsgWatch.update(true, file("5 z Primo"), false));
        // unreadable at start: no baseline until readable; then the baseline includes it (no popup)
        HaMsgWatch.reset();
        eq("unreadable at start", 0, HaMsgWatch.update(true, null, false));
        eq("no baseline yet", Boolean.FALSE, Boolean.valueOf(HaMsgWatch.hasBaseline()));
        eq("readable later = baseline", 0, HaMsgWatch.update(true, file("5 z Primo"), false));
        eq("baseline: no popup", null, HaMsgWatch.take(0L, true));
    }

    static void location() throws Exception {
        // scale: 2^32 per 360 degrees (NavigationUtilities.degreeToWgs84 / wgs84ToDegree, K3346)
        eq("0", "0.000000", HamibFiles.fixed(HamibFiles.microDegrees(0), 6));
        eq("1 degree = 11930464.7", "1.000000", HamibFiles.fixed(HamibFiles.microDegrees(11930465), 6));
        eq("45 degrees", "45.000000", HamibFiles.fixed(HamibFiles.microDegrees(536870912), 6));
        eq("-90 degrees", "-90.000000", HamibFiles.fixed(HamibFiles.microDegrees(-1073741824), 6));
        eq("180 degrees", "-180.000000", HamibFiles.fixed(HamibFiles.microDegrees(Integer.MIN_VALUE), 6));
        // the stock degreeToWgs84(45.464211) (d*11930464 + m*198841 + (int)(s*3314)) is 542409129;
        // its wgs84ToDegree gives back 45.4642109; v*360/2^32 gives 45.464208 (0.3 m apart)
        eq("stock example 45.464211", "45.464208", HamibFiles.fixed(HamibFiles.microDegrees(542409129), 6));
        eq("stock example 9.190298", "9.190297", HamibFiles.fixed(HamibFiles.microDegrees(109644518), 6));
        eq("negative small", "-0.000084", HamibFiles.fixed(HamibFiles.microDegrees(-1000), 6));
        eq("fixed 1 decimal", "52.3", HamibFiles.fixed(523L, 1));
        eq("fixed negative", "-0.5", HamibFiles.fixed(-5L, 1));
        eq("fix", Boolean.TRUE, Boolean.valueOf(HamibFiles.hasFix(1, 0, 1)));
        eq("no fix: 0/0", Boolean.FALSE, Boolean.valueOf(HamibFiles.hasFix(0, 0, 1)));
        eq("no fix: invalid flag", Boolean.FALSE, Boolean.valueOf(HamibFiles.hasFix(5, 5, 2)));

        String body = HamibFiles.locationBody(542409129, 109644518, 122, 1453, 270, 3, 1536, 12L);
        String line = HamibFiles.locationLine(body, 123456L);
        eq("line format",
                "lat=45.464208 lon=9.190297 alt=122 speed=52.3 heading=270 state=3 ts=123456 fix=1 raw_lat=542409129"
                        + " raw_lon=109644518 raw_speed=1453 rel=1536 hdop=1.2\n", line);
        ok("line: spec part first", line.startsWith("lat=") && line.indexOf(" lon=") > 0 && line.indexOf(" alt=") > 0
                && line.indexOf(" speed=") > 0 && line.indexOf(" heading=") > 0 && line.indexOf(" state=") > 0
                && line.indexOf(" state=") < line.indexOf(" ts="));
        ok("line: one line, ends with newline", line.indexOf('\n') == line.length() - 1);
        String inv = HamibFiles.locationLine(HamibFiles.locationBody(1, 1, 0, 65535, 65535, 0, 0, -1L), 1L);
        ok("invalid speed and heading = -1", inv.indexOf(" speed=-1 ") > 0 && inv.indexOf(" heading=-1 ") > 0);
        ok("body without ts compares", body.equals(HamibFiles.locationBody(542409129, 109644518, 122, 1453, 270, 3,
                1536, 12L)) && body.indexOf("ts=") < 0);

        // writer: temp file in the same directory + rename (atomic), no temp left
        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_loc_test");
        dir.mkdirs();
        File loc = new File(dir, "hamib_location");
        loc.delete();
        ok("write", HamibFiles.writeAtomic(loc.getPath(), line));
        eq("written", line, HamibFiles.readText(loc.getPath()));
        ok("no temp file left", !new File(loc.getPath() + ".hmi.tmp").exists());
        ok("temp file next to the target", new File(HamibFiles.tempPath(loc.getPath())).getParentFile()
                .equals(loc.getParentFile()));
        ok("rewrite", HamibFiles.writeAtomic(loc.getPath(), inv));
        eq("rewritten whole", inv, HamibFiles.readText(loc.getPath()));
        // send_location=0: removed
        ok("removeOrEmpty", HamibFiles.removeOrEmpty(loc.getPath()));
        ok("removed", !loc.exists());
        ok("removeOrEmpty of a missing file", HamibFiles.removeOrEmpty(loc.getPath()));
    }

    /** 0.8: the hmi.conf switch and the /tmp/hamib_extra value texts. */
    static void extra() {
        eq("extra default on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("mode=on\n", "extra")));
        eq("extra=off", Boolean.FALSE, Boolean.valueOf(HamibFiles.featureOn("mode=on\nextra=off\n", "extra")));
        eq("extra=off leaves gps on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("extra=off\n", "gps")));
        eq("gps=off leaves extra on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("gps=off\n", "extra")));
        eq("view pairs", "2/0,0/5,-1/-1", HamibFiles.viewPairs(new int[] {2, 0, 0, 5, -1, -1}));
        eq("view pairs empty", "", HamibFiles.viewPairs(new int[0]));
        eq("view pairs null", "", HamibFiles.viewPairs(null));
        eq("float 12", "12.00", HamibFiles.floatText(12.0f));
        eq("float 5.5", "5.50", HamibFiles.floatText(5.5f));
        eq("float 1.004 rounds down", "1.00", HamibFiles.floatText(1.004f));
        eq("float 0.125 rounds up", "0.13", HamibFiles.floatText(0.125f));
        eq("float negative", "-1.50", HamibFiles.floatText(-1.5f));
        eq("float -0.004 = 0.00", "0.00", HamibFiles.floatText(-0.004f));
        eq("float NaN", "nan", HamibFiles.floatText(Float.NaN));
        eq("float infinite", "nan", HamibFiles.floatText(Float.POSITIVE_INFINITY));
        eq("float huge", "nan", HamibFiles.floatText(3.0e9f));
        eq("extra path", "/tmp/hamib_extra", HamibFiles.EXTRA);
        // 0.9 engine sampler switches
        eq("engine default on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("mode=on\n", "engine")));
        eq("engine=off", Boolean.FALSE, Boolean.valueOf(HamibFiles.featureOn("mode=on\nengine=off\n", "engine")));
        eq("engine=off leaves extra on", Boolean.TRUE, Boolean.valueOf(HamibFiles.featureOn("engine=off\n", "extra")));
        eq("engine_period default", Integer.valueOf(4), Integer.valueOf(HamibFiles.enginePeriodS("mode=on\n")));
        eq("engine_period default (no file)", Integer.valueOf(4), Integer.valueOf(HamibFiles.enginePeriodS(null)));
        eq("engine_period=10", Integer.valueOf(10), Integer.valueOf(HamibFiles.enginePeriodS("engine_period = 10\n")));
        eq("engine_period=2 (min)", Integer.valueOf(2), Integer.valueOf(HamibFiles.enginePeriodS("engine_period=2\n")));
        eq("engine_period=60 (max)", Integer.valueOf(60), Integer.valueOf(HamibFiles.enginePeriodS("engine_period=60\n")));
        eq("engine_period=1 (too short)", Integer.valueOf(4), Integer.valueOf(HamibFiles.enginePeriodS("engine_period=1\n")));
        eq("engine_period=61 (too long)", Integer.valueOf(4), Integer.valueOf(HamibFiles.enginePeriodS("engine_period=61\n")));
        eq("engine_period=2.5", Integer.valueOf(4), Integer.valueOf(HamibFiles.enginePeriodS("engine_period=2.5\n")));
        eq("engine_period=x", Integer.valueOf(4), Integer.valueOf(HamibFiles.enginePeriodS("engine_period=x\n")));
    }
}
