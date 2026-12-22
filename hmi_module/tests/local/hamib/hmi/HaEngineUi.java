/*
 * Offline test of the 0.9 engine sampler (HaExtra.engine*) inside HaCarUi against the K3346 stubs
 * (run from HaCarUiTest.main after HaExtraUi; fake values only):
 *   - no ATTR 14 before the view option engineSpeed (ATTR 12) is 2; then one window per period:
 *     setNotification({14}) with the same HaVsListener as {11, 18, 13, 12}, clearNotification({14})
 *     after 600 ms when an update came, after 1500 ms when none came; never two windows at once;
 *   - the LAST value of a window counts (a first, cached value is overridden);
 *   - running at >= 400 rpm, stopped at <= 100 rpm, in between = the previous state (stopped if
 *     none); 3 windows without a valid value = unknown (-1); null values never throw;
 *   - /tmp/hamib_extra: engine_running left out until the first window, then 0/1/-1, written in
 *     the round of the change even within 5 s of the previous write; counters not compared;
 *   - the load bound: 40 s at engine_period 4 s = 10 windows, none open longer than 1500 ms;
 *     engine_period=10 = 3 windows in 30 s;
 *   - view option 0: no window, engine_running=-1, logged once;
 *   - ignition off during a window: ATTR 14 and the rest released, the key left out, 4 s rounds;
 *     the next cycle samples in its first round; asyncException releases the window too;
 *   - the page shown: the worker still wakes for the window's end; engine=off: no ATTR 14, no key.
 * Desktop JDK only; string "+" is fine here.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.util.Arrays;

import org.dsi.ifc.base.DSIListener;
import org.dsi.ifc.carvehiclestates.DSICarVehicleStates;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequent;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequentViewOptions;
import org.dsi.ifc.global.CarViewOption;
import org.osgi.util.tracker.ServiceTracker;

final class HaEngineUi {
    private HaEngineUi() {
    }

    static void ok(String what, boolean cond, String detail) {
        HaCarUiTest.ok(what, cond, detail);
    }

    static long t;
    static long lastWait;

    /**
     * DSICarVehicleStates stand-in: the {11, 18, 13, 12} subscription and the {14} windows apart;
     * a window is timed with the test clock; any unmatched or overlapping call is counted as bad.
     */
    static final class Vs2 implements DSICarVehicleStates {
        DSIListener base, l14;
        int[] baseAttrs;
        boolean on14;
        int sets14, clears14, baseSets, baseClears, bad, singleCalls;
        long openedAt, lastOpen, maxOpen;

        public void setNotification(int[] a, DSIListener l) {
            if (a.length == 1 && a[0] == 14) {
                sets14++;
                if (on14) {
                    bad++;                          // two windows at once
                }
                on14 = true;
                l14 = l;
                openedAt = t;
            } else {
                baseSets++;
                baseAttrs = a;
                base = l;
            }
        }

        public void clearNotification(int[] a, DSIListener l) {
            if (a.length == 1 && a[0] == 14) {
                if (!on14 || l != l14) {
                    bad++;
                    return;
                }
                clears14++;
                on14 = false;
                lastOpen = t - openedAt;
                if (lastOpen > maxOpen) {
                    maxOpen = lastOpen;
                }
            } else if (Arrays.equals(a, baseAttrs) && l == base) {
                baseClears++;
            } else {
                bad++;
            }
        }

        public void setNotification(int a, DSIListener l) {
            singleCalls++;
        }

        public void clearNotification(int a, DSIListener l) {
            singleCalls++;
        }
    }

    static void round(long dt) {
        t += dt;
        HaCarUi.clockOverride = t;
        lastWait = HaCarUi.step();
    }

    /** Rounds as the worker would run them (the returned waits) until a new window opens. */
    static boolean toNextWindow(Vs2 vs) {
        int s0 = vs.sets14;
        for (int i = 0; i < 30 && vs.sets14 == s0; i++) {
            round(lastWait > 0L ? lastWait : 2000L);
        }
        return vs.sets14 == s0 + 1;
    }

    /** One window: open, the values delivered (rpm, valid pairs), closed after the returned wait. */
    static boolean window(Vs2 vs, int[] values) {
        if (!toNextWindow(vs)) {
            return false;
        }
        HaVsListener lv = (HaVsListener) vs.base;
        for (int i = 0; i + 1 < values.length; i += 2) {
            high(lv, values[i], values[i + 1]);
        }
        int c0 = vs.clears14;
        for (int i = 0; i < 5 && vs.clears14 == c0; i++) {
            round(lastWait > 0L ? lastWait : 2000L);
        }
        return vs.clears14 == c0 + 1;
    }

    static void high(HaVsListener lv, int rpm, int valid) {
        DynamicVehicleInfoHighFrequent o = new DynamicVehicleInfoHighFrequent();
        o.engineSpeed = rpm;
        lv.updateDynamicVehicleInfoHighFrequent(o, valid);
    }

    static void view(HaVsListener lv, int state) {
        DynamicVehicleInfoHighFrequentViewOptions v = new DynamicVehicleInfoHighFrequentViewOptions();
        v.engineSpeed = new CarViewOption(state, 0);
        v.vehicleSpeed = new CarViewOption(2, 0);
        lv.updateDynamicVehicleInfoHighFrequentViewOptions(v, 1);
    }

    static String file(File f) {
        String s = HamibFiles.readText(f.getPath());
        return s == null ? "" : s;
    }

    static String running(File f) {
        String s = file(f);
        int i = s.indexOf("\nengine_running=");
        if (i < 0) {
            return "none";
        }
        int e = s.indexOf('\n', i + 1);
        return s.substring(i + 16, e);
    }

    static void run() throws Exception {
        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_hmi_engine");
        dir.mkdirs();
        File st = new File(dir, "hamib_status");
        File ex = new File(dir, "hamib_extra");
        ex.delete();
        HaCarUi.statusPath = st.getPath();
        HaExtra.extraPath = ex.getPath();
        HaCarUi.mode = HaCarUi.MODE_ON;
        HaCarUi.popupsOn = false;
        HaCarUi.gpsOn = false;
        HaCarUi.extraOn = true;
        HaCarUi.engineOn = true;
        HaExtra.enginePeriodMs = 4000L;
        HaCarUi.shownRows = 0;
        HaCarUi.subShown = 0;
        HaCarUi.prefetch = false;
        HaLog.deferred = true;
        HaCarUiTest.Fw fw = new HaCarUiTest.Fw();
        fw.bc = new HaExtraUi.Ctx();
        HaCarUi.framework = fw;
        t = HaExtraUi.t + 1000000L;
        Vs2 vs = new Vs2();
        ServiceTracker.testRefsByName.put("org.dsi.ifc.carvehiclestates.DSICarVehicleStates",
                HaExtraUi.refs(new HaExtraUi.Ref(new Integer(0), vs)));
        ServiceTracker.testRefsByName.put("org.dsi.ifc.careco.DSICarEco", HaExtraUi.refs(null));
        ServiceTracker.testRefsByName.put("org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCooler", HaExtraUi.refs(null));
        ServiceTracker.testRefsByName.put("org.dsi.ifc.carkombi.DSICarKombi", HaExtraUi.refs(null));
        int mark = HaFeaturesUi.logLen();
        // the view options of HaExtraUi are still there (they persist across ignition cycles, so
        // a new cycle samples in its first round): start from "no view option" (-1 = not usable)
        HaExtra.onHighView(null, 0);

        // ---------------------------------------------------------------- ignition on, no view option yet
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(5000L);
        ok("subscribed {11, 18, 13, 12}, no window before the view option", vs.baseSets == 1
                && Arrays.equals(vs.baseAttrs, new int[] {11, 18, 13, 12}) && vs.sets14 == 0 && lastWait == 2000L,
                vs.baseSets + " " + vs.sets14 + " wait " + lastWait);
        ok("no engine_running before the first window", "none".equals(running(ex)) && file(ex).indexOf("\nengine_windows=0\n") >= 0,
                file(ex));
        HaVsListener lv = (HaVsListener) vs.base;

        // ---------------------------------------------------------------- the first window: no update
        view(lv, 2);
        round(2000L);
        ok("view option 2: a window opens, with the same listener", vs.sets14 == 1 && vs.on14 && vs.l14 == vs.base
                && lastWait == 600L, vs.sets14 + " wait " + lastWait);
        round(600L);
        ok("no update after 600 ms: still open", vs.on14 && vs.clears14 == 0 && lastWait == 900L, "wait " + lastWait);
        round(900L);
        ok("no update after 1500 ms: closed", !vs.on14 && vs.clears14 == 1 && vs.lastOpen == 1500L, "open " + vs.lastOpen);
        ok("one empty window: engine_running still left out", "none".equals(running(ex)), file(ex));
        ok("next round in 2 s", lastWait == 2000L, "wait " + lastWait);
        long open1 = vs.openedAt;

        // ---------------------------------------------------------------- running: the last value counts
        ok("window 2: a cached 0 first, then 800 -> running", window(vs, new int[] {0, 1, 800, 1}), "window");
        ok("closed 600 ms after it opened (updates came)", vs.lastOpen == 600L, "open " + vs.lastOpen);
        ok("period 4 s between the windows", vs.openedAt - open1 == 4000L, (vs.openedAt - open1) + " ms");
        ok("running written at once", "1".equals(running(ex)), file(ex));
        long tRun = t;
        int wRun = HaExtra.writes;
        ok("window 3: 0 rpm -> stopped", window(vs, new int[] {0, 1}), "window");
        ok("stopped written in its round, less than 5 s after the previous write", "0".equals(running(ex))
                && HaExtra.writes > wRun && t - tRun < 5000L, running(ex) + " " + (t - tRun) + " ms");
        ok("window 4: 250 rpm (cranking) keeps stopped", window(vs, new int[] {250, 1}) && "0".equals(running(ex)),
                running(ex));
        ok("window 5: 820 rpm -> running", window(vs, new int[] {820, 1}) && "1".equals(running(ex)), running(ex));
        ok("window 6: 250 rpm (spinning down) keeps running", window(vs, new int[] {250, 1}) && "1".equals(running(ex)),
                running(ex));
        ok("windows 7, 8: invalid -> still running", window(vs, new int[] {0, 2}) && window(vs, new int[] {0, 2})
                && "1".equals(running(ex)), running(ex));
        ok("window 9: the 3rd invalid -> unknown", window(vs, new int[] {0, 2}) && "-1".equals(running(ex)), running(ex));
        ok("window 10: 760 rpm -> running", window(vs, new int[] {760, 1}) && "1".equals(running(ex)), running(ex));
        // a null value never throws and counts as a window without a value
        boolean threw = false;
        try {
            lv.updateDynamicVehicleInfoHighFrequent(null, 1);
        } catch (Throwable e) {
            threw = true;
        }
        ok("null value: no throw", !threw, "");
        ok("window 11: null -> still running (one miss)", window(vs, new int[0]) && "1".equals(running(ex)), running(ex));
        String f = file(ex);
        ok("counters in the file", f.indexOf("\nengine_windows=") >= 0 && f.indexOf("\nengine_n=") >= 0
                && f.indexOf("\nengine_updates=") >= 0, f);

        // ---------------------------------------------------------------- the load bound
        int s0 = vs.sets14;
        long t0 = t;
        vs.maxOpen = 0L;
        while (t - t0 < 40000L) {
            round(lastWait > 0L ? lastWait : 2000L);
        }
        int n40 = vs.sets14 - s0;
        ok("40 s at engine_period 4 s: 10 windows", n40 >= 9 && n40 <= 11, n40 + " windows");
        ok("no window open longer than 1500 ms, never two at once", vs.maxOpen <= 1500L && vs.bad == 0
                && vs.singleCalls == 0, vs.maxOpen + " ms, bad " + vs.bad);
        ok("40 s without values: unknown", "-1".equals(running(ex)), running(ex));

        // ---------------------------------------------------------------- view option 0: no sampling
        ok("running again", window(vs, new int[] {700, 1}) && "1".equals(running(ex)), running(ex));
        view(lv, 0);
        s0 = vs.sets14;
        for (int i = 0; i < 10; i++) {
            round(2000L);
        }
        ok("view option 0: no window, engine_running=-1", vs.sets14 == s0 && !vs.on14 && "-1".equals(running(ex)),
                vs.sets14 - s0 + " " + running(ex));
        view(lv, 2);
        ok("view option 2 again: sampled again", window(vs, new int[] {700, 1}) && "1".equals(running(ex)), running(ex));

        // ---------------------------------------------------------------- the page shown: the window still ends on time
        ok("next window", toNextWindow(vs), "");
        high(lv, 710, 1);
        HaCarUi.shownRows = 1;
        HaCarUi.shownSince = System.currentTimeMillis();
        round(0L);
        long shownWait = lastWait;
        HaCarUi.shownRows = 0;
        ok("page shown with a window open: the worker wakes before 2 s", shownWait > 0L && shownWait <= 600L,
                "wait " + shownWait);
        round(lastWait);
        ok("and closes it", !vs.on14, "");

        // ---------------------------------------------------------------- ignition off during a window
        ok("a window opens", toNextWindow(vs) && vs.on14, "");
        int bc = vs.baseClears, c14 = vs.clears14;
        HaFeaturesUi.status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(100L);
        ok("ignition off: ATTR 14 and {11, 18, 13, 12} released", !vs.on14 && vs.clears14 == c14 + 1
                && vs.baseClears == bc + 1 && vs.bad == 0, vs.clears14 - c14 + " " + (vs.baseClears - bc) + " bad " + vs.bad);
        f = file(ex);
        ok("ignition off: paused, engine_running left out", f.indexOf("\nextra_state=paused\n") >= 0
                && "none".equals(running(ex)), f);
        ok("ignition off with the engine sampler: 4 s rounds", lastWait == 4000L, "wait " + lastWait);
        s0 = vs.sets14;
        for (int i = 0; i < 5; i++) {
            round(4000L);
        }
        ok("ignition off: no window", vs.sets14 == s0 && !vs.on14, "" + (vs.sets14 - s0));

        // ---------------------------------------------------------------- the next cycle: first window at once
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        int bs = vs.baseSets;
        round(4000L);
        ok("ignition on: subscribed and a window in the same round", vs.baseSets == bs + 1 && vs.sets14 == s0 + 1
                && vs.on14, vs.baseSets - bs + " " + (vs.sets14 - s0));
        high(lv, 0, 1);
        round(lastWait);
        ok("engine off with the ignition on: stopped", "0".equals(running(ex)), running(ex));

        // ---------------------------------------------------------------- asyncException during a window
        ok("a window opens", toNextWindow(vs) && vs.on14, "");
        c14 = vs.clears14;
        lv.asyncException(3, "test", 0);
        round(100L);
        ok("asyncException: the window is released with the service", !vs.on14 && vs.clears14 == c14 + 1 && vs.bad == 0,
                "bad " + vs.bad);

        // ---------------------------------------------------------------- engine_period 10 s
        HaFeaturesUi.status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(4000L);
        HaExtra.enginePeriodMs = 10000L;
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        s0 = vs.sets14;
        t0 = t;
        round(4000L);
        while (t - t0 < 32000L) {
            if (vs.on14) {
                high(lv, 700, 1);
            }
            round(lastWait > 0L ? lastWait : 2000L);
        }
        n40 = vs.sets14 - s0;
        ok("engine_period 10 s: 3 windows in 30 s", n40 == 3, n40 + " windows");
        HaExtra.enginePeriodMs = 4000L;

        // ---------------------------------------------------------------- engine=off
        HaFeaturesUi.status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(4000L);
        HaCarUi.engineOn = false;
        ex.delete();
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        s0 = vs.sets14;
        for (int i = 0; i < 10; i++) {
            round(2000L);
        }
        f = file(ex);
        ok("engine=off: no ATTR 14, no engine keys", vs.sets14 == s0 && f.indexOf("\nengine_") < 0
                && f.indexOf("\nextra_state=on\n") >= 0, f);
        HaFeaturesUi.status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(2000L);
        ok("engine=off, ignition off: 10 s rounds", lastWait == 10000L, "wait " + lastWait);

        String lg = HaFeaturesUi.newLog(mark);
        ok("log: first window with its update count", lg.indexOf("engine: window 1: 0 updates in 1500 ms, engineSpeed ") >= 0, lg);
        ok("log: running / stopped / unknown", lg.indexOf("engine: running (engineSpeed 800, valid 1, 2 updates in 600 ms)") >= 0
                && lg.indexOf("engine: stopped (engineSpeed 0, valid 1, 1 updates in 600 ms)") >= 0
                && lg.indexOf("engine: unknown (engineSpeed 0, valid 2, 1 updates in 600 ms)") >= 0, lg);
        ok("log: view option 0 once", HaExtraUi.count(lg, "engine: view option engineSpeed 0 (not existing), not sampled") == 1, lg);
        ok("log: released line with the windows", lg.indexOf("extra released (ignition off): ") >= 0
                && lg.indexOf("; engine windows ") >= 0, lg);
        ok("log: no line per window", HaExtraUi.count(lg, "engine: window ") <= 2, "" + HaExtraUi.count(lg, "engine: window "));
        HaCarUi.engineOn = false;
        HaCarUi.clockOverride = -1L;
    }
}
