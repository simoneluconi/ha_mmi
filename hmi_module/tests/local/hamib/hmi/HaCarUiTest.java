/*
 * Offline test of the probe log of local.hamib.hmi.HaCarUi (mode=probe, the diagnostic mode)
 * against the K3346 stubs, with stand-in widgets: line format, one line per list, "(changed)"
 * when the HMI fills in rows later, "(none)", "(no screen)", our own label text.
 * Desktop JDK only (run by check.sh); string "+" is fine here.
 *
 *   java -Dhamib.hmi.log=<file> local.hamib.hmi.HaCarUiTest
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.io.FileInputStream;
import java.util.List;
import java.util.Vector;

import de.audi.atip.base.IFrameworkAccess;
import de.audi.atip.hmi.HMIService;
import de.audi.atip.hmi.event.ATIPEvent;
import de.audi.atip.hmi.event.EventDispatcher;
import de.audi.atip.hmi.model.ChoiceModel;
import de.audi.atip.hmi.model.LabelModel;
import de.audi.atip.hmi.model.listener.DefaultChoiceListener;
import de.audi.atip.hmi.view.AbstractScreenFactory;
import de.audi.atip.hmi.view.HMIView;
import de.audi.atip.hmi.view.Screen;
import de.audi.tghu.car.hmi.evohigh.CarScreenFactory;
import de.esolutions.fw.util.commons.job.Job;
import de.esolutions.hmi.widgets.audi.evo.widgets.LabelController;
import de.esolutions.hmi.widgets.audi.evo.widgets.TitleBarWidget;
import de.esolutions.hmi.widgets.audi.base.AbstractScreenWidget;
import de.esolutions.hmi.widgets.audi.evo.PropertyObject;
import de.esolutions.hmi.widgets.audi.base.AbstractWidget;
import de.esolutions.hmi.widgets.audi.base.ScreenMainArea;
import de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController;
import de.esolutions.hmi.widgets.audi.evo.widgets.DrawerController;
import de.esolutions.hmi.widgets.audi.evo.widgets.DrawerMain;
import de.esolutions.hmi.widgets.audi.evo.widgets.FocusCursorController;
import de.esolutions.hmi.widgets.audi.evo.high.widgets.FocusCursorRendererHigh;
import de.esolutions.hmi.widgets.audi.evo.widgets.menu.MenuController;
import de.esolutions.hmi.widgets.audi.evo.widgets.menu.MenuItemController;
import de.esolutions.hmi.widgets.audi.evo.widgets.menu.MenuItemIndex;

public class HaCarUiTest {
    static int fails = 0, checks = 0;

    static void ok(String what, boolean cond, String detail) {
        checks++;
        if (!cond) {
            fails++;
            System.out.println("FAIL " + what + ": " + detail);
        }
    }

    static String log() throws Exception {
        File f = new File(HaLog.PATH);
        if (!f.isFile()) {
            return "";
        }
        byte[] b = new byte[(int) f.length()];
        FileInputStream in = new FileInputStream(f);
        int off = 0;
        while (off < b.length) {
            int n = in.read(b, off, b.length - off);
            if (n < 0) {
                break;
            }
            off += n;
        }
        in.close();
        return new String(b, 0, off, "ISO-8859-1");
    }

    public static void main(String[] a) throws Exception {
        probeLog();
        System.out.println("probe log: " + checks + " checks, " + fails + " failed");
        int before = checks;
        modeOn();
        System.out.println("mode on (row_style=checkbox): " + (checks - before) + " checks, " + fails + " failed in total");
        before = checks;
        submenu();
        System.out.println("mode on (row_style=submenu): " + (checks - before) + " checks, " + fails + " failed in total");
        before = checks;
        HaFeaturesUi.run();
        System.out.println("0.6 popups and gps: " + (checks - before) + " checks, " + fails + " failed in total");
        before = checks;
        HaExtraUi.run();
        System.out.println("0.8 extra subscriptions: " + (checks - before) + " checks, " + fails + " failed in total");
        before = checks;
        HaEngineUi.run();
        System.out.println("0.9 engine sampler: " + (checks - before) + " checks, " + fails + " failed in total");
        before = checks;
        submenuAuxheat();
        System.out.println("1.0 host auxheat (screen 600140): " + (checks - before) + " checks, " + fails + " failed in total");
        System.exit(fails == 0 ? 0 : 1);
    }

    static void write(File f, String text) throws Exception {
        java.io.FileOutputStream o = new java.io.FileOutputStream(f);
        o.write(text.getBytes("ISO-8859-1"));
        o.close();
    }

    /**
     * IFrameworkAccess + HMIService + EventDispatcher: the test thread is "the HMI thread".
     * 0.6: showPartialPopup does what the stock partial popup manager does for an unbound popup
     * (PartialPopupStub.getSkeleton -> the module factory's getPartialPopup, once, then show).
     */
    static final class Fw implements IFrameworkAccess, HMIService, EventDispatcher, de.audi.atip.hmi.IRootWindow {
        CarScreenFactory factory;
        Object popup;
        Screen current = new Built(600003, null, null);
        int shows, lastTerminal = -1, lastPopup = -1;
        boolean visible;
        org.osgi.framework.BundleContext bc;
        public HMIService getHMIService() { return this; }
        public EventDispatcher getEventDispatcher() { return this; }
        public Job postEvent(ATIPEvent e) { throw new IllegalStateException("posted, not run"); }
        public boolean isDispatchThread() { return true; }
        public org.osgi.framework.BundleContext getBundleCxt() { return bc; }
        public long getMonotonicTime() { return System.currentTimeMillis(); }
        public de.audi.atip.hmi.IRootWindow getRootWindow(int terminal) { return this; }
        public Screen getCurrentScreen() { return current; }
        public boolean isPartialPopupVisibleInSlot(int terminal, int slot) { return visible && slot == 0; }
        public void showPartialPopup(int terminal, int id) {
            shows++;
            lastTerminal = terminal;
            lastPopup = id;
            if (popup == null && factory != null) {
                popup = factory.getPartialPopup(id, terminal);
            }
            visible = popup != null;
        }
    }

    static final class Drawer2 extends DrawerController {
        final int id;
        final Main main;
        PropertyObject[] props;

        Drawer2(int id, Main main, PropertyObject[] props) {
            this.id = id;
            this.main = main;
            this.props = props;
        }

        public int getID() { return id; }
        public DrawerMain getDrawerMain() { return main; }
        public PropertyObject[] getPropertyObjects() { return props; }
        public void setPropertyObjects(PropertyObject[] p) { props = p; }
    }

    static int ours(Menu menu) {
        int n = 0;
        for (int i = 0; i < menu.rows.size(); i++) {
            if (menu.rows.elementAt(i) instanceof HaCarUi.HaRow) {
                n++;
            }
        }
        return n;
    }

    // ------------------------------------------------------------------ mode=on

    static void modeOn() throws Exception {
        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_hmi_on");
        dir.mkdirs();
        File settings = new File(dir, "settings.conf");
        File status = new File(dir, "hamib_status");
        write(settings, "enabled=1\nsend_location=0\n");
        status.delete();
        HaCarUi.settingsPath = settings.getPath();
        HaCarUi.statusPath = status.getPath();
        HaCarUi.mode = HaCarUi.MODE_ON;
        HaCarUi.targetScreen = 600003;
        HaCarUi.targetDrawer = -1;
        HaCarUi.submenu = false;                                // row_style=checkbox: the 0.3 row
        Fw fw = new Fw();
        HaCarUi.framework = fw;
        HaLog.deferred = true;
        AbstractScreenFactory.testLanguage = 4;                 // it_IT

        // bank: model 602900, value without a file read (daemon default until the worker reads)
        HaCarUi.Bank bank = new HaCarUi.Bank(false);
        ok("checkbox bank: one model more", bank.getAllModelIds().length == 2
                && bank.getAllModelIds()[1] == 602900, java.util.Arrays.toString(bank.getAllModelIds()));
        ok("bank ready", HaCarUi.bankReady, "bankReady false");
        bank.createModel(HaCarUi.INDEX_HA_ENABLED);
        ChoiceModel m = HaCarUi.enabledModel;
        ok("model created", m != null && m.getValue() == 1, "model " + m);

        // target selection in createScreen: only 600003 (the stub builds no screen: logged)
        HaCarUi.Factory f = new HaCarUi.Factory(fw);
        f.createScreen(600001, 0);
        f.createScreen(600003, 0);

        // the row: appended after the last stock row, before the decorations, once
        Menu menu = new Menu();
        menu.rows.addElement(new Item(4, 600917, -1, 600124, "Controllo pressione pneumatici"));
        menu.rows.addElement(new Item(8, 600920, 600755, 600246, "Sospens. pneum.: sostit. ruote"));
        menu.rows.addElement(new Menu());                       // a decoration (cursor, scrollbar...)
        TestScreen screen = new TestScreen(new Main(menu));
        HaCarUi.addRowToScreen(f, screen, 0);
        HaCarUi.addRowToScreen(f, screen, 0);                   // screen built again: no second row
        ok("one row", ours(menu) == 1, "rows " + ours(menu));
        Object at2 = menu.rows.elementAt(2);
        ok("row after the last stock row", at2 instanceof HaCarUi.HaRow, "index 2 = " + at2);
        HaCarUi.HaRow row = (HaCarUi.HaRow) at2;
        ok("row type checkbox", row.getType() == 8, "" + row.getType());
        ok("row model", row.getModelID() == 602900, "" + row.getModelID());
        ok("row label id", row.getLabelId() == 609500, "" + row.getLabelId());
        ok("row internal id (not a MER id)", row.getInternalID() == 609500, "" + row.getInternalID());
        ok("row infoline id", row.getInfolineTextIdEnabled() == 609501, "" + row.getInfolineTextIdEnabled());
        ok("row widget id", row.getWidgetID() == 1, "" + row.getWidgetID());
        int[][] map = row.getMapping();
        ok("row mapping", map != null && map.length == 2 && map[0][0] == 0 && map[1][0] == 1, "mapping");
        ok("label text", "Home Assistant".equals(f.getText(609500)), f.getText(609500));

        // worker: nothing while the row is not shown
        int r0 = HaCarUi.fileReads;
        long w = HaCarUi.step();
        ok("initial read once", HaCarUi.fileReads == r0 + 1, "reads " + (HaCarUi.fileReads - r0));
        ok("hidden: wait without timeout", w == 0L, "wait " + w);
        ok("no daemon", "Daemon non in esecuzione".equals(HaCarUi.statusLine), HaCarUi.statusLine);
        ok("status text = infoline", HaCarUi.statusLine.equals(f.getText(609501)), f.getText(609501));
        write(status, "state=ok\nlast_push_ok=100\nuptime=130\ntunnel=up\n");
        write(settings, "enabled=0\nsend_location=0\n");
        for (int i = 0; i < 5; i++) {
            w = HaCarUi.step();
        }
        ok("hidden: no file read in 5 rounds", HaCarUi.fileReads == r0 + 1, "reads " + (HaCarUi.fileReads - r0));
        ok("hidden: still no wait timeout", w == 0L, "wait " + w);
        ok("hidden: status not re-read", "Daemon non in esecuzione".equals(HaCarUi.statusLine), HaCarUi.statusLine);
        ok("hidden: checkbox not synced", m.getValue() == 1, "" + m.getValue());

        // shown: re-read every 2 s, Infoline refreshed, checkbox follows settings.conf
        row.afterConnected();
        ok("shown count", HaCarUi.shownRows == 1, "" + HaCarUi.shownRows);
        w = HaCarUi.step();
        ok("shown: 2 s rounds", w == 2000L, "wait " + w);
        ok("shown: read", HaCarUi.fileReads == r0 + 2, "reads " + (HaCarUi.fileReads - r0));
        ok("shown: status", HaCarUi.statusLine.startsWith("Online, ultimo invio ")
                && HaCarUi.statusLine.endsWith(", tunnel SSH aperto"), HaCarUi.statusLine);
        ok("shown: infoline refreshed", row.testInfolineUpdates >= 1, "" + row.testInfolineUpdates);
        ok("shown: checkbox synced to enabled=0", m.getValue() == 0, "" + m.getValue());
        int upd = row.testInfolineUpdates;
        HaCarUi.step();
        ok("same status: no HMI job", row.testInfolineUpdates == upd, "" + row.testInfolineUpdates);

        // checkbox pressed: model at once, file only by the worker
        ((DefaultChoiceListener) m.testListener).itemSelected(602900, 1, 0, 0);
        ok("pressed: model", m.getValue() == 1, "" + m.getValue());
        ok("pressed: file untouched on the HMI thread", "enabled=0\nsend_location=0\n".equals(HamibFiles.readText(settings.getPath())),
                HamibFiles.readText(settings.getPath()));
        HaCarUi.step();
        ok("pressed: written by the worker", "enabled=1\nsend_location=0\n".equals(HamibFiles.readText(settings.getPath())),
                HamibFiles.readText(settings.getPath()));
        ok("pressed: no temp left", !new File(HamibFiles.tempPath(settings.getPath())).exists(), "temp file left");
        ok("pressed: model kept", m.getValue() == 1, "" + m.getValue());
        // a sync read before a press is dropped
        int seq = HaCarUi.writeSeq;
        new HaCarUi.UiJob(HaCarUi.UiJob.SYNC_MODEL, 0, seq - 1).run();
        ok("stale sync dropped", m.getValue() == 1, "" + m.getValue());
        new HaCarUi.UiJob(HaCarUi.UiJob.SYNC_MODEL, 0, seq).run();
        ok("current sync applied", m.getValue() == 0, "" + m.getValue());
        m.setValue(1);

        // English HMI: English status text at the next round
        AbstractScreenFactory.testLanguage = 9;                 // en_US
        f.getText(609501);
        HaCarUi.step();
        ok("english status", HaCarUi.statusLine.startsWith("Online, last push "), HaCarUi.statusLine);
        AbstractScreenFactory.testLanguage = 4;
        f.getText(609500);
        HaCarUi.step();
        ok("italian again", HaCarUi.statusLine.startsWith("Online, ultimo invio "), HaCarUi.statusLine);

        // hidden again: back to no timeout and no reads
        row.disconnecting();
        ok("hidden count", HaCarUi.shownRows == 0, "" + HaCarUi.shownRows);
        int r1 = HaCarUi.fileReads;
        for (int i = 0; i < 5; i++) {
            w = HaCarUi.step();
        }
        ok("hidden again: no reads", HaCarUi.fileReads == r1, "reads " + (HaCarUi.fileReads - r1));
        ok("hidden again: no timeout", w == 0L, "wait " + w);
        row.disconnecting();                                    // twice: count stays at 0
        ok("hidden twice", HaCarUi.shownRows == 0, "" + HaCarUi.shownRows);
        // a write while hidden is still done (and reads once, without syncing the checkbox)
        ((DefaultChoiceListener) m.testListener).itemSelected(602900, 0, 0, 0);
        HaCarUi.step();
        ok("hidden: press written", "enabled=0\nsend_location=0\n".equals(HamibFiles.readText(settings.getPath())),
                HamibFiles.readText(settings.getPath()));

        // fallback: options drawer, every context id of its rows, once
        HaCarUi.targetDrawer = 600042;
        Menu dmenu = new Menu();
        dmenu.rows.addElement(new Item(2, 602633, -1, 600533, "Interrompi dialogo vocale"));
        PropertyObject[] props = new PropertyObject[] {
            new PropertyObject(null, 0, -2, -2, new int[] {5, 6}, null, null, null, null),
            new PropertyObject(null, 0, -2, -2, new int[] {6, 7}, null, null, null, null)
        };
        Drawer2 d = new Drawer2(600042, new Main(dmenu), props);
        HaCarUi.addRowToDrawer(f, d, 0);
        HaCarUi.addRowToDrawer(f, d, 0);
        ok("drawer: one row", ours(dmenu) == 1, "rows " + ours(dmenu));
        ok("drawer: property object added", d.props.length == 3, "" + d.props.length);
        int[] ctx = d.props[2].getContextIDs();
        ok("drawer: all contexts", ctx != null && ctx.length == 3 && ctx[0] == 5 && ctx[1] == 6 && ctx[2] == 7,
                java.util.Arrays.toString(ctx));

        HaCarUi.step();                                         // flushes the deferred log
        String log = log();
        ok("log: target only", log.indexOf("target screen not built: 600003") >= 0
                && log.indexOf("not built: 600001") < 0, log);
        ok("log: row added", log.indexOf("row added to screen 600003 at index 2, fonts of [8 600920/600246 widget 0]"
                + ", stock text 609500 none;") >= 0, log);
        ok("log: shown / hidden", log.indexOf("row shown, type 8") >= 0 && log.indexOf("row hidden") >= 0, log);
        ok("log: settings", log.indexOf("settings.conf enabled=1") >= 0, log);
        ok("log: language", log.indexOf("hmi language index (English texts) 9") >= 0, log);
        ok("log: drawer", log.indexOf("row added to drawer 600042 at index 1") >= 0, log);
    }

    // ------------------------------------------------------------------ mode=on, row_style=submenu

    /** Screen 600068 as CarScreenBag4.cARSERVICECLEANDIESEL builds it (structure only). */
    static Built adBlueScreen(Menu menu, LabelController title, W[] other) {
        menu.rows.addElement(new W("GlassplateController", -1));
        menu.rows.addElement(new W("ScrollbarController", -1));
        menu.rows.addElement(new Icon());                       // add(icon, 7): bitmap 600102, AdBlue
        for (int i = 0; i < 7; i++) {
            Item it = new Item(32, 605247 + i, -1, 600118 + i, "AdBlue " + i);
            it.setGlassplateInsetsTop(45);
            it.setGlassplateInsetsBottom(6);
            menu.rows.addElement(it);
        }
        W bar = new W("OilLevelController", 600684);
        W l1 = new W("label 601222", 601222), l2 = new W("label 601223", 601223), l3 = new W("label 601224", 601224);
        W back = new W("VirtualButton", -1);
        back.setEvent(1741);
        W disc = new W("DisclaimerController", 601045);
        other[0] = bar;
        other[1] = back;
        other[2] = disc;
        TitleBarWidget tb = new TitleBarWidget();
        title.setTextIds(new int[] {601407});
        tb.testTitles.add(title);
        // breadcrumbs as CarScreenBag4 adds them: 601836, then 604318 (the slots of condition 601056)
        LabelController c0 = crumb(601836, "Serv. & contr.");
        LabelController c1 = crumb(604318, "Ricerca");
        tb.testCrumbs.add(c0);
        tb.testCrumbs.add(c1);
        Built s = new Built(600068, new Box(new AbstractWidget[] {menu, bar, l1, l2, l3, back, disc}),
                new Box(new AbstractWidget[] {tb}));
        s.crumbs = new LabelController[] {c0, c1};
        W stub685 = new W("ModelStubController", 600685);
        W status = new W("StatusBarStubController", 138);
        s.setViews(new int[] {138, 600684, 600685, 601045, 601222, 601223, 601224},
                new HMIView[][] {{status}, {bar}, {stub685}, {disc}, {l1}, {l2}, {l3}});
        s.setConditionWidgets(new int[] {600686, 601056}, new AbstractWidget[][] {{bar, l1}, {c0, c1}});
        s.setReplacementWidgets(new int[] {601198, 601199, 601200}, new HMIView[][] {{}, {}, {}});
        return s;
    }

    static LabelController crumb(int textId, String text) {
        LabelController l = new LabelController();
        l.setTextIds(new int[] {textId});
        LabelModel m = new LabelModel(0);
        m.setText(text);
        l.testModel = m;
        l.updateContent();
        return l;
    }

    /** The AdBlue picture of the 600068 list (an IconController decoration, role 7). */
    static final class Icon extends de.esolutions.hmi.widgets.audi.evo.widgets.IconController {
        public String toString() { return "IconController"; }
    }

    /**
     * What the stock code does when a text row is configured (MenuItemBuilder.setupLabelMenuItem +
     * setupScreenViews + ModelConnectServiceImpl.modifyModelReferenceInView, javap -c): a label
     * with the row's model id and model; the label is appended to the screen's views of that id
     * ONLY if the screen already lists the id; the model gets a reference; the label reads the
     * model (LabelController.initializeWidget -> updateContent).
     */
    static LabelController configureTextRow(AbstractScreenWidget screen, HaCarUi.HaRow r, LabelModel m) {
        LabelController l = new LabelController();
        l.setModelID(r.getModelID());
        l.testModel = m;
        r.testChildren.addElement(l);
        int[] ids = screen.getViewIDs();
        HMIView[][] views = new HMIView[ids.length][];
        for (int i = 0; i < ids.length; i++) {
            HMIView[] v = screen.findViews(ids[i]);
            if (v == null) {
                v = new HMIView[0];
            }
            if (ids[i] == r.getModelID()) {
                HMIView[] g = new HMIView[v.length + 1];
                System.arraycopy(v, 0, g, 0, v.length);
                g[v.length] = l;
                v = g;
            }
            views[i] = v;
        }
        screen.setViews(ids, views);
        m.testRefs++;
        l.updateContent();
        return l;
    }

    /**
     * The HMI's dispatch of the queued model events (AbstractScreenWidget.processModelUpdateEvent
     * -> ModelEventPropagator): each view listed for the model id gets the event; a
     * LabelController re-reads its model (updateContent). Returns how many labels were updated.
     */
    static int dispatch(AbstractScreenWidget screen) {
        int n = 0;
        while (!LabelModel.testEvents.isEmpty()) {
            LabelModel m = (LabelModel) LabelModel.testEvents.elementAt(0);
            LabelModel.testEvents.removeElementAt(0);
            HMIView[] v = screen.findViews(m.testId);
            for (int i = 0; v != null && i < v.length; i++) {
                if (v[i] instanceof LabelController) {
                    ((LabelController) v[i]).updateContent();
                    n++;
                }
            }
        }
        return n;
    }

    static String rowsOf(Menu m) {
        StringBuffer sb = new StringBuffer();
        for (int i = 0; i < m.rows.size(); i++) {
            Object o = m.rows.elementAt(i);
            if (o instanceof MenuItemController) {
                MenuItemController r = (MenuItemController) o;
                sb.append('[').append(r.getType()).append(' ').append(r.getModelID()).append(' ').append(r.getLabelId()).append(']');
            } else if (o instanceof FocusCursorController) {
                sb.append("{FocusCursorController}");
            } else {
                sb.append('{').append(o).append('}');
            }
        }
        return sb.toString();
    }

    static HaCarUi.HaRow[] pageRows(Menu m) {
        Vector v = new Vector();
        for (int i = 0; i < m.rows.size(); i++) {
            if (m.rows.elementAt(i) instanceof HaCarUi.HaRow) {
                v.addElement(m.rows.elementAt(i));
            }
        }
        HaCarUi.HaRow[] r = new HaCarUi.HaRow[v.size()];
        v.copyInto(r);
        return r;
    }

    static void submenu() throws Exception {
        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_hmi_sub");
        dir.mkdirs();
        File settings = new File(dir, "settings.conf");
        File status = new File(dir, "hamib_status");
        File messages = new File(dir, "messages.log");
        write(settings, "enabled=1\nsend_location=0\nshow_popups=1\n# x\n");
        status.delete();
        messages.delete();
        HaCarUi.settingsPath = settings.getPath();
        HaCarUi.statusPath = status.getPath();
        HaCarUi.messagesPath = messages.getPath();
        HaCarUi.mode = HaCarUi.MODE_ON;
        HaCarUi.targetScreen = 600003;
        HaCarUi.targetDrawer = -1;
        HaCarUi.submenu = true;
        // 0.4 .. 0.9 host (hmi.conf host=adblue); the 1.0 default host auxheat: submenuAuxheat()
        HaCarUi.host = HaCarUi.HOST_ADBLUE;
        Fw fw = new Fw();
        HaCarUi.framework = fw;
        HaLog.deferred = true;
        AbstractScreenFactory.testLanguage = 4;

        // bank: 4 ChoiceModels + 10 LabelModels (0.6: 602926 position), ids outside the stock range
        HaCarUi.Bank bank = new HaCarUi.Bank(true);
        int[] ids = bank.getAllModelIds();
        ok("page bank: 14 models more", ids.length == 15 && ids[1] == 602900 && ids[4] == 602903 && ids[5] == 602920
                && ids[10] == 602925 && ids[11] == 602926 && ids[12] == 602930 && ids[14] == 602932,
                java.util.Arrays.toString(ids));
        for (int i = 2900; i <= 2932; i++) {
            bank.createModel(i);
        }
        ok("page bank: flag models", HaCarUi.FLAG_MODELS[0] != null && HaCarUi.FLAG_MODELS[3] != null
                && HaCarUi.FLAG_MODELS[0] == HaCarUi.enabledModel, "flags");
        ok("page bank: text models", HaCarUi.TEXT_MODELS[0] != null && HaCarUi.TEXT_MODELS[8] != null
                && "Stato: ...".equals(HaCarUi.TEXT_MODELS[0].getText()), "texts");
        ok("page bank: position model 602926 = text index 9", HaCarUi.TEXT_MODELS[9] != null
                && HaCarUi.TEXT_MODELS[9].testId == 602926 && "Posizione: ...".equals(HaCarUi.TEXT_MODELS[9].getText()),
                "position model");

        // every screen id except 600068 is the stock object; 600003 gets the entry row
        CarScreenFactory.testScreens.clear();
        Menu m3 = new Menu();
        m3.rows.addElement(new Item(4, 600918, -1, 600131, "Livello olio"));
        m3.rows.addElement(new Item(8, 600920, 600755, 600246, "Sospens. pneum.: sostit. ruote"));
        m3.rows.addElement(new Menu());
        TestScreen s3 = new TestScreen(new Main(m3));
        for (int id = 600000; id <= 600300; id++) {
            CarScreenFactory.testScreens.put(new Integer(id), id == 600003 ? (Object) s3 : new Built(id, null, null));
        }
        Menu pm = new Menu();
        LabelController title = new LabelController();
        W[] other = new W[3];
        Built page = adBlueScreen(pm, title, other);
        CarScreenFactory.testScreens.put(new Integer(600068), page);
        HMIView statusView = page.findViews(138)[0];
        HaCarUi.Factory f = new HaCarUi.Factory(fw);
        int same = 0, diff = 0;
        String diffIds = "";
        int[] extra = {599999, 600301, 600999, 601000, 602000, 2500140};
        for (int id = 600000; id <= 600300 + extra.length; id++) {
            int sid = id <= 600300 ? id : extra[id - 600301];
            Screen want = (Screen) CarScreenFactory.testScreens.get(new Integer(sid));
            Screen got = f.createScreen(sid, 0);
            if (sid == 600068) {
                continue;
            }
            if (got == want) {
                same++;
            } else {
                diff++;
                diffIds += " " + sid;
            }
        }
        ok("delegation: every other id is the stock screen", diff == 0 && same == 300 + extra.length,
                same + " same, " + diff + " different:" + diffIds);
        HaCarUi.HaRow[] entry = pageRows(m3);
        ok("entry row: one, after the last stock row", entry.length == 1 && m3.rows.elementAt(2) == entry[0], rowsOf(m3));
        f.createScreen(600003, 0);
        ok("entry row: not twice", pageRows(m3).length == 1, rowsOf(m3));
        HaCarUi.HaRow e = entry[0];
        ok("entry row: submenu, event 600019, no model", e.getType() == 4 && e.getEvent() == 600019 && e.getModelID() == -1
                && e.getLabelId() == 609500 && e.getInternalID() == 609500 && e.getWidgetID() == 61
                && e.role == HaCarUi.ROLE_ENTRY, e.getType() + " " + e.getEvent() + " " + e.getModelID());
        ok("entry row: stock row bitmaps", java.util.Arrays.equals(e.getBitmapIndices(), new int[] {39, 39, 39, 39}),
                java.util.Arrays.toString(e.getBitmapIndices()));

        // the page: stock rows and AdBlue widgets out, our 14 rows in (0.6: position last), title, conditions, views
        // 0.7: a focus cursor (role 1) after glass plate and scrollbar, before our rows
        HaCarUi.HaRow[] rows = pageRows(pm);
        ok("page: glassplate and scrollbar kept, AdBlue icon and stock rows gone, cursor added, 14 rows",
                ("{GlassplateController}{ScrollbarController}{FocusCursorController}"
                        + "[8 602900 609510][32 602920 609520][32 602921 609521][32 602922 609522][32 602923 609523]"
                        + "[32 602924 609524][32 602925 609525][8 602901 609511][8 602902 609512][8 602903 609513]"
                        + "[32 602930 609530][32 602931 609531][32 602932 609532][32 602926 609526]").equals(rowsOf(pm)),
                rowsOf(pm));
        // 0.7: the cause of "no red frame": the stock 600068 list has no role-1 child (focus cursor)
        Menu stockList = new Menu();
        adBlueScreen(stockList, new LabelController(), new W[3]);
        ok("0.7 cause: the stock AdBlue list has no focus cursor", stockList.getChildOfRole(1) == null, "role 1");
        AbstractWidget cur = pm.getChildOfRole(1);
        ok("cursor: a FocusCursorController in role 1 of the list, added once", cur instanceof FocusCursorController
                && pm.rows.indexOf(cur) == 2 && pm.rows.lastIndexOf(cur) == 2 && pm.testRoleAdds == 1, "" + cur);
        FocusCursorController fc = (FocusCursorController) cur;
        ok("cursor: built as in 600003 / 600053 (renderer, kzb 25/25, bounds, colours)",
                fc != null && fc.testRenderer instanceof FocusCursorRendererHigh
                        && ((FocusCursorRendererHigh) fc.testRenderer).testController == fc
                        && java.util.Arrays.equals(((FocusCursorRendererHigh) fc.testRenderer).testKzb, new int[] {25, 25})
                        && java.util.Arrays.equals(fc.testBounds, new int[] {0, 0, 100, 100})
                        && java.util.Arrays.equals(fc.testColorIndices, new int[] {1, 2, 4, 0}), "cursor set-up");
        boolean allFocusable = true;
        for (int i = 0; i < rows.length; i++) {
            allFocusable = allFocusable && rows[i].isFocusable();
        }
        ok("rows: all focusable (stock default, like the info rows of 600053); the first row is Attivo",
                allFocusable && rows[0].getType() == 8 && rows[0].getModelID() == 602900
                        && pm.rows.indexOf(rows[0]) == 3, "focusable");
        ok("page: main area keeps the list and the back button only",
                page.main.kids.size() == 2 && page.main.kids.elementAt(0) == pm && page.main.kids.elementAt(1) == other[1],
                page.main.kids.toString());
        ok("page: title", java.util.Arrays.equals(title.getTextIds(), new int[] {609500}),
                java.util.Arrays.toString(title.getTextIds()));
        ok("page: only the breadcrumb condition 601056 kept, with its two labels",
                java.util.Arrays.equals(page.getConditionIDs(), new int[] {601056}) && page.testConditionWidgets.length == 1
                        && page.testConditionWidgets[0].length == 2 && page.testConditionWidgets[0][0] == page.crumbs[0]
                        && page.testConditionWidgets[0][1] == page.crumbs[1],
                java.util.Arrays.toString(page.getConditionIDs()));
        ok("page: no stock text replacements", page.getReplacementIDs().length == 0, "replacements");
        ok("page: views = status bar + every model of our rows, sorted; checkbox rows as views, text ids empty",
                java.util.Arrays.equals(page.getViewIDs(), new int[] {138, 602900, 602901, 602902, 602903,
                        602920, 602921, 602922, 602923, 602924, 602925, 602926, 602930, 602931, 602932})
                && page.findViews(602926) != null && page.findViews(602926).length == 0
                && page.findViews(138)[0] == statusView && page.findViews(602900)[0] == rows[0]
                && page.findViews(602903)[0] == rows[9] && page.findViews(602920) != null
                && page.findViews(602920).length == 0 && page.findViews(602932).length == 0,
                java.util.Arrays.toString(page.getViewIDs()));
        ok("page: text rows know their model index", rows[1].textIdx == 0 && rows[6].textIdx == 5 && rows[10].textIdx == 6
                && rows[12].textIdx == 8 && rows[0].textIdx == -1 && rows[7].textIdx == -1, "textIdx");
        ok("page: empty message rows hidden, others visible", rows[10].isVisible() && !rows[11].isVisible()
                && !rows[12].isVisible() && rows[1].isVisible() && rows[0].isVisible(), "visibility");
        ok("page: position row last, text index 9, always visible", rows.length == 14 && rows[13].textIdx == 9
                && rows[13].getModelID() == 602926 && rows[13].getLabelId() == 609526 && rows[13].getType() == 32
                && rows[13].isVisible() && "location".equals(rows[13].name), "position row");
        // the stand-in of the stock builder: a screen that does NOT list the id (0.4) gets no label view
        Built bare = new Built(600068, null, null);
        bare.setViews(new int[] {138, 602900}, new HMIView[][] {{statusView}, {rows[0]}});
        HaCarUi.HaRow probeRow = HaCarUi.newPageText(null, 0, 602920, 609520, "probe", 0);
        configureTextRow(bare, probeRow, new LabelModel(602920));
        ok("0.4 cause: an id not in the view table gets no label view", bare.findViews(602920) == null, "views");
        boolean roles = true;
        for (int i = 0; i < rows.length; i++) {
            roles = roles && rows[i].role == HaCarUi.ROLE_SUB;
        }
        ok("page: rows counted for polling", roles, "roles");
        ok("page: checkbox set-up", rows[7].getWidgetID() == 1 && rows[7].getMapping()[1][0] == 1
                && rows[7].getInfolineTextIdEnabled() == 0, "checkbox");
        ok("page: text rows like the stock 600068 rows", rows[1].getGlassplateInsetsTop() == 45
                && rows[1].getGlassplateInsetsBottom() == 6 && !rows[1].testInfoLineEnabled, "insets");
        ok("page: texts", "Attivo".equals(f.getText(609510)) && "Invia posizione".equals(f.getText(609511))
                && "Mostra popup".equals(f.getText(609512)) && "Tunnel SSH consentito".equals(f.getText(609513))
                && "Stato: ...".equals(f.getText(609520)) && "Messaggi: ...".equals(f.getText(609530))
                && "Posizione: ...".equals(f.getText(609526)) && f.getText(609527) == null
                && f.getText(609514) == null && f.getText(609540) == null, f.getText(609510));

        // row_style=checkbox: 600068 untouched, 600003 gets the 0.3 checkbox row
        HaCarUi.submenu = false;
        Menu pm2 = new Menu();
        Built page2 = adBlueScreen(pm2, new LabelController(), new W[3]);
        CarScreenFactory.testScreens.put(new Integer(600068), page2);
        String before = rowsOf(pm2);
        ok("checkbox style: 600068 stock", f.createScreen(600068, 0) == page2 && before.equals(rowsOf(pm2))
                && page2.getConditionIDs().length == 2, rowsOf(pm2));
        Menu m3b = new Menu();
        m3b.rows.addElement(new Item(8, 600920, 600755, 600246, "Sospens. pneum.: sostit. ruote"));
        CarScreenFactory.testScreens.put(new Integer(600003), new TestScreen(new Main(m3b)));
        f.createScreen(600003, 0);
        HaCarUi.HaRow[] cb = pageRows(m3b);
        ok("checkbox style: 0.3 row in 600003", cb.length == 1 && cb[0].getType() == 8 && cb[0].getModelID() == 602900
                && cb[0].getInfolineTextIdEnabled() == 609501 && cb[0].getEvent() == 0, rowsOf(m3b));
        HaCarUi.submenu = true;

        // page not buildable: stock screen kept; a failing change: a fresh stock screen
        Built noMenu = new Built(600068, new Box(new AbstractWidget[0]), null);
        CarScreenFactory.testScreens.put(new Integer(600068), noMenu);
        ok("no menu list: stock kept", f.createScreen(600068, 0) == noMenu, "not stock");
        Menu bm = new Menu();
        Built badPage = adBlueScreen(bm, new LabelController(), new W[3]);
        Built failing = new Failing(badPage);
        CarScreenFactory.testScreens.put(new Integer(600068), failing);
        int calls = CarScreenFactory.testCalls;
        Screen got = f.createScreen(600068, 0);
        ok("failing change: stock factory asked again", CarScreenFactory.testCalls == calls + 2 && got == failing,
                (CarScreenFactory.testCalls - calls) + " calls");

        // no work while the page is hidden, nor with only the entry row on screen
        HaCarUi.HaRow[] live = pageRows(pm);
        write(status, "state=ok\nlast_push_ok=1200\nlast_error=\nignition=1\nversion=0.3.3\nparked=0\ndsi_connected=1\n"
                + "uptime=1245\ntunnel=up\ntunnel_allowed=1\nignition_known=1\nconnection=kept\n");
        writeUtf8(messages, "100 m1 Primo messaggio\n200 m2 Secondo\n300 m3 Terzo è ok\n400 m4 Quarto 😀\n");
        int r0 = HaCarUi.fileReads, mr0 = HaCarUi.messageReads;
        long w = HaCarUi.step();
        w = HaCarUi.step();
        ok("nothing shown: no reads", HaCarUi.fileReads == r0 && HaCarUi.messageReads == mr0, "reads "
                + (HaCarUi.fileReads - r0) + "/" + (HaCarUi.messageReads - mr0));
        ok("nothing shown: texts untouched", "Stato: ...".equals(HaCarUi.TEXT_MODELS[0].getText()), HaCarUi.TEXT_MODELS[0].getText());
        // the entry row in 600003: ONE read, so the page opens with current texts (0.4: the last visit's)
        e.afterConnected();
        w = HaCarUi.step();
        ok("entry row shown: one read", HaCarUi.fileReads == r0 + 1 && HaCarUi.messageReads == mr0 + 1, "reads "
                + (HaCarUi.fileReads - r0) + "/" + (HaCarUi.messageReads - mr0));
        ok("entry row shown: texts ready before the page opens", "Stato: Online".equals(HaCarUi.TEXT_MODELS[0].getText())
                && HaCarUi.TEXT_MODELS[6].getText().startsWith("Messaggio, 14 min fa: Quarto"), HaCarUi.TEXT_MODELS[0].getText());
        ok("entry row shown: message rows with text visible", rows[11].isVisible() && rows[12].isVisible(), "visibility");
        for (int i = 0; i < 3; i++) {
            w = HaCarUi.step();
        }
        ok("entry row shown: no more reads, no timer", HaCarUi.fileReads == r0 + 1 && HaCarUi.messageReads == mr0 + 1
                && w == 0L, "reads " + (HaCarUi.fileReads - r0) + ", wait " + w);
        e.disconnecting();

        // page shown: status rows, messages newest first, options synced from settings.conf
        for (int i = 0; i < live.length; i++) {
            live[i].afterConnected();
        }
        ok("shown: counted", HaCarUi.subShown == 14 && HaCarUi.shownRows == 14, HaCarUi.subShown + " " + HaCarUi.shownRows);
        // the HMI configures each text row as it connects (stand-in of the stock builder)
        LabelController[] labels = new LabelController[live.length];
        for (int i = 0; i < live.length; i++) {
            if (live[i].textIdx >= 0) {
                labels[i] = configureTextRow(page, live[i], HaCarUi.TEXT_MODELS[live[i].textIdx]);
            }
        }
        ok("shown: the stock builder adds each label to its model's views", page.findViews(602920).length == 1
                && page.findViews(602920)[0] == labels[1] && page.findViews(602932)[0] == labels[12]
                && page.findViews(602900)[0] == rows[0], "" + page.findViews(602920).length);
        ok("shown: first frame = current texts (no placeholder)", "Stato: Online".equals(labels[1].getText())
                && "Stato: Online".equals(rows[1].getMainLabelText())
                && labels[10].getText().startsWith("Messaggio, 14 min fa: Quarto"), labels[1].getText());
        // 0.7: the stock initial focus is the first active row (child 3 = Attivo, after glass
        // plate, scrollbar and cursor); the focus job runs on every round while shown
        pm.testFocused = new MenuItemIndex(3, 0);
        int fj = HaCarUi.focusJobs;
        w = HaCarUi.step();
        dispatch(page);
        ok("shown: 2 s rounds", w == 2000L, "wait " + w);
        ok("focus: one focus job per round while shown", HaCarUi.focusJobs == fj + 1, "" + (HaCarUi.focusJobs - fj));
        ok("shown: read", HaCarUi.fileReads == r0 + 2 && HaCarUi.messageReads == mr0 + 1, "reads "
                + (HaCarUi.fileReads - r0) + "/" + (HaCarUi.messageReads - mr0));
        pm.testFocused = new MenuItemIndex(10, 0);              // knob turned to "Invia posizione"
        HaCarUi.step();
        dispatch(page);
        HaCarUi.step();                                         // unchanged: no second "moved" line
        dispatch(page);
        pm.testFocused = new MenuItemIndex(16, 0);              // the last row, Posizione
        HaCarUi.step();
        dispatch(page);
        ok("focus: jobs go on while shown", HaCarUi.focusJobs == fj + 4, "" + (HaCarUi.focusJobs - fj));
        pm.testFocused = new MenuItemIndex(3, 0);
        String[] t = new String[10];
        for (int i = 0; i < 10; i++) {
            t[i] = HaCarUi.TEXT_MODELS[i].getText();
        }
        ok("position row (gps off in this test)", "Posizione: spenta (hmi.conf gps=off)".equals(t[9])
                && t[9].equals(labels[13].getText()), t[9]);
        ok("status row 1", "Stato: Online".equals(t[0]), t[0]);
        ok("status row 2", t[1] != null && t[1].startsWith("Ultimo invio: ") && t[1].endsWith(" s fa"), t[1]);
        ok("status row 3", "Connessione: HA aperta, dati auto collegati".equals(t[2]), t[2]);
        ok("status row 4", "Quadro: acceso".equals(t[3]), t[3]);
        ok("status row 5", "Tunnel SSH: aperto".equals(t[4]), t[4]);
        ok("status row 6", "Versione: demone 0.3.3, menu 1.0".equals(t[5]), t[5]);
        ok("message 1 = newest", t[6] != null && t[6].startsWith("Messaggio, 14 min fa: Quarto 😀"), t[6]);
        ok("message 2", t[7] != null && t[7].startsWith("Messaggio, 15 min fa: Terzo è ok"), t[7]);
        ok("message 3", t[8] != null && t[8].startsWith("Messaggio, 17 min fa: Secondo"), t[8]);
        ok("label fallback text = model text", t[0].equals(f.getText(609520)) && t[6].equals(f.getText(609530)), f.getText(609520));
        ok("options synced", HaCarUi.FLAG_MODELS[0].getValue() == 1 && HaCarUi.FLAG_MODELS[1].getValue() == 0
                && HaCarUi.FLAG_MODELS[2].getValue() == 1 && HaCarUi.FLAG_MODELS[3].getValue() == 1, "flags");
        int sets = HaCarUi.TEXT_MODELS[3].testSets;
        HaCarUi.step();
        ok("unchanged: messages.log not read again, no text job", HaCarUi.messageReads == mr0 + 1
                && HaCarUi.TEXT_MODELS[3].testSets == sets, "re-read");
        writeUtf8(messages, "100 m1 Primo messaggio\n200 m2 Secondo\n300 m3 Terzo è ok\n400 m4 Quarto 😀\n"
                + "1200 m5 Nuovo\n");
        messages.setLastModified(System.currentTimeMillis() + 5000);
        HaCarUi.step();
        ok("new message: read again", HaCarUi.messageReads == mr0 + 2
                && HaCarUi.TEXT_MODELS[6].getText().startsWith("Messaggio, 4")
                && HaCarUi.TEXT_MODELS[6].getText().endsWith(" s fa: Nuovo")
                && HaCarUi.TEXT_MODELS[7].getText().startsWith("Messaggio, 14 min fa: Quarto"), HaCarUi.TEXT_MODELS[6].getText());
        int upd = dispatch(page);
        ok("live refresh: the model event reaches the labels while shown", upd >= 3
                && HaCarUi.TEXT_MODELS[6].getText().equals(labels[10].getText())
                && HaCarUi.TEXT_MODELS[7].getText().equals(rows[11].getMainLabelText())
                && HaCarUi.TEXT_MODELS[8].getText().equals(labels[12].getText()), upd + " " + labels[10].getText());

        // a status change while shown: next round, the label shows it
        write(status, "state=ok\nlast_push_ok=1200\nlast_error=\nignition=1\nversion=0.3.3\nparked=0\ndsi_connected=1\n"
                + "uptime=1245\ntunnel=down\ntunnel_allowed=1\nignition_known=1\nconnection=kept\n");
        HaCarUi.step();
        dispatch(page);
        ok("live refresh: status row 5", labels[5].getText() != null && labels[5].getText().startsWith("Tunnel SSH: ")
                && !"Tunnel SSH: aperto".equals(labels[5].getText())
                && labels[5].getText().equals(HaCarUi.TEXT_MODELS[4].getText()), labels[5].getText());

        // the event path broken (event lost): the read-back check finds the stale label and updates it
        write(status, "state=ok\nlast_push_ok=1200\nlast_error=\nignition=0\nversion=0.3.3\nparked=0\ndsi_connected=1\n"
                + "uptime=1245\ntunnel=down\ntunnel_allowed=1\nignition_known=1\nconnection=kept\n");
        HaCarUi.step();
        LabelModel.testEvents.removeAllElements();
        ok("lost event: label stale", !"Quadro: spento".equals(labels[4].getText())
                && "Quadro: spento".equals(HaCarUi.TEXT_MODELS[3].getText()), labels[4].getText());
        int rep = AbstractWidget.testRepaints;
        HaCarUi.step();
        dispatch(page);
        ok("lost event: check updated the label and repainted", "Quadro: spento".equals(labels[4].getText())
                && AbstractWidget.testRepaints > rep, labels[4].getText());

        // messages.log appears while the page is open: rows filled and made visible at the next round
        messages.delete();
        HaCarUi.step();
        dispatch(page);
        ok("no messages.log: one row, empty rows hidden", "Messaggi: nessuno".equals(labels[10].getText())
                && !rows[11].isVisible() && !rows[12].isVisible() && "".equals(HaCarUi.TEXT_MODELS[7].getText()),
                labels[10].getText());
        writeUtf8(messages, "1240 m7 Appena arrivato\n");
        HaCarUi.step();
        dispatch(page);
        ok("messages.log appears while open: shown at the next round", labels[10].getText() != null
                && labels[10].getText().endsWith(": Appena arrivato") && !rows[11].isVisible(), labels[10].getText());
        writeUtf8(messages, "1240 m7 Appena arrivato\n1241 m8 Secondo arrivo\n");
        messages.setLastModified(System.currentTimeMillis() + 7000);
        HaCarUi.step();
        dispatch(page);
        ok("second message while open: row 2 visible", rows[11].isVisible() && labels[11].getText() != null
                && labels[11].getText().endsWith(": Appena arrivato") && labels[10].getText().endsWith(": Secondo arrivo"),
                labels[11].getText());

        // option toggles: models at once, ONE write by the worker, other lines kept
        ((DefaultChoiceListener) HaCarUi.FLAG_MODELS[2].testListener).itemSelected(602902, 0, 0, 0);
        ((DefaultChoiceListener) HaCarUi.FLAG_MODELS[3].testListener).itemSelected(602903, 0, 0, 0);
        ok("toggle: models", HaCarUi.FLAG_MODELS[2].getValue() == 0 && HaCarUi.FLAG_MODELS[3].getValue() == 0, "models");
        ok("toggle: file untouched on the HMI thread", "enabled=1\nsend_location=0\nshow_popups=1\n# x\n"
                .equals(HamibFiles.readText(settings.getPath())), HamibFiles.readText(settings.getPath()));
        HaCarUi.step();
        ok("toggle: written by the worker", "enabled=1\nsend_location=0\nshow_popups=0\n# x\ntunnel_allowed=0\n"
                .equals(HamibFiles.readText(settings.getPath())), HamibFiles.readText(settings.getPath()));
        ok("toggle: no temp left", !new File(HamibFiles.tempPath(settings.getPath())).exists(), "temp");
        ((DefaultChoiceListener) HaCarUi.FLAG_MODELS[1].testListener).itemSelected(602901, 1, 0, 0);
        HaCarUi.step();
        ok("toggle send_location", "enabled=1\nsend_location=1\nshow_popups=0\n# x\ntunnel_allowed=0\n"
                .equals(HamibFiles.readText(settings.getPath())), HamibFiles.readText(settings.getPath()));
        ((DefaultChoiceListener) HaCarUi.FLAG_MODELS[0].testListener).itemSelected(602900, 0, 0, 0);
        HaCarUi.step();
        ok("toggle Attivo", "enabled=0\nsend_location=1\nshow_popups=0\n# x\ntunnel_allowed=0\n"
                .equals(HamibFiles.readText(settings.getPath())), HamibFiles.readText(settings.getPath()));
        int seq = HaCarUi.writeSeq;
        new HaCarUi.UiJob(HaCarUi.UiJob.SYNC_MODEL, 1, seq - 1, 2).run();
        ok("stale sync dropped", HaCarUi.FLAG_MODELS[2].getValue() == 0, "" + HaCarUi.FLAG_MODELS[2].getValue());
        write(settings, "enabled=0\nsend_location=1\nshow_popups=1\n# x\ntunnel_allowed=0\n");   // "by hand"
        HaCarUi.step();
        ok("external change synced while shown", HaCarUi.FLAG_MODELS[2].getValue() == 1, "" + HaCarUi.FLAG_MODELS[2].getValue());

        // English HMI
        AbstractScreenFactory.testLanguage = 9;
        ok("english label", "Active".equals(f.getText(609510)) && "Allow SSH tunnel".equals(f.getText(609513)), f.getText(609510));
        HaCarUi.step();
        ok("english status", "State: Online".equals(HaCarUi.TEXT_MODELS[0].getText())
                && HaCarUi.TEXT_MODELS[6].getText().startsWith("Message, "), HaCarUi.TEXT_MODELS[0].getText());
        AbstractScreenFactory.testLanguage = 4;
        f.getText(609510);

        // hidden again: no reads, no timer, even when files change
        String lastState = HaCarUi.TEXT_MODELS[0].getText();
        for (int i = 0; i < live.length; i++) {
            live[i].disconnecting();
        }
        ok("hidden: counts", HaCarUi.subShown == 0 && HaCarUi.shownRows == 0, HaCarUi.subShown + " " + HaCarUi.shownRows);
        int r1 = HaCarUi.fileReads, mr1 = HaCarUi.messageReads, fj1 = HaCarUi.focusJobs;
        write(status, "state=offline\nlast_push_ok=1200\nuptime=1300\n");
        writeUtf8(messages, "1300 m6 Ancora\n");
        messages.setLastModified(System.currentTimeMillis() + 10000);
        for (int i = 0; i < 5; i++) {
            w = HaCarUi.step();
        }
        ok("hidden: no reads", HaCarUi.fileReads == r1 && HaCarUi.messageReads == mr1, "reads");
        ok("hidden: no timer", w == 0L, "wait " + w);
        ok("hidden: no focus job", HaCarUi.focusJobs == fj1, "" + (HaCarUi.focusJobs - fj1));
        // a press while hidden (cannot happen on the page, but the write path must still work)
        ((DefaultChoiceListener) HaCarUi.FLAG_MODELS[0].testListener).itemSelected(602900, 1, 0, 0);
        HaCarUi.step();
        ok("hidden: press written, texts not re-read", HamibFiles.readText(settings.getPath()).startsWith("enabled=1\n")
                && HaCarUi.messageReads == mr1 && lastState.equals(HaCarUi.TEXT_MODELS[0].getText()),
                HamibFiles.readText(settings.getPath()));

        // reopen after messages.log changed while closed: the entry row's read prepares the
        // texts, the rows show them as they connect (label re-reads the model), no stale frame
        e.afterConnected();
        HaCarUi.step();
        ok("reopen: entry row read the new texts", HaCarUi.messageReads == mr1 + 1
                && HaCarUi.TEXT_MODELS[6].getText().endsWith(": Ancora")
                && HaCarUi.TEXT_MODELS[0].getText().startsWith("Stato: offline"), HaCarUi.TEXT_MODELS[6].getText());
        e.disconnecting();
        for (int i = 0; i < live.length; i++) {
            live[i].afterConnected();
            if (labels[i] != null) {
                labels[i].updateContent();          // LabelController.initializeWidget on connect
            }
        }
        ok("reopen: first frame current", labels[10].getText().endsWith(": Ancora") && labels[1].getText().startsWith("Stato: offline")
                && !rows[11].isVisible(), labels[10].getText());
        w = HaCarUi.step();
        dispatch(page);
        ok("reopen: polling again", w == 2000L && HaCarUi.subShown == 14, "wait " + w);
        for (int i = 0; i < live.length; i++) {
            live[i].disconnecting();
        }

        HaCarUi.step();
        String log = log();
        ok("log: entry row", log.indexOf("submenu row added to screen 600003 at index 2 (host adblue: event 600019 "
                + "-> state 600044 -> screen 600068)") >= 0, log);
        ok("log: page built", log.indexOf("submenu screen 600068 built (host adblue, state 600044, event 600019): "
                + "7 stock rows (HaCarUiTest$Item) and 5 stock widgets (HaCarUiTest$W) removed, "
                + "14 rows added, title set, decorations HaCarUiTest$W HaCarUiTest$W, removed HaCarUiTest$Icon, "
                + "main area HaCarUiTest$Menu HaCarUiTest$W, breadcrumb condition 601056 kept (601836, 604318), views 15, "
                + "empty message rows hidden 2, focus cursor added (FocusCursorController, role 1), rows focusable 14/14\n") >= 0, log);
        ok("log: focus when shown (focused row, cursor, focusable rows)", log.indexOf("submenu focus: child 3 = row 0 enabled; "
                + "cursor FocusCursorController (ours), on screen yes, hidden by the menu no; rows (F focusable, - not, h hidden):"
                + " 0F 1F 2F 3F 4F 5F 6F 7F 8F 9F 10F 11F 12F 13F\n") >= 0, log);
        ok("log: focus moves with the knob, once per change", log.indexOf("submenu focus moved: child 10 = row 7 send_location\n") >= 0
                && log.indexOf("submenu focus moved: child 16 = row 13 location\n") >= 0
                && count(log, "submenu focus moved: child 10 ") == 1 && count(log, "submenu focus moved: ") == 3, log);
        ok("log: full focus line again on reopen, empty message rows hidden", count(log, "submenu focus: ") == 2
                && log.indexOf(" 9F 10F 11h 12h 13F\n") >= 0, log);
        ok("log: rows focusable", log.indexOf("submenu row 0 enabled: type 8, model 602900, text 609510, focusable yes\n") >= 0
                && log.indexOf("submenu row 1 status1: type 32, model 602920, text 609520, focusable yes\n") >= 0, log);
        ok("log: prefetch", log.indexOf("submenu texts prefetched (page not shown): ") >= 0, log);
        ok("log: polls go on while shown", log.indexOf("submenu poll 1: ") >= 0 && log.indexOf("submenu poll 2: ") >= 0
                && log.indexOf("submenu poll 3: ") >= 0, log);
        ok("log: update path", log.indexOf("via LabelModel.setText (model event path), model 602920 connected yes, "
                + "views for 602920: label\n") >= 0, log);
        ok("log: read-back ok", log.indexOf("submenu view check: 10 text rows shown, 10 show the model text (path: model event); "
                + "model 602920 connected yes, views for 602920: label\n") >= 0, log);
        ok("log: read-back stale + fixed", log.indexOf(" STALE -> direct label update (updateContent + triggerRepaint), ") >= 0
                && log.indexOf("[status4: view \"Quadro: acceso\" model \"Quadro: spento\"]") >= 0, log);
        ok("log: breadcrumbs", log.indexOf("submenu breadcrumbs: 601836 visible \"Serv. & contr.\" | 604318 visible \"Ricerca\"") >= 0, log);
        ok("log: each row", log.indexOf("submenu row 0 enabled: type 8, model 602900, text 609510") >= 0
                && log.indexOf("submenu row 12 message3: type 32, model 602932, text 609532") >= 0
                && log.indexOf("submenu row 13 location: type 32, model 602926, text 609526") >= 0, log);
        ok("log: our text ids free", log.indexOf("submenu texts: stock text none for all our ids (609500..609540)") >= 0, log);
        ok("log: not built / failed", log.indexOf("submenu screen 600068 not built (host adblue, screen id 600068, "
                + "no menu list)") >= 0 && log.indexOf("submenu screen 600068 failed (host adblue, fresh stock screen returned)") >= 0,
                log);
        ok("log: entry shown / hidden", log.indexOf("submenu row shown, type 4") >= 0 && log.indexOf("submenu row hidden") >= 0, log);
        ok("log: page shown / hidden", log.indexOf("submenu shown") >= 0 && log.indexOf("submenu hidden") >= 0
                && log.indexOf("submenu row status1 shown, type 32") >= 0, log);
        ok("log: texts once per visit", log.indexOf("submenu texts: Stato: Online | Ultimo invio: ") >= 0, log);
        ok("log: toggles", log.indexOf("toggle show_popups=0") >= 0 && log.indexOf("settings.conf show_popups=0") >= 0
                && log.indexOf("settings.conf tunnel_allowed=0") >= 0 && log.indexOf("settings.conf enabled=0") >= 0, log);
        ok("log: sync", log.indexOf("checkbox show_popups=1 (from settings.conf)") >= 0, log);
        ok("log: messages", log.indexOf("messages.log: ") >= 0, log);

        // 0.7 variants: hmi.conf cursor=off (= the 0.6 page, no cursor), a list that already has one
        HaCarUi.cursorOn = false;
        Menu offList = new Menu();
        CarScreenFactory.testScreens.put(new Integer(600068), adBlueScreen(offList, new LabelController(), new W[3]));
        f.createScreen(600068, 0);
        ok("cursor=off: no cursor (the 0.6 page)", offList.getChildOfRole(1) == null && offList.testRoleAdds == 0
                && pageRows(offList).length == 14, rowsOf(offList));
        HaCarUi.cursorOn = true;
        Menu withCursor = new Menu();
        Built cPage = adBlueScreen(withCursor, new LabelController(), new W[3]);
        FocusCursorController own = new FocusCursorController();
        withCursor.add(own, 1);
        CarScreenFactory.testScreens.put(new Integer(600068), cPage);
        f.createScreen(600068, 0);
        ok("list with a cursor already: kept, none added", withCursor.getChildOfRole(1) == own
                && withCursor.testRoleAdds == 1 && withCursor.rows.indexOf(own) >= 0 && pageRows(withCursor).length == 14,
                rowsOf(withCursor));
        HaCarUi.step();
        String log2 = log();
        ok("log: cursor off", log2.indexOf(", focus cursor none (hmi.conf cursor=off), rows focusable 14/14\n") >= 0, log2);
        ok("log: stock cursor kept", log2.indexOf(", focus cursor stock kept (FocusCursorController), rows focusable 14/14\n") >= 0,
                log2);
    }

    // ------------------------------------------------------------------ 1.0: host auxheat (600140)

    /**
     * Screen 600140 as CarScreenBag2.cAROPTAUXHEATTIMER2MAIN builds it (structure only, read with
     * javap -c): list with glass plate (role 4, 0/0/900/100), focus cursor (role 1), scrollbar
     * (role 3, 605/12/5/302) and the timer row (AuxHeaterProgrammingWidgetController, a
     * MenuItemController of type 1026, model 600729); main area: the list and a
     * DisclaimerController (600731); title 602134, one breadcrumb 602339; views 138, 600729,
     * 600731; no condition, no replacement. other = glass, cursor, scrollbar, timer row, disclaimer.
     */
    static Built auxHeatScreen(Menu menu, LabelController title, AbstractWidget[] other) {
        W glass = new W("GlassplateController", -1);
        glass.setBounds(0, 0, 900, 100);
        FocusCursorController cursor = new FocusCursorController();
        cursor.setBounds(0, 0, 100, 100);
        W scroll = new W("ScrollbarController", -1);
        scroll.setBounds(605, 12, 5, 302);
        menu.add(glass, 4);
        menu.add(cursor, 1);
        menu.add(scroll, 3);
        Item timer = new Item(1026, 602135, 600729, 600396, "Timer 2");
        timer.setGlassplateInsetsTop(7);
        timer.setGlassplateInsetsBottom(6);
        menu.add(timer);
        W disc = new W("DisclaimerController", 600731);
        TitleBarWidget tb = new TitleBarWidget();
        title.setTextIds(new int[] {602134});
        tb.testTitles.add(title);
        LabelController c0 = crumb(602339, "Standheizung");
        tb.testCrumbs.add(c0);
        Built s = new Built(600140, new Box(new AbstractWidget[] {menu, disc}), new Box(new AbstractWidget[] {tb}));
        s.crumbs = new LabelController[] {c0};
        W status = new W("StatusBarStubController", 138);
        s.setViews(new int[] {138, 600729, 600731}, new HMIView[][] {{status}, {timer}, {disc}});
        other[0] = glass;
        other[1] = cursor;
        other[2] = scroll;
        other[3] = timer;
        other[4] = disc;
        return s;
    }

    static void submenuAuxheat() throws Exception {
        HaCarUi.mode = HaCarUi.MODE_ON;
        HaCarUi.targetScreen = 600003;
        HaCarUi.targetDrawer = -1;
        HaCarUi.submenu = true;
        HaCarUi.cursorOn = true;
        HaCarUi.popupsOn = false;
        HaCarUi.gpsOn = false;
        HaCarUi.extraOn = false;
        HaCarUi.engineOn = false;
        HaCarUi.host = HaCarUi.HOST_AUXHEAT;
        Fw fw = new Fw();
        HaCarUi.framework = fw;
        HaLog.deferred = true;
        AbstractScreenFactory.testLanguage = 4;
        ok("auxheat: event 600153 -> state 600166 -> screen 600140", HaCarUi.hostEvent() == 600153
                && HaCarUi.HOST_STATES[HaCarUi.host] == 600166 && HaCarUi.hostScreen() == 600140
                && "auxheat".equals(HaCarUi.hostName()), HaCarUi.hostEvent() + " " + HaCarUi.hostScreen());
        ok("auxheat: the default host of hmi.conf", HamibFiles.host(null) == HaCarUi.HOST_AUXHEAT
                && HamibFiles.host("mode=on\nrow_style=submenu\n") == HaCarUi.HOST_AUXHEAT, "default");

        // every screen id except 600140 is the stock object, the AdBlue page 600068 included
        CarScreenFactory.testScreens.clear();
        Menu m3 = new Menu();
        m3.rows.addElement(new Item(4, 600918, -1, 600131, "Livello olio"));
        TestScreen s3 = new TestScreen(new Main(m3));
        for (int id = 600000; id <= 600300; id++) {
            CarScreenFactory.testScreens.put(new Integer(id), id == 600003 ? (Object) s3 : new Built(id, null, null));
        }
        Menu adm = new Menu();
        Built adblue = adBlueScreen(adm, new LabelController(), new W[3]);
        CarScreenFactory.testScreens.put(new Integer(600068), adblue);
        String adBefore = rowsOf(adm);
        Menu pm = new Menu();
        LabelController title = new LabelController();
        AbstractWidget[] other = new AbstractWidget[5];
        Built page = auxHeatScreen(pm, title, other);
        CarScreenFactory.testScreens.put(new Integer(600140), page);
        HMIView statusView = page.findViews(138)[0];
        HaCarUi.Factory f = new HaCarUi.Factory(fw);
        int same = 0, diff = 0;
        String diffIds = "";
        int[] extra = {599999, 600301, 600999, 601000, 602000, 2500140};
        for (int id = 600000; id <= 600300 + extra.length; id++) {
            int sid = id <= 600300 ? id : extra[id - 600301];
            Screen want = (Screen) CarScreenFactory.testScreens.get(new Integer(sid));
            Screen got = f.createScreen(sid, 0);
            if (sid == 600140) {
                continue;
            }
            if (got == want) {
                same++;
            } else {
                diff++;
                diffIds += " " + sid;
            }
        }
        ok("auxheat delegation: every other id is the stock screen (600068 too)", diff == 0 && same == 300 + extra.length,
                same + " same, " + diff + " different:" + diffIds);
        ok("auxheat: the AdBlue page 600068 stays stock, untouched (rows, widgets, conditions, views)",
                adBefore.equals(rowsOf(adm)) && pageRows(adm).length == 0 && adblue.main.kids.size() == 7
                        && adblue.getConditionIDs().length == 2 && adblue.findViews(600684) != null, rowsOf(adm));
        HaCarUi.HaRow[] entry = pageRows(m3);
        ok("auxheat entry row: one, submenu, event 600153, no model", entry.length == 1 && m3.rows.elementAt(1) == entry[0]
                && entry[0].getType() == 4 && entry[0].getEvent() == 600153 && entry[0].getModelID() == -1
                && entry[0].getLabelId() == 609500 && entry[0].getWidgetID() == 61, rowsOf(m3));

        // the page: timer row and disclaimer out, stock cursor kept, our 14 rows in, title, breadcrumb, views, geometry
        HaCarUi.HaRow[] rows = pageRows(pm);
        ok("auxheat page: glass plate, stock cursor and scrollbar kept, timer row gone, 14 rows",
                ("{GlassplateController}{FocusCursorController}{ScrollbarController}"
                        + "[8 602900 609510][32 602920 609520][32 602921 609521][32 602922 609522][32 602923 609523]"
                        + "[32 602924 609524][32 602925 609525][8 602901 609511][8 602902 609512][8 602903 609513]"
                        + "[32 602930 609530][32 602931 609531][32 602932 609532][32 602926 609526]").equals(rowsOf(pm)),
                rowsOf(pm));
        ok("auxheat page: the timer widget is gone", pm.rows.indexOf(other[3]) < 0, rowsOf(pm));
        ok("auxheat page: the stock cursor stays in role 1, none added", pm.getChildOfRole(1) == other[1]
                && pm.testRoleAdds == 3 && java.util.Arrays.equals(other[1].testBounds, new int[] {0, 0, 100, 100}),
                "" + pm.getChildOfRole(1));
        ok("auxheat page: main area keeps only the list (disclaimer 600731 gone)", page.main.kids.size() == 1
                && page.main.kids.elementAt(0) == pm, page.main.kids.toString());
        ok("auxheat page: title 609500", java.util.Arrays.equals(title.getTextIds(), new int[] {609500}),
                java.util.Arrays.toString(title.getTextIds()));
        ok("auxheat page: breadcrumb 602339 -> 601836 (the 600003 pages' breadcrumb)",
                java.util.Arrays.equals(page.crumbs[0].getTextIds(), new int[] {601836}),
                java.util.Arrays.toString(page.crumbs[0].getTextIds()));
        ok("auxheat page: no condition, no replacement", page.getConditionIDs().length == 0
                && page.testConditionWidgets.length == 0 && page.getReplacementIDs().length == 0, "conditions");
        ok("auxheat page: views = status bar + our models, the timer and disclaimer views dropped",
                java.util.Arrays.equals(page.getViewIDs(), new int[] {138, 602900, 602901, 602902, 602903,
                        602920, 602921, 602922, 602923, 602924, 602925, 602926, 602930, 602931, 602932})
                && page.findViews(600729) == null && page.findViews(600731) == null
                && page.findViews(138)[0] == statusView && page.findViews(602900)[0] == rows[0]
                && page.findViews(602920).length == 0, java.util.Arrays.toString(page.getViewIDs()));
        ok("auxheat page: list geometry of 600068 (scrollbar 933/12/5/302, glass plate 0/0/100/100)",
                java.util.Arrays.equals(other[2].testBounds, new int[] {933, 12, 5, 302})
                        && java.util.Arrays.equals(other[0].testBounds, new int[] {0, 0, 100, 100}),
                java.util.Arrays.toString(other[2].testBounds) + " " + java.util.Arrays.toString(other[0].testBounds));
        ok("auxheat page: text rows with the stock text-row insets 7/6", rows[1].getGlassplateInsetsTop() == 7
                && rows[1].getGlassplateInsetsBottom() == 6 && !rows[1].testInfoLineEnabled, "insets");
        boolean allFocusable = true, roles = true;
        for (int i = 0; i < rows.length; i++) {
            allFocusable = allFocusable && rows[i].isFocusable();
            roles = roles && rows[i].role == HaCarUi.ROLE_SUB;
        }
        ok("auxheat page: rows focusable and polled, Attivo first after the decorations", allFocusable && roles
                && rows[0].getModelID() == 602900 && pm.rows.indexOf(rows[0]) == 3, "rows");

        // shown: the labels follow their models (stock path stand-in), 2 s rounds; hidden: no timer
        for (int i = 0; i < rows.length; i++) {
            rows[i].afterConnected();
        }
        ok("auxheat shown: counted", HaCarUi.subShown == 14, "" + HaCarUi.subShown);
        LabelController[] labels = new LabelController[rows.length];
        for (int i = 0; i < rows.length; i++) {
            if (rows[i].textIdx >= 0) {
                labels[i] = configureTextRow(page, rows[i], HaCarUi.TEXT_MODELS[rows[i].textIdx]);
            }
        }
        long w = HaCarUi.step();
        dispatch(page);
        HaCarUi.step();
        dispatch(page);
        w = HaCarUi.step();
        dispatch(page);
        ok("auxheat shown: 2 s rounds", w == 2000L, "wait " + w);
        ok("auxheat shown: labels show the model texts", labels[1].getText() != null
                && labels[1].getText().equals(HaCarUi.TEXT_MODELS[0].getText())
                && labels[13].getText().equals(HaCarUi.TEXT_MODELS[9].getText())
                && page.findViews(602920).length == 1 && page.findViews(602920)[0] == labels[1], labels[1].getText());
        for (int i = 0; i < rows.length; i++) {
            rows[i].disconnecting();
        }
        w = HaCarUi.step();
        ok("auxheat hidden: no timer", HaCarUi.subShown == 0 && w == 0L, "wait " + w);

        // host=adblue: 600140 stays stock, the entry row fires 600019 again
        HaCarUi.host = HaCarUi.HOST_ADBLUE;
        Menu pm2 = new Menu();
        Built p2 = auxHeatScreen(pm2, new LabelController(), new AbstractWidget[5]);
        CarScreenFactory.testScreens.put(new Integer(600140), p2);
        String b2 = rowsOf(pm2);
        ok("host=adblue: 600140 stock and untouched", f.createScreen(600140, 0) == p2 && b2.equals(rowsOf(pm2))
                && p2.main.kids.size() == 2 && p2.findViews(600729) != null, rowsOf(pm2));
        Menu m3c = new Menu();
        m3c.rows.addElement(new Item(4, 600918, -1, 600131, "Livello olio"));
        CarScreenFactory.testScreens.put(new Integer(600003), new TestScreen(new Main(m3c)));
        f.createScreen(600003, 0);
        ok("host=adblue: entry row event 600019", pageRows(m3c).length == 1 && pageRows(m3c)[0].getEvent() == 600019,
                rowsOf(m3c));
        HaCarUi.host = HaCarUi.HOST_AUXHEAT;
        // row_style=checkbox: 600140 and 600068 stock
        HaCarUi.submenu = false;
        Menu pm3 = new Menu();
        Built p3 = auxHeatScreen(pm3, new LabelController(), new AbstractWidget[5]);
        CarScreenFactory.testScreens.put(new Integer(600140), p3);
        String b3 = rowsOf(pm3);
        ok("checkbox style: 600140 stock", f.createScreen(600140, 0) == p3 && b3.equals(rowsOf(pm3)), rowsOf(pm3));
        ok("checkbox style: 600068 stock", f.createScreen(600068, 0) == adblue && adBefore.equals(rowsOf(adm)), rowsOf(adm));
        HaCarUi.submenu = true;
        // not buildable: stock kept; a failing change: a fresh stock screen
        Built noMenu = new Built(600140, new Box(new AbstractWidget[0]), null);
        CarScreenFactory.testScreens.put(new Integer(600140), noMenu);
        ok("auxheat no menu list: stock kept", f.createScreen(600140, 0) == noMenu, "not stock");
        Built failing = new Failing(auxHeatScreen(new Menu(), new LabelController(), new AbstractWidget[5]), 600140);
        CarScreenFactory.testScreens.put(new Integer(600140), failing);
        int calls = CarScreenFactory.testCalls;
        Screen got = f.createScreen(600140, 0);
        ok("auxheat failing change: stock factory asked again", CarScreenFactory.testCalls == calls + 2 && got == failing,
                (CarScreenFactory.testCalls - calls) + " calls");
        // cursor=off: nothing added; the stock page's own cursor stays
        HaCarUi.cursorOn = false;
        Menu pm4 = new Menu();
        AbstractWidget[] o4 = new AbstractWidget[5];
        CarScreenFactory.testScreens.put(new Integer(600140), auxHeatScreen(pm4, new LabelController(), o4));
        f.createScreen(600140, 0);
        ok("auxheat cursor=off: the stock cursor stays, none added", pm4.getChildOfRole(1) == o4[1] && pm4.testRoleAdds == 3
                && pageRows(pm4).length == 14, rowsOf(pm4));
        HaCarUi.cursorOn = true;

        HaCarUi.step();
        String log = log();
        ok("auxheat log: entry row names host, event, state, screen", log.indexOf("submenu row added to screen 600003 "
                + "at index 1 (host auxheat: event 600153 -> state 600166 -> screen 600140)") >= 0, log);
        ok("auxheat log: page built names the host", log.indexOf("submenu screen 600140 built (host auxheat, state 600166, "
                + "event 600153): 1 stock rows (HaCarUiTest$Item) and 1 stock widgets (HaCarUiTest$W) removed, 14 rows added, "
                + "title set, decorations HaCarUiTest$W FocusCursorController HaCarUiTest$W, removed none, "
                + "main area HaCarUiTest$Menu, breadcrumb 602339 -> 601836, stock conditions none, list geometry as 600068: "
                + "scrollbar 933/12/5/302, glass plate 0/0/100/100, views 15, empty message rows hidden ") >= 0
                && log.indexOf(", focus cursor stock kept (FocusCursorController), rows focusable 14/14\n") >= 0, log);
        ok("auxheat log: breadcrumb", log.indexOf("submenu breadcrumbs: 601836 (stock 602339) visible \"Standheizung\"") >= 0,
                log);
        ok("auxheat log: not built / failed", log.indexOf("submenu screen 600140 not built (host auxheat, screen id 600140, "
                + "no menu list): stock screen kept") >= 0
                && log.indexOf("submenu screen 600140 failed (host auxheat, fresh stock screen returned)") >= 0, log);
    }

    static int count(String s, String what) {
        int n = 0;
        for (int i = s.indexOf(what); i >= 0; i = s.indexOf(what, i + 1)) {
            n++;
        }
        return n;
    }

    /** A stock-built 600068 (or another host screen) whose screen refuses one of our changes. */
    static final class Failing extends Built {
        Failing(Built b) {
            super(600068, b.main, b.title);
        }

        Failing(Built b, int id) {
            super(id, b.main, b.title);
        }

        public void setConditionWidgets(int[] a, AbstractWidget[][] b) {
            throw new IllegalStateException("test");
        }
    }

    static void writeUtf8(File f, String text) throws Exception {
        java.io.FileOutputStream o = new java.io.FileOutputStream(f);
        o.write(text.getBytes("UTF-8"));
        o.close();
    }

    // ------------------------------------------------------------------ probe log format

    static final class Item extends MenuItemController {
        final int type, label, model, internal;
        final String text;

        Item(int type, int label, int model, int internal, String text) {
            this.type = type;
            this.label = label;
            this.model = model;
            this.internal = internal;
            this.text = text;
        }

        public int getType() { return type; }
        public int getLabelId() { return label; }
        public int getModelID() { return model; }
        public int getInternalID() { return internal; }
        public String getMainLabelText() { return text; }
    }

    static final class Menu extends MenuController {
        final Vector rows = new Vector();

        public List getChildren() { return rows; }
        public void addWithPosition(AbstractWidget w, int pos) { rows.insertElementAt(w, pos); }
        public void add(AbstractWidget w) { rows.addElement(w); }
        public void remove(AbstractWidget w) { rows.removeElement(w); }
    }

    /** A container with any number of children (main area, title area). */
    static final class Box extends AbstractWidgetController implements ScreenMainArea, DrawerMain {
        final Vector kids = new Vector();

        Box(AbstractWidget[] children) {
            for (int i = 0; i < children.length; i++) {
                kids.addElement(children[i]);
            }
        }

        public List getChildren() { return kids; }
        public int getChildrenSize() { return kids.size(); }
        public AbstractWidget getChild(int i) { return (AbstractWidget) kids.elementAt(i); }
        public void add(AbstractWidget w) { kids.addElement(w); }
        public void remove(AbstractWidget w) { kids.removeElement(w); }
    }

    /** A plain widget bound to a model (level bar, labels, disclaimer, virtual button...). */
    static final class W extends AbstractWidgetController {
        final String what;

        W(String what, int model) {
            this.what = what;
            setModelID(model);
        }

        public String toString() { return what; }
    }

    /** A stock-built screen: id, main area, title area (getID / getMainArea / getTitleArea). */
    static class Built extends AbstractScreenWidget {
        final Box main, title;
        LabelController[] crumbs;

        Built(int id, Box main, Box title) {
            this.testId = id;
            this.main = main;
            this.title = title;
        }

        public ScreenMainArea getMainArea() { return main; }
        public ScreenMainArea getTitleArea() { return title; }
    }

    static final class Main extends AbstractWidgetController implements ScreenMainArea, DrawerMain {
        final AbstractWidget child;

        Main(AbstractWidget child) { this.child = child; }

        public int getChildrenSize() { return 1; }
        public AbstractWidget getChild(int i) { return child; }
    }

    static final class TestScreen extends AbstractScreenWidget {
        final Main main;

        TestScreen(Main main) { this.main = main; }

        public ScreenMainArea getMainArea() { return main; }
    }

    static final class Drawer extends DrawerController {
        final int id;
        final Main main;

        Drawer(int id, Main main) {
            this.id = id;
            this.main = main;
        }

        public int getID() { return id; }
        public DrawerMain getDrawerMain() { return main; }
    }

    static void probeLog() throws Exception {
        HaCarUi.mode = HaCarUi.MODE_PROBE;
        HaCarUi.Factory f = new HaCarUi.Factory(null);
        HaCarUi.probeFactory = f;
        // probe = stock texts untouched, also for our own ids (the stub factory has no texts)
        ok("probe getText", f.getText(HaCarUi.TEXT_HA_LABEL) == null, "" + f.getText(HaCarUi.TEXT_HA_LABEL));
        ok("probe getAltText", f.getAltText(HaCarUi.TEXT_HA_STATUS) == null, "" + f.getAltText(HaCarUi.TEXT_HA_STATUS));
        ok("probe getTextStatus", f.getTextStatus(HaCarUi.TEXT_HA_LABEL) == 0, "" + f.getTextStatus(HaCarUi.TEXT_HA_LABEL));
        ok("probe getAltTextStatus", f.getAltTextStatus(HaCarUi.TEXT_HA_LABEL) == 0, "" + f.getAltTextStatus(HaCarUi.TEXT_HA_LABEL));
        ok("probe other ids", f.getAltText(600001) == null && f.getAltTextStatus(600001) == 0, "alt text changed");
        Menu menu = new Menu();
        menu.rows.addElement(new Item(8, 600501, 600601, 7, "Sport"));
        menu.rows.addElement(new Menu());                       // not a row: counted as "other"
        menu.rows.addElement(new Item(4, 600502, 0, 8, "Assistenza"));
        HaCarUi.probeScreen(f, 600123, new TestScreen(new Main(menu)));
        HaCarUi.probeScreen(f, 600123, new TestScreen(new Main(menu)));   // same rows: no new line
        HaCarUi.probeScreen(f, 600124, null);
        Menu dmenu = new Menu();
        HaCarUi.probeDrawer(f, new Drawer(2600001, new Main(dmenu)));
        // rows filled in later by the HMI: the re-read logs them once, as "(changed)"
        dmenu.rows.addElement(new Item(8, 609100, 602100, 609100, "Assistenza al parcheggio"));
        HaCarUi.probeRescan();
        HaCarUi.probeRescan();
        String log = log();
        // mode=on: our two ids get our texts when the stock has none; other ids stay stock
        HaCarUi.mode = HaCarUi.MODE_ON;
        ok("on getText", "Home Assistant".equals(f.getText(HaCarUi.TEXT_HA_LABEL)), "" + f.getText(HaCarUi.TEXT_HA_LABEL));
        ok("on getAltText", "Home Assistant".equals(f.getAltText(HaCarUi.TEXT_HA_LABEL)), "" + f.getAltText(HaCarUi.TEXT_HA_LABEL));
        ok("on status text", HaCarUi.statusLine.equals(f.getText(HaCarUi.TEXT_HA_STATUS)), "" + f.getText(HaCarUi.TEXT_HA_STATUS));
        ok("on getTextStatus", f.getTextStatus(HaCarUi.TEXT_HA_STATUS) == 8, "" + f.getTextStatus(HaCarUi.TEXT_HA_STATUS));
        ok("on other ids", f.getText(600001) == null && f.getAltTextStatus(600001) == 0, "stock text changed");
        HaCarUi.mode = HaCarUi.MODE_PROBE;
        String l1 = "probe screen 600123 rows: [8 600501/600601/7 \"Sport\"] [4 600502/0/8 \"Assistenza\"] (+1 other)";
        ok("screen rows", log.indexOf(l1 + "\n") >= 0, "want [" + l1 + "] in [" + log + "]");
        ok("logged once", log.indexOf(l1) == log.lastIndexOf(l1), "screen line repeated: [" + log + "]");
        ok("no screen", log.indexOf("probe screen 600124 (no screen)\n") >= 0, log);
        ok("empty drawer", log.indexOf("probe drawer 2600001 rows: (none)\n") >= 0, log);
        String l2 = "probe drawer 2600001 (changed) rows: [8 609100/602100/609100 \"Assistenza al parcheggio\"]\n";
        ok("drawer changed", log.indexOf(l2) >= 0 && log.indexOf(l2) == log.lastIndexOf(l2), "want [" + l2 + "] once in [" + log + "]");
    }
}
