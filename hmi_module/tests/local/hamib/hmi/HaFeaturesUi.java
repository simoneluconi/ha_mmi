/*
 * Offline test of the 0.6 features inside HaCarUi / HaGps against the K3346 stubs (run from
 * HaCarUiTest.main, which provides Fw, ok() and log()):
 *   popups  the stock partial popup 600298 adapted by our factory (and left alone with popups off,
 *           and every other id), the stub without fallback screen, the worker: lines present at
 *           start never shown, a new line -> UiJob.SHOW_POPUP -> IHMIServiceApp.showPartialPopup
 *           (terminal 0, 600298) with our text, the 5 s rate limit with "(+N)", show_popups=0,
 *           ignition off, no screen connected, popups off = no stat / no read at all;
 *   gps     ServiceTracker on DSINavigation, setNotification(28) only with ignition=1,
 *           send_location=1, daemon enabled; the listener does no I/O (no file, no log, many calls
 *           from another thread); the writer (format, atomic, at most every 5 s, only on change);
 *           release (clearNotification + ungetService + close) on ignition off and on
 *           asyncException, 60 s pause; send_location=0 removes the file; the instance filter;
 *           the page's position row.
 * Desktop JDK only; string "+" is fine here.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.util.Vector;

import de.audi.tghu.car.hmi.evohigh.CarScreenFactory;
import de.esolutions.hmi.widgets.audi.base.AbstractWidget;
import de.esolutions.hmi.widgets.audi.evo.InstructionTextContoller;
import de.esolutions.hmi.widgets.audi.evo.widgets.AbstractPartialPopupController;
import de.esolutions.hmi.widgets.audi.evo.widgets.LabelController;
import org.dsi.ifc.base.DSIListener;
import org.dsi.ifc.navigation.DSINavigation;
import org.dsi.ifc.navigation.PosPosition;
import org.osgi.framework.BundleContext;
import org.osgi.framework.ServiceReference;
import org.osgi.util.tracker.ServiceTracker;

final class HaFeaturesUi {
    private HaFeaturesUi() {
    }

    static void ok(String what, boolean cond, String detail) {
        HaCarUiTest.ok(what, cond, detail);
    }

    /** The stock popup's shape (CarScreenBag2.cARPOPUPAUXAC): controller > instruction text > hint label. */
    static final class Popup extends AbstractPartialPopupController {
        final Vector kids = new Vector();

        Popup(int id, LabelController hint) {
            testId = id;
            InstructionTextContoller itc = new InstructionTextContoller();
            itc.testHint = hint;
            kids.addElement(itc);
        }

        public int getChildrenSize() { return kids.size(); }
        public AbstractWidget getChild(int i) { return (AbstractWidget) kids.elementAt(i); }
    }

    static final class Stub extends AbstractPartialPopupController {
        Stub(int id) { testId = id; }
    }

    /** A label that reads its text from the screen factory by text id, like LabelController.calculateContent. */
    static final class FactoryLabel extends LabelController {
        CarScreenFactory f;
        String shown;

        public String getText() { return shown; }

        public boolean updateContent() {
            int[] ids = getTextIds();
            shown = ids == null || ids.length == 0 ? null : f.getText(ids[0]);
            return true;
        }
    }

    static final class Nav implements DSINavigation {
        int sets, clears, attr = -1;
        DSIListener listener;

        public void setNotification(int a, DSIListener l) {
            sets++;
            attr = a;
            listener = l;
        }

        public void clearNotification(int a, DSIListener l) {
            if (a == attr && l == listener) {
                clears++;
            }
        }

        /* 0.8 stubs: DSIBase has the int[] forms too; HaGps never calls them */
        public void setNotification(int[] a, DSIListener l) {
            throw new IllegalStateException("HaGps uses setNotification(int, l)");
        }

        public void clearNotification(int[] a, DSIListener l) {
            throw new IllegalStateException("HaGps uses clearNotification(int, l)");
        }
    }

    static final class Ref implements ServiceReference {
        final Object inst;

        Ref(Object inst) { this.inst = inst; }

        public Object getProperty(String key) { return "DEVICE_INSTANCE".equals(key) ? inst : null; }
    }

    static final class Ctx implements BundleContext {
        final Nav nav;
        int gets, ungets;

        Ctx(Nav nav) { this.nav = nav; }

        public Object getService(ServiceReference r) {
            gets++;
            return nav;
        }

        public boolean ungetService(ServiceReference r) {
            ungets++;
            return true;
        }
    }

    static int statusN;

    /** Writes the status file with a different size every time (size change = re-read). */
    static void status(File f, String text) throws Exception {
        statusN++;
        StringBuffer pad = new StringBuffer("#");
        for (int i = 0; i < statusN % 50; i++) {
            pad.append('x');
        }
        HaCarUiTest.write(f, text + pad + "\n");
    }

    static void append(File f, String line) throws Exception {
        java.io.FileOutputStream o = new java.io.FileOutputStream(f, true);
        o.write((line + "\n").getBytes("UTF-8"));
        o.close();
    }

    static String newLog(int from) throws Exception {
        HaLog.flush();
        String l = HaCarUiTest.log();
        return from <= l.length() ? l.substring(from) : l;
    }

    static int logLen() throws Exception {
        HaLog.flush();
        return HaCarUiTest.log().length();
    }

    static void run() throws Exception {
        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_hmi_feat");
        dir.mkdirs();
        File settings = new File(dir, "settings.conf");
        File st = new File(dir, "hamib_status");
        File msg = new File(dir, "messages.log");
        File loc = new File(dir, "hamib_location");
        HaCarUiTest.write(settings, "enabled=1\nsend_location=1\nshow_popups=1\n");
        msg.delete();
        loc.delete();
        HaCarUi.settingsPath = settings.getPath();
        HaCarUi.statusPath = st.getPath();
        HaCarUi.messagesPath = msg.getPath();
        HaGps.locationPath = loc.getPath();
        HaCarUi.mode = HaCarUi.MODE_ON;
        HaCarUi.submenu = true;
        HaCarUi.shownRows = 0;
        HaCarUi.subShown = 0;
        HaCarUi.prefetch = false;
        HaCarUi.FLAG_CACHE[1] = 1;
        HaCarUi.FLAG_CACHE[2] = 1;
        HaLog.deferred = true;
        HaCarUiTest.Fw fw = new HaCarUiTest.Fw();
        HaCarUi.framework = fw;
        long t = 1000000L;
        HaCarUi.clockOverride = t;
        HaMsgWatch.reset();

        // ---------------------------------------------------------------- the stock popup, adapted
        HaCarUi.Factory f = new HaCarUi.Factory(fw);
        CarScreenFactory.testTexts.put(new Integer(605819), "Clima ausiliario (testo di serie)");
        FactoryLabel hintOff = new FactoryLabel();
        hintOff.f = f;
        hintOff.setTextIds(new int[] {605819});
        hintOff.setEvent(600094);
        Popup off = new Popup(600298, hintOff);
        CarScreenFactory.testPopups.put(new Integer(600298), off);
        HaCarUi.popupsOn = false;
        ok("popups off: 600298 stock as built", f.getPartialPopup(600298, 0) == off && off.testAutoHide == 3000
                && off.testHKReturn == 2 && off.testFallback && hintOff.getTextIds()[0] == 605819
                && hintOff.getEvent() == 600094 && HaCarUi.popupLabel == null, "" + off.testAutoHide);
        ok("popups off: 609540 not ours", f.getText(609540) == null, f.getText(609540));
        HaCarUi.popupsOn = true;
        FactoryLabel hint = new FactoryLabel();
        hint.f = f;
        hint.setTextIds(new int[] {605819});
        hint.setEvent(600094);
        Popup pp = new Popup(600298, hint);
        CarScreenFactory.testPopups.put(new Integer(600298), pp);
        Popup other = new Popup(600293, new FactoryLabel());
        CarScreenFactory.testPopups.put(new Integer(600293), other);
        ok("other partial popups: stock as built", f.getPartialPopup(600293, 0) == other && other.testAutoHide == 3000
                && other.testFallback, "600293");
        ok("unknown id: stock null", f.getPartialPopup(612345, 0) == null, "null");
        Object got = f.getPartialPopup(600298, 0);
        ok("600298 adapted: our text id, no SM event", got == pp && java.util.Arrays.equals(hint.getTextIds(),
                new int[] {609540}) && hint.getEvent() == 0 && HaCarUi.popupLabel == hint && HaCarUi.popupCtl == pp,
                java.util.Arrays.toString(hint.getTextIds()));
        ok("600298 adapted: 10 s, BACK/OK hide, knob hides and passes, no fallback screen", pp.testAutoHide == 10000
                && pp.testHKReturn == 1 && pp.testDDS == 1 && pp.testKeyTurned == 3 && !pp.testFallback,
                pp.testAutoHide + " " + pp.testHKReturn + " " + pp.testDDS + " " + pp.testKeyTurned);
        fw.popup = pp;                              // the manager keeps the skeleton
        ok("609540 not armed: the stock popup text", "Clima ausiliario (testo di serie)".equals(f.getText(609540)),
                f.getText(609540));
        ok("text status of 609540", f.getTextStatus(609540) == 8, "" + f.getTextStatus(609540));
        Stub s293 = new Stub(600293), s298 = new Stub(600298);
        CarScreenFactory.testStubs = new de.audi.atip.hmi.view.IPartialPopupController[] {s293, s298};
        ok("stubs: same array, only 600298 without fallback screen",
                f.getPartialPopupStubs(0) == CarScreenFactory.testStubs && !s298.testFallback && s293.testFallback, "stubs");
        String lg = newLog(0);
        ok("log: popup adapted", lg.indexOf("popup 600298 adapted: text id 609540 (stock 605819), auto-hide 10000 ms") >= 0, lg);
        ok("log: stubs", lg.indexOf("popup stubs (terminal 0): 2, 600298 found, no fallback screen") >= 0, lg);

        // ---------------------------------------------------------------- popups from the worker
        HaCarUi.gpsOn = false;
        status(st, "state=ok\nignition=1\nignition_known=1\nshow_popups=1\nsend_location=1\nenabled=1\n");
        HaCarUiTest.writeUtf8(msg, "1000 id1 Vecchio uno\n1001 id2 Vecchio due\n");
        int mark = logLen();
        long w = HaCarUi.step();
        ok("start: messages already there make no popup", fw.shows == 0 && HaMsgWatch.hasBaseline(), "" + fw.shows);
        ok("start: 2 s side poll while ignition on", w == 2000L, "wait " + w);
        append(msg, "1300 id3 Porta garage aperta");
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("new line: popup shown on terminal 0, partial popup 600298", fw.shows == 1 && fw.lastTerminal == 0
                && fw.lastPopup == 600298 && fw.visible, fw.shows + " " + fw.lastPopup);
        ok("new line: the label shows our text", "HA: Porta garage aperta".equals(hint.getText()), hint.getText());
        ok("armed: 609540 = popup text", "HA: Porta garage aperta".equals(f.getText(609540)), f.getText(609540));
        lg = newLog(mark);
        ok("log: popup shown id", lg.indexOf("popup shown id=id3: partial popup 600298, slot 0 visible, text "
                + "\"HA: Porta garage aperta\"") >= 0, lg);
        // rate limit
        append(msg, "1301 id4 Secondo");
        t += 1000L;
        HaCarUi.clockOverride = t;
        w = HaCarUi.step();
        ok("rate limit: no second popup within 5 s", fw.shows == 1, "" + fw.shows);
        ok("rate limit: worker polls again before the gate opens", w > 0L && w <= 4000L, "wait " + w);
        append(msg, "1302 id5 Terzo");
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("rate limit: still waiting", fw.shows == 1, "" + fw.shows);
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("rate limit: after 5 s one popup, newest + (+1)", fw.shows == 2
                && "HA: Terzo (+1)".equals(hint.getText()), fw.shows + " " + hint.getText());
        lg = newLog(mark);
        ok("log: waiting and shown with +1", lg.indexOf("popup waiting (rate limit 5 s) id=id4") >= 0
                && lg.indexOf("popup shown id=id5 +1:") >= 0, lg);
        // show_popups=0 (daemon status) and the checkbox
        status(st, "state=ok\nignition=1\nignition_known=1\nshow_popups=0\nsend_location=1\nenabled=1\n");
        append(msg, "1310 id6 Non mostrare");
        t += 20000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("show_popups=0: no popup", fw.shows == 2, "" + fw.shows);
        status(st, "state=ok\nignition=1\nignition_known=1\nshow_popups=1\nsend_location=1\nenabled=1\n");
        t += 20000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("show_popups=0: not shown later", fw.shows == 2, "" + fw.shows);
        HaCarUi.FLAG_CACHE[2] = 0;
        append(msg, "1311 id6b Casella spenta");
        t += 20000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("checkbox Mostra popup off: no popup", fw.shows == 2, "" + fw.shows);
        HaCarUi.FLAG_CACHE[2] = 1;
        // ignition off
        status(st, "state=ok\nignition=0\nignition_known=1\nshow_popups=1\nsend_location=1\nenabled=1\n");
        append(msg, "1320 id7 Quadro spento");
        t += 20000L;
        HaCarUi.clockOverride = t;
        w = HaCarUi.step();
        ok("ignition off: no popup, 10 s poll", fw.shows == 2 && w == 10000L, fw.shows + " wait " + w);
        // no screen connected: never a popup (and never a fallback screen)
        status(st, "state=ok\nignition=1\nignition_known=1\nshow_popups=1\nsend_location=1\nenabled=1\n");
        Object cur = fw.current;
        fw.current = null;
        append(msg, "1330 id8 Schermo spento");
        t += 20000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("no screen: no popup", fw.shows == 2, "" + fw.shows);
        fw.current = (de.audi.atip.hmi.view.Screen) cur;
        lg = newLog(mark);
        ok("log: skipped reasons", lg.indexOf("popup skipped (show_popups=0) id=id6") >= 0
                && lg.indexOf("popup skipped (show_popups=0) id=id6b") >= 0
                && lg.indexOf("popup skipped (ignition off) id=id7") >= 0
                && lg.indexOf("popup skipped (no screen connected) id=id8") >= 0, lg);
        ok("log: no popup for the lines present at start", lg.indexOf("id=id1") < 0 && lg.indexOf("id=id2") < 0, lg);
        t += 20000L;
        HaCarUi.clockOverride = t;
        ok("disarmed after auto-hide + 5 s: stock text again", "Clima ausiliario (testo di serie)".equals(f.getText(609540)),
                f.getText(609540));
        // popups=off at run time (and gps off): no stat, no read, no timer
        HaCarUi.popupsOn = false;
        int sr = HaCarUi.sideRounds, rd = HaCarUi.statusReads, mr = HaCarUi.messageReads;
        append(msg, "1340 id9 Spento");
        status(st, "state=ok\nignition=1\nignition_known=1\nshow_popups=1\nsend_location=1\nenabled=1\n");
        w = HaCarUi.step();
        ok("popups=off: nothing read, no side round, wait without timeout", HaCarUi.sideRounds == sr
                && HaCarUi.statusReads == rd && HaCarUi.messageReads == mr && w == 0L && fw.shows == 2,
                "rounds " + (HaCarUi.sideRounds - sr) + " reads " + (HaCarUi.statusReads - rd) + " wait " + w);
        ok("popups=off: 600298 not adapted any more", f.getText(609540) == null, f.getText(609540));

        gps(fw, t, st, loc);
        HaCarUi.clockOverride = -1L;
        HaCarUi.gpsOn = false;
        HaCarUi.popupsOn = false;
    }

    static void gps(HaCarUiTest.Fw fw, long t, File st, File loc) throws Exception {
        HaCarUi.gpsOn = true;
        HaCarUi.popupsOn = false;
        Nav nav = new Nav();
        Ctx ctx = new Ctx(nav);
        fw.bc = ctx;
        ServiceTracker.testRefs.removeAllElements();
        ServiceTracker.testRefs.addElement(new Ref(new Integer(0)));
        int mark = logLen();

        // ignition unknown (no ignition key yet): no subscription
        status(st, "state=ok\nsend_location=1\nenabled=1\nignition_known=0\n");
        t += 1000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("ignition not known: no tracker", ServiceTracker.testOpens == 0 && nav.sets == 0, "" + ServiceTracker.testOpens);
        ok("row: paused", HaCarUi.locationRow(false).startsWith("Posizione: in pausa (quadro non noto)"),
                HaCarUi.locationRow(false));

        // ignition on: tracker + setNotification(28) from the worker
        status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        t += 1000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("ignition on: tracker on DSINavigation, subscribed to ATTR 28", ServiceTracker.testOpens == 1
                && "org.dsi.ifc.navigation.DSINavigation".equals(ServiceTracker.testLastName) && nav.sets == 1
                && nav.attr == 28 && nav.listener instanceof HaNavListener && HaGps.subscribed,
                ServiceTracker.testOpens + " " + nav.sets + " " + nav.attr);
        ok("no position yet: no file", !loc.exists(), "file");
        ok("row: no data yet", HaCarUi.locationRow(false).startsWith("Posizione: nessun dato ancora"),
                HaCarUi.locationRow(false));

        // the listener does no I/O: 2000 updates from another thread write nothing and log nothing
        final HaNavListener l = (HaNavListener) nav.listener;
        final PosPosition p = new PosPosition();
        p.latitude = 542409129;
        p.longitude = 109644518;
        p.height = 122;
        p.speed = 1453;
        p.directionAngle = 270;
        p.state = 3;
        p.reliability = 1536;
        p.hdop = 1.2;
        int before = logLen();
        Thread dsi = new Thread(new Runnable() {
            public void run() {
                for (int i = 0; i < 2000; i++) {
                    l.updateSoPosPosition(p, 1);
                    l.updateSoPosPositionDescription(null, false, 1);   // the other methods: empty
                }
            }
        }, "DsiDefaultPool-test");
        long t0 = System.currentTimeMillis();
        dsi.start();
        dsi.join();
        long dt = System.currentTimeMillis() - t0;
        ok("listener: no file written", !loc.exists() && HaGps.writes == 0, "writes " + HaGps.writes);
        ok("listener: no log line", logLen() == before, "log grew");
        ok("listener: 4000 calls fast (no blocking work)", dt < 2000L, dt + " ms");
        l.updateSoPosPosition(null, 1);             // null never throws
        l.updateSoPosPosition(p, 1);

        // the worker writes the file: format, atomic (temp next to it, none left)
        t += 1000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        String line = HamibFiles.readText(loc.getPath());
        ok("written once", HaGps.writes == 1 && line != null, "writes " + HaGps.writes);
        ok("format", line != null && line.startsWith("lat=45.464208 lon=9.190297 alt=122 speed=52.3 heading=270 state=3 ts=")
                && line.endsWith(" fix=1 raw_lat=542409129 raw_lon=109644518 raw_speed=1453 rel=1536 hdop=1.2\n"), line);
        ok("no temp file left", !new File(loc.getPath() + ".hmi.tmp").exists(), "tmp");
        ok("row: fix", HaCarUi.locationRow(false).startsWith("Posizione: fix, agg. 0 s fa"), HaCarUi.locationRow(false));
        // same position later: not rewritten
        l.updateSoPosPosition(p, 1);
        t += 6000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("unchanged: not rewritten", HaGps.writes == 1, "writes " + HaGps.writes);
        // a change 1 s after a write waits for the 5 s gate
        p.latitude = 542409129 + 11930;           // ~0.001 degrees
        l.updateSoPosPosition(p, 1);
        HaGps.step(true, "", true, t, fw);          // write at t
        ok("changed: written", HaGps.writes == 2, "writes " + HaGps.writes);
        p.latitude = 542409129 + 2 * 11930;
        l.updateSoPosPosition(p, 1);
        t += 1000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("changed again after 1 s: waits", HaGps.writes == 2, "writes " + HaGps.writes);
        t += 4000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("after 5 s: written", HaGps.writes == 3 && HamibFiles.readText(loc.getPath()).startsWith("lat=45.466208 "),
                HamibFiles.readText(loc.getPath()));
        // no fix: nothing written, row says so
        p.latitude = 0;
        p.longitude = 0;
        l.updateSoPosPosition(p, 1);
        t += 10000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("no fix: not written, row", HaGps.writes == 3 && HaCarUi.locationRow(false).startsWith("Posizione: nessun fix"),
                HaCarUi.locationRow(false));
        HaCarUi.english = true;
        ok("row in English", HaCarUi.locationRow(true).startsWith("Location: no fix"), HaCarUi.locationRow(true));
        HaCarUi.english = false;

        // asyncException: released, 60 s pause, then subscribed again
        l.asyncException(5, "test", 0);
        t += 1000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("asyncException: clearNotification, ungetService, tracker closed", nav.clears == 1 && ctx.ungets == 1
                && ServiceTracker.testCloses == 1 && !HaGps.subscribed, nav.clears + " " + ctx.ungets + " "
                + ServiceTracker.testCloses);
        t += 10000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("asyncException: no retry before 60 s", ServiceTracker.testOpens == 1 && nav.sets == 1,
                "" + ServiceTracker.testOpens);
        ok("row: retry", HaCarUi.locationRow(false).startsWith("Posizione: errore"), HaCarUi.locationRow(false));
        t += 51000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("after 60 s: subscribed again", ServiceTracker.testOpens == 2 && nav.sets == 2 && HaGps.subscribed,
                ServiceTracker.testOpens + " " + nav.sets);

        // ignition off: released, the last position stays in the file
        status(st, "state=ok\nignition=0\nignition_known=1\nsend_location=1\nenabled=1\n");
        t += 2000L;
        HaCarUi.clockOverride = t;
        long w = HaCarUi.step();
        ok("ignition off: released", nav.clears == 2 && ctx.ungets == 2 && ServiceTracker.testCloses == 2
                && !HaGps.subscribed && w == 10000L, nav.clears + " " + ctx.ungets + " wait " + w);
        ok("ignition off: last position kept", loc.exists(), "file");
        ok("row: paused", HaCarUi.locationRow(false).startsWith("Posizione: in pausa (quadro spento)"),
                HaCarUi.locationRow(false));
        int opens = ServiceTracker.testOpens;
        t += 30000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("ignition off: stays released", ServiceTracker.testOpens == opens && nav.sets == 2, "" + nav.sets);

        // daemon disabled: no subscription
        status(st, "state=disabled\nignition=1\nignition_known=1\nsend_location=1\nenabled=0\n");
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("daemon disabled: no subscription", ServiceTracker.testOpens == opens && nav.sets == 2, "" + nav.sets);

        // send_location=0: no subscription, the file removed (once)
        status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=0\nenabled=1\n");
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("send_location=0: no subscription, file removed", ServiceTracker.testOpens == opens && nav.sets == 2
                && !loc.exists() && HaGps.removes == 1, HaGps.removes + " " + loc.exists());
        ok("row: not sent", HaCarUi.locationRow(false).startsWith("Posizione: non inviata"), HaCarUi.locationRow(false));
        HaCarUi.step();
        ok("send_location=0: removed once", HaGps.removes == 1, "" + HaGps.removes);
        // the checkbox alone (before the daemon rewrites its status) is enough
        status(st, "state=ok\nignition=1\nignition_known=1\nsend_location=1\nenabled=1\n");
        HaCarUi.FLAG_CACHE[1] = 0;
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("checkbox Invia posizione off: no subscription", ServiceTracker.testOpens == opens, "" + ServiceTracker.testOpens);
        HaCarUi.FLAG_CACHE[1] = 1;

        // only the main instance (DEVICE_INSTANCE 0 or none)
        ServiceTracker.testRefs.removeAllElements();
        ServiceTracker.testRefs.addElement(new Ref(new Integer(1)));
        t += 2000L;
        HaCarUi.clockOverride = t;
        HaCarUi.step();
        ok("remote instance: tracker open, not subscribed", ServiceTracker.testOpens == opens + 1 && nav.sets == 2
                && !HaGps.subscribed, "" + nav.sets);
        ok("row: waiting", HaCarUi.locationRow(false).startsWith("Posizione: in attesa della navigazione"),
                HaCarUi.locationRow(false));

        // gps=off: the row says so, no side work when popups are off too
        HaGps.release("test end");
        HaCarUi.gpsOn = false;
        ok("gps=off: row", "Posizione: spenta (hmi.conf gps=off)".equals(HaCarUi.locationRow(false)),
                HaCarUi.locationRow(false));
        int sr = HaCarUi.sideRounds;
        w = HaCarUi.step();
        ok("gps=off and popups=off: no side round, no timer", HaCarUi.sideRounds == sr && w == 0L, "wait " + w);

        String lg = newLog(mark);
        ok("log: gps lines", lg.indexOf("gps subscribed: DSINavigation ATTR 28 (SoPosPosition), main instance") >= 0
                && lg.indexOf("gps: location written (1): lat=45.464208 lon=9.190297") >= 0
                && lg.indexOf("gps: DSI asyncException code 5, releasing") >= 0
                && lg.indexOf("gps released (asyncException): clearNotification, ungetService, tracker closed") >= 0
                && lg.indexOf("gps released (ignition off)") >= 0
                && lg.indexOf("gps: send_location=0, location file removed") >= 0
                && lg.indexOf("gps: tracker open, waiting for the DSINavigation service (instance 0)") >= 0, lg);
    }
}
