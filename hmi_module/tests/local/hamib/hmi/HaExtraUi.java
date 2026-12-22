/*
 * Offline test of the 0.8 extra subscriptions (HaExtra + the generated listeners) inside HaCarUi
 * against the K3346 stubs (run from HaCarUiTest.main after HaFeaturesUi, which provides status()):
 *   - nothing while the ignition is not known; with ignition=1 and the daemon enabled one
 *     ServiceTracker per service and setNotification(int[]) with exactly the planned attributes,
 *     from the worker, with the generated listener of that service; a service that is not
 *     registered is waited for and logged once after 30 s (never started);
 *   - the listeners do no I/O (no file, no log, many calls from another thread, null arguments);
 *   - /tmp/hamib_extra: format (key=value lines, ts first, final '\n', the keys of every group),
 *     atomic (no temp file left), only on change (not for counters alone), at most every 5 s;
 *   - the log: first value of each group, each change of a view group, not the data changes;
 *   - asyncException: only that service released, retry after 60 s, the 3rd in a cycle = no
 *     more retries until the next ignition cycle;
 *   - ignition off and daemon disabled: every service released (clearNotification with the same
 *     attributes and listener, ungetService, trackers closed), file rewritten once with
 *     extra_state=paused, nothing more while off; the next ignition cycle subscribes again;
 *   - the instance filter; extra=off: no tracker, no file, no side round.
 * Desktop JDK only; string "+" is fine here.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.util.Arrays;
import java.util.Vector;

import org.dsi.ifc.base.DSIListener;
import org.dsi.ifc.careco.BCmEViewOptions;
import org.dsi.ifc.careco.DSICarEco;
import org.dsi.ifc.careco.StartStopViewOptions;
import org.dsi.ifc.carkombi.BCViewOptions;
import org.dsi.ifc.carkombi.DSICarKombi;
import org.dsi.ifc.carvehiclestates.DSICarVehicleStates;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequentViewOptions;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoMidFrequentViewOptions;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoSCR;
import org.dsi.ifc.carvehiclestates.VehicleInfoViewOptions;
import org.dsi.ifc.global.CarViewOption;
import org.osgi.framework.BundleContext;
import org.osgi.framework.ServiceReference;
import org.osgi.util.tracker.ServiceTracker;

final class HaExtraUi {
    private HaExtraUi() {
    }

    static void ok(String what, boolean cond, String detail) {
        HaCarUiTest.ok(what, cond, detail);
    }

    /** A DSI service stand-in: records the int[] subscriptions and checks the release matches. */
    static class Svc {
        int sets, clears, badClears, singleCalls;
        int[] attrs;
        DSIListener listener;

        public void setNotification(int[] a, DSIListener l) {
            sets++;
            attrs = a;
            listener = l;
        }

        public void clearNotification(int[] a, DSIListener l) {
            if (Arrays.equals(a, attrs) && l == listener) {
                clears++;
            } else {
                badClears++;
            }
        }

        public void setNotification(int a, DSIListener l) {
            singleCalls++;
        }

        public void clearNotification(int a, DSIListener l) {
            singleCalls++;
        }
    }

    static final class Vs extends Svc implements DSICarVehicleStates {
    }

    static final class Eco extends Svc implements DSICarEco {
    }

    static final class Kombi extends Svc implements DSICarKombi {
    }

    static final class Ref implements ServiceReference {
        final Object inst;
        final Object svc;

        Ref(Object inst, Object svc) {
            this.inst = inst;
            this.svc = svc;
        }

        public Object getProperty(String key) { return "DEVICE_INSTANCE".equals(key) ? inst : null; }
    }

    static final class Ctx implements BundleContext {
        int gets, ungets;

        public Object getService(ServiceReference r) {
            gets++;
            return ((Ref) r).svc;
        }

        public boolean ungetService(ServiceReference r) {
            ungets++;
            return true;
        }
    }

    static Vector refs(Ref r) {
        Vector v = new Vector();
        if (r != null) {
            v.addElement(r);
        }
        return v;
    }

    static CarViewOption cvo(int s, int r) {
        return new CarViewOption(s, r);
    }

    static long t;

    static void round(long dt) {
        t += dt;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
    }

    static String file(File f) {
        String s = HamibFiles.readText(f.getPath());
        return s == null ? "" : s;
    }

    static int opens(String name) {
        int n = 0;
        for (int i = 0; i < ServiceTracker.testOpenNames.size(); i++) {
            if (name.equals(ServiceTracker.testOpenNames.elementAt(i))) {
                n++;
            }
        }
        return n;
    }

    static void run() throws Exception {
        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_hmi_extra");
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
        HaCarUi.engineOn = false;                   // 0.9: the engine sampler has its own test (HaEngineUi)
        HaCarUi.shownRows = 0;
        HaCarUi.subShown = 0;
        HaCarUi.prefetch = false;
        HaLog.deferred = true;
        HaCarUiTest.Fw fw = new HaCarUiTest.Fw();
        Ctx ctx = new Ctx();
        fw.bc = ctx;
        HaCarUi.framework = fw;
        t = 5000000L;
        Vs vs = new Vs();
        Eco eco = new Eco();
        Kombi kombi = new Kombi();
        String nVs = "org.dsi.ifc.carvehiclestates.DSICarVehicleStates";
        String nEco = "org.dsi.ifc.careco.DSICarEco";
        String nAux = "org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCooler";
        String nKombi = "org.dsi.ifc.carkombi.DSICarKombi";
        ServiceTracker.testRefsByName.put(nVs, refs(new Ref(new Integer(0), vs)));
        ServiceTracker.testRefsByName.put(nEco, refs(new Ref(null, eco)));          // no property = main
        ServiceTracker.testRefsByName.put(nAux, refs(null));                        // not registered
        ServiceTracker.testRefsByName.put(nKombi, refs(new Ref(new Integer(0), kombi)));
        int mark = HaFeaturesUi.logLen();

        // ---------------------------------------------------------------- ignition not known: nothing
        HaFeaturesUi.status(st, "state=ok\nsend_location=1\nenabled=1\nignition_known=0\n");
        round(1000L);
        ok("ignition not known: no tracker", opens(nVs) + opens(nEco) + opens(nAux) + opens(nKombi) == 0
                && vs.sets == 0, "" + ServiceTracker.testOpenNames);
        String f = file(ex);
        ok("ignition not known: file says paused", f.indexOf("\nextra_state=paused\nextra_why=ignition_unknown\n") >= 0
                && f.indexOf("\nvinfo_n=0\n") >= 0 && f.indexOf("scr_range=") < 0, f);

        // ---------------------------------------------------------------- ignition on: subscribed
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        long w;
        t += 5000L;                                 // 5 s after the first write: this state is written too
        HaCarUi.clockOverride = t;
        w = HaCarUi.step();
        ok("ignition on: 2 s rounds", w == 2000L, "wait " + w);
        ok("ignition on: one tracker per service", opens(nVs) == 1 && opens(nEco) == 1 && opens(nAux) == 1
                && opens(nKombi) == 1, "" + ServiceTracker.testOpenNames);
        ok("DSICarVehicleStates: setNotification({11, 18, 13, 12}, HaVsListener)", vs.sets == 1
                && Arrays.equals(vs.attrs, new int[] {11, 18, 13, 12}) && vs.listener instanceof HaVsListener,
                vs.sets + " " + Arrays.toString(vs.attrs));
        ok("DSICarEco: setNotification({1, 3, 12, 8}, HaEcoListener)", eco.sets == 1
                && Arrays.equals(eco.attrs, new int[] {1, 3, 12, 8}) && eco.listener instanceof HaEcoListener,
                eco.sets + " " + Arrays.toString(eco.attrs));
        ok("DSICarKombi: setNotification({4}, HaKombiListener)", kombi.sets == 1
                && Arrays.equals(kombi.attrs, new int[] {4}) && kombi.listener instanceof HaKombiListener,
                kombi.sets + " " + Arrays.toString(kombi.attrs));
        ok("no single-attribute calls, no high-frequency ATTR 14", vs.singleCalls + eco.singleCalls + kombi.singleCalls == 0
                && Arrays.binarySearch(sorted(vs.attrs), 14) < 0, "single");
        ok("subscribed flags", HaExtra.subscribed[0] && HaExtra.subscribed[1] && !HaExtra.subscribed[2]
                && HaExtra.subscribed[3], "flags");
        ok("aux heater: waiting", "waiting".equals(HaExtra.serviceState(2)), HaExtra.serviceState(2));
        f = file(ex);
        ok("file before any value: services, counters 0, no values", f.indexOf("\nextra_state=on\n") >= 0
                && f.indexOf("\nsvc_vehiclestates=subscribed\n") >= 0 && f.indexOf("\nsvc_auxheater=waiting\n") >= 0
                && f.indexOf("\nscr_n=0\n") >= 0 && f.indexOf("scr_range=") < 0 && f.indexOf("extra_why") < 0, f);

        // ---------------------------------------------------------------- listeners: no I/O
        final HaVsListener lv = (HaVsListener) vs.listener;
        final HaEcoListener le = (HaEcoListener) eco.listener;
        final HaKombiListener lk = (HaKombiListener) kombi.listener;
        final VehicleInfoViewOptions vi = new VehicleInfoViewOptions();
        vi.drvSchoolSystem = cvo(0, 0);
        vi.scrInfo = cvo(2, 0);
        final DynamicVehicleInfoSCR scr = new DynamicVehicleInfoSCR();
        scr.range = 2400;
        scr.rangeUnit = 0;
        scr.level = (byte) 75;
        scr.refillLevelMin = 5.5f;
        scr.refillLevelMax = 12.0f;
        scr.tankVolume = 12.0f;
        scr.volumeUnit = 2;
        scr.status = 1;
        final DynamicVehicleInfoMidFrequentViewOptions mid = new DynamicVehicleInfoMidFrequentViewOptions();
        mid.currentGear = cvo(2, 0);
        mid.batteryVoltage = cvo(0, 0);
        mid.lowBeamHeadlightIsActive = cvo(1, 3);
        final DynamicVehicleInfoHighFrequentViewOptions high = new DynamicVehicleInfoHighFrequentViewOptions();
        high.engineSpeed = cvo(2, 0);
        high.vehicleSpeed = cvo(0, 0);
        final BCmEViewOptions bv = new BCmEViewOptions();
        bv.consumption = cvo(0, 0);
        final StartStopViewOptions sv = new StartStopViewOptions();
        sv.state = cvo(2, 0);
        final BCViewOptions bc = new BCViewOptions();
        bc.outsideTemperature = cvo(0, 0);
        bc.oilTemperatureValue = cvo(0, 1);
        bc.coolantTemperature = cvo(0, 2);
        bc.oilTemperature = cvo(0, 3);
        bc.currentConsumption1 = cvo(0, 4);
        String before = file(ex);
        int writes = HaExtra.writes;
        int logBefore = HaFeaturesUi.logLen();
        Thread dsi = new Thread(new Runnable() {
            public void run() {
                for (int i = 0; i < 2000; i++) {
                    lv.updateVehicleInfoViewOptions(vi, 1);
                    lv.updateDynamicVehicleInfoSCR(scr, 1);
                    lv.updateDynamicVehicleInfoMidFrequentViewOptions(mid, 1);
                    lv.updateDynamicVehicleInfoHighFrequentViewOptions(high, 1);
                    lv.updateOilLevelData(null, 1);                     // the other methods: empty
                    le.updateBCmEViewOptions(bv, 1);
                    le.updateBCmEConsumption(123, 400, 2, 1);
                    le.updateStartStopViewOptions(sv, 1);
                    le.updateStartStopState(1, 1);
                    le.updateRDMaxRange1(null, 1);
                    lk.updateBCViewOptions(bc, 1);
                    lk.updateBCOutsideTemperature(null, 2);
                }
            }
        }, "DsiDefaultPool-test");
        long t0 = System.currentTimeMillis();
        dsi.start();
        dsi.join();
        long dt = System.currentTimeMillis() - t0;
        ok("listeners: no file written", before.equals(file(ex)) && HaExtra.writes == writes, "writes " + HaExtra.writes);
        ok("listeners: no log line", HaFeaturesUi.logLen() == logBefore, "log grew");
        ok("listeners: 24000 calls fast", dt < 3000L, dt + " ms");
        // null values never throw (and mark the values -1), then the real ones again
        lv.updateVehicleInfoViewOptions(null, 2);
        lv.updateDynamicVehicleInfoSCR(null, 2);
        le.updateBCmEViewOptions(null, 2);
        lk.updateBCViewOptions(null, 2);
        new HaAuxListener().updateAuxHeaterCoolerViewOptions(null, 0);
        lv.updateVehicleInfoViewOptions(vi, 1);
        lv.updateDynamicVehicleInfoSCR(scr, 1);
        le.updateBCmEViewOptions(bv, 1);
        lk.updateBCViewOptions(bc, 1);

        // ---------------------------------------------------------------- the file
        round(5000L);
        f = file(ex);
        int wrote = HaExtra.writes;
        ok("written after the values", wrote == writes + 1, "writes " + HaExtra.writes);
        ok("format: ts first, final newline, key=value lines", f.startsWith("ts=") && f.endsWith("\n")
                && allKeyValue(f), f);
        ok("no temp file left", !new File(ex.getPath() + ".hmi.tmp").exists(), "tmp");
        ok("AdBlue view", f.indexOf("\nvinfo_valid=1\nscr_view=2\nscr_view_reason=0\ndrvschool_view=0\n"
                + "drvschool_view_reason=0\nvinfo_all=0/0,2/0\n") >= 0, f);
        ok("AdBlue values", f.indexOf("\nscr_valid=1\nscr_range=2400\nscr_range_unit=0\nscr_level=75\n"
                + "scr_refill_min=5.50\nscr_refill_max=12.00\nscr_tank_volume=12.00\nscr_volume_unit=2\nscr_status=1\n") >= 0, f);
        ok("battery voltage view (MidFrequent index 15), the rest in _all", f.indexOf("\nmidview_valid=1\n"
                + "view_batt_voltage=0\nview_batt_voltage_reason=0\nmidview_all=2/0,-1/-1,") >= 0
                && f.indexOf(",0/0,1/3,-1/-1,-1/-1,-1/-1,-1/-1\n") >= 0, f);
        ok("engine / vehicle speed views (HighFrequent 1, 12)", f.indexOf("\nhighview_valid=1\nview_engine_speed=2\n"
                + "view_engine_speed_reason=0\nview_vehicle_speed=0\nview_vehicle_speed_reason=0\n") >= 0, f);
        ok("BCmE view and consumption", f.indexOf("\nbcmeview_valid=1\nbcme_consumption_view=0\n"
                + "bcme_consumption_view_reason=0\n") >= 0 && f.indexOf("\nbcme_valid=1\nbcme_consumption=123\n"
                + "bcme_consumption_max=400\nbcme_consumption_unit=2\n") >= 0, f);
        ok("start/stop view and state", f.indexOf("\nssview_valid=1\nstartstop_view=2\nstartstop_view_reason=0\n"
                + "ssview_all=2/0,-1/-1,-1/-1,-1/-1\n") >= 0 && f.indexOf("\nstartstop_valid=1\nstartstop_state=1\n") >= 0, f);
        ok("temperature views (BCViewOptions)", f.indexOf("\nbcview_valid=1\nview_outside_temp=0\n"
                + "view_outside_temp_reason=0\nview_oil_temp=0\nview_oil_temp_reason=1\nview_coolant_temp=0\n"
                + "view_coolant_temp_reason=2\nview_oil_temp_setting=0\nview_oil_temp_setting_reason=3\n"
                + "view_current_consumption=0\nview_current_consumption_reason=4\nbcview_all=0/4,0/3,0/0,0/1,0/2\n") >= 0, f);
        ok("counters", f.indexOf("\nscr_n=2002\n") >= 0 && f.indexOf("\nstartstop_n=2000\n") >= 0
                && f.indexOf("\nauxview_n=1\n") >= 0, f);
        ok("aux heater view from the null update: -1", f.indexOf("\nauxview_valid=0\naux_heater_view=-1\n") >= 0, f);

        // only on change: counters alone do not rewrite
        le.updateStartStopState(1, 1);
        lv.updateDynamicVehicleInfoSCR(scr, 1);
        round(6000L);
        ok("same values (counters only): not rewritten", HaExtra.writes == wrote, "writes " + HaExtra.writes);
        le.updateStartStopState(2, 1);              // a change 6 s after the write: written now
        round(0L);
        ok("changed: written", HaExtra.writes == wrote + 1 && file(ex).indexOf("\nstartstop_state=2\n") >= 0,
                "writes " + HaExtra.writes);
        le.updateStartStopState(6, 1);
        round(1000L);
        ok("changed 1 s after a write: waits", HaExtra.writes == wrote + 1, "writes " + HaExtra.writes);
        round(4000L);
        ok("after 5 s: written", HaExtra.writes == wrote + 2 && file(ex).indexOf("\nstartstop_state=6\n") >= 0,
                file(ex));
        // a view change is logged, a data change is not
        vi.scrInfo = cvo(0, 5);
        lv.updateVehicleInfoViewOptions(vi, 1);
        round(5000L);
        ok("view change: written", file(ex).indexOf("\nscr_view=0\nscr_view_reason=5\n") >= 0, file(ex));
        // level as unsigned byte
        scr.level = (byte) 200;
        lv.updateDynamicVehicleInfoSCR(scr, 1);
        round(5000L);
        ok("level 0..255 (unsigned byte)", file(ex).indexOf("\nscr_level=200\n") >= 0, file(ex));

        // ---------------------------------------------------------------- the aux heater: logged once
        round(30000L);
        round(2000L);
        round(60000L);
        String lg = HaFeaturesUi.newLog(mark);
        String miss = "extra: DSICarAuxHeaterCooler not registered after 30 s (not started by us), waiting";
        ok("not registered: logged once", count(lg, miss) == 1 && opens(nAux) == 1, "" + count(lg, miss));
        ok("not registered: in the file", file(ex).indexOf("\nsvc_auxheater=not_registered\n") >= 0, file(ex));

        // ---------------------------------------------------------------- asyncException of DSICarEco
        int ungets = ctx.ungets;
        le.asyncException(7, "test", 0);
        round(2000L);
        ok("asyncException: only DSICarEco released", eco.clears == 1 && eco.badClears == 0 && vs.clears == 0
                && kombi.clears == 0 && ctx.ungets == ungets + 1 && !HaExtra.subscribed[1] && HaExtra.subscribed[0],
                eco.clears + " " + vs.clears + " " + (ctx.ungets - ungets));
        ok("asyncException: retry state in the file", file(ex).indexOf("\nsvc_eco=retry\nsvc_eco_async=1\n") >= 0
                || "retry".equals(HaExtra.serviceState(1)), file(ex));
        round(10000L);
        ok("asyncException: no retry before 60 s", eco.sets == 1, "" + eco.sets);
        round(50000L);
        ok("after 60 s: subscribed again", eco.sets == 2 && HaExtra.subscribed[1] && opens(nEco) == 2, "" + eco.sets);
        le.asyncException(7, "test", 0);
        round(2000L);
        round(60000L);
        ok("2nd asyncException: retried", eco.sets == 3, "" + eco.sets);
        le.asyncException(7, "test", 0);
        round(2000L);
        round(120000L);
        ok("3rd asyncException in a cycle: no more retries", eco.sets == 3 && !HaExtra.subscribed[1]
                && "gave_up".equals(HaExtra.serviceState(1)), eco.sets + " " + HaExtra.serviceState(1));

        // ---------------------------------------------------------------- ignition off: released
        int vsClears = vs.clears, kClears = kombi.clears, closes = ServiceTracker.testCloses;
        HaFeaturesUi.status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        t += 5000L;                                 // >= 5 s after the last write (the gave_up state)
        HaCarUi.clockOverride = t;
        w = HaCarUi.step();
        ok("ignition off: clearNotification with the same attributes and listener", vs.clears == vsClears + 1
                && kombi.clears == kClears + 1 && vs.badClears == 0 && kombi.badClears == 0, vs.clears + " " + kombi.clears);
        ok("ignition off: every tracker closed, 10 s rounds", ServiceTracker.testCloses >= closes + 3 && w == 10000L
                && !HaExtra.subscribed[0] && !HaExtra.subscribed[3], (ServiceTracker.testCloses - closes) + " wait " + w);
        f = file(ex);
        ok("ignition off: file rewritten once, paused, values kept", f.indexOf("\nextra_state=paused\n"
                + "extra_why=ignition_off\n") >= 0 && f.indexOf("\nsvc_vehiclestates=released\n") >= 0
                && f.indexOf("\nscr_range=2400\n") >= 0, f);
        int wOff = HaExtra.writes, opensOff = ServiceTracker.testOpens, setsOff = vs.sets;
        round(10000L);
        round(10000L);
        round(10000L);
        ok("ignition off: nothing more (no subscription, no write)", HaExtra.writes == wOff
                && ServiceTracker.testOpens == opensOff && vs.sets == setsOff, HaExtra.writes + " " + vs.sets);
        lg = HaFeaturesUi.newLog(mark);
        ok("log: released line", lg.indexOf("extra released (ignition off): DSICarVehicleStates clearNotification "
                + "+ ungetService, DSICarEco -, DSICarAuxHeaterCooler tracker closed, DSICarKombi clearNotification "
                + "+ ungetService; updates vinfo ") >= 0 && count(lg, "extra released (ignition off)") == 1, lg);

        // ---------------------------------------------------------------- next ignition cycle
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(2000L);
        ok("ignition on again: all subscribed again (DSICarEco too)", vs.sets == setsOff + 1 && eco.sets == 4
                && kombi.sets == 2 && HaExtra.subscribed[1], vs.sets + " " + eco.sets + " " + kombi.sets);
        // daemon disabled
        HaFeaturesUi.status(st, "state=disabled\nignition=1\nignition_known=1\nsend_location=1\nenabled=0\n");
        round(2000L);
        ok("daemon disabled: released", !HaExtra.subscribed[0] && !HaExtra.subscribed[1] && !HaExtra.subscribed[3]
                && vs.clears == vsClears + 2 && eco.clears == 4, vs.clears + " " + eco.clears);
        round(5000L);
        ok("daemon disabled: in the file", file(ex).indexOf("\nextra_why=daemon_disabled\n") >= 0, file(ex));

        // ---------------------------------------------------------------- the instance filter
        ServiceTracker.testRefsByName.put(nVs, refs(new Ref(new Integer(1), vs)));
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        int vsSets = vs.sets;
        round(2000L);
        ok("instance 1: not subscribed", vs.sets == vsSets && !HaExtra.subscribed[0]
                && "waiting".equals(HaExtra.serviceState(0)), vs.sets + " " + HaExtra.serviceState(0));
        ServiceTracker.testRefsByName.put(nVs, refs(new Ref(new Integer(0), vs)));

        // ---------------------------------------------------------------- extra=off
        HaFeaturesUi.status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        round(2000L);
        HaCarUi.extraOn = false;
        ex.delete();
        int opensBefore = ServiceTracker.testOpens, sr = HaCarUi.sideRounds;
        HaFeaturesUi.status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        t += 2000L;
        HaCarUi.clockOverride = t;
        w = HaCarUi.step();
        ok("extra=off (and popups, gps off): no tracker, no file, no side round, no timer",
                ServiceTracker.testOpens == opensBefore && !ex.exists() && HaCarUi.sideRounds == sr && w == 0L,
                "opens " + (ServiceTracker.testOpens - opensBefore) + " wait " + w);

        lg = HaFeaturesUi.newLog(mark);
        ok("log: subscribed lines", lg.indexOf("extra subscribed: DSICarVehicleStates ATTR 11,18,13,12, main instance") >= 0
                && lg.indexOf("extra subscribed: DSICarEco ATTR 1,3,12,8, main instance") >= 0
                && lg.indexOf("extra subscribed: DSICarKombi ATTR 4, main instance") >= 0
                && lg.indexOf("extra: tracker open, DSICarAuxHeaterCooler (main instance)") >= 0, lg);
        ok("log: first values", lg.indexOf("extra first scr (update ") >= 0 && lg.indexOf("scr_range=2400 ") >= 0
                && lg.indexOf("extra first vinfo (update ") >= 0 && lg.indexOf("extra first startstop (update ") >= 0
                && lg.indexOf("extra first bcview (update ") >= 0, lg);
        ok("log: first value once per group", count(lg, "extra first scr ") == 1 && count(lg, "extra first vinfo ") == 1, lg);
        ok("log: a view change is logged, a data change is not", lg.indexOf("extra view changed vinfo (update ") >= 0
                && lg.indexOf("scr_view=0 scr_view_reason=5") >= 0 && lg.indexOf("extra view changed startstop") < 0
                && lg.indexOf("extra view changed scr") < 0, lg);
        ok("log: asyncException lines", lg.indexOf("extra: DSICarEco DSI asyncException code 7, released (retry in 60 s)") >= 0
                && lg.indexOf("extra: DSICarEco DSI asyncException code 7, released, no retry until the next ignition cycle")
                >= 0, lg);
        ok("log: written", lg.indexOf("extra: written (1), ") >= 0, lg);
        ok("log: daemon disabled", lg.indexOf("extra released (daemon disabled): ") >= 0, lg);
        HaCarUi.clockOverride = -1L;
    }

    static int[] sorted(int[] a) {
        int[] b = (int[]) a.clone();
        Arrays.sort(b);
        return b;
    }

    static boolean allKeyValue(String f) {
        String[] lines = f.split("\n");
        for (int i = 0; i < lines.length; i++) {
            int eq = lines[i].indexOf('=');
            if (eq <= 0 || lines[i].indexOf(' ') >= 0) {
                return false;
            }
        }
        return true;
    }

    static int count(String s, String what) {
        int n = 0;
        for (int i = s.indexOf(what); i >= 0; i = s.indexOf(what, i + 1)) {
            n++;
        }
        return n;
    }
}
