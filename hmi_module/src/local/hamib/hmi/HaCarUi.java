/*
 * hamib HMI module: a "Home Assistant" entry at the end of the stock Car menu list
 * "Servizio e controllo" (screen 600003). Two looks, chosen by hmi.conf "row_style":
 *
 *   submenu  (default, 0.4/0.5) a submenu row that opens a "Home Assistant" page: checkbox
 *            "Attivo" (settings.conf enabled=), read-only status rows (/tmp/hamib_status), option
 *            checkboxes (send_location, show_popups, tunnel_allowed) and the newest messages
 *            from HA (messages.log). Status and messages are re-read every 2 s ONLY while the
 *            page is on screen, plus once when the entry row is shown (texts ready before the
 *            page opens).
 *   checkbox (0.3, the fallback) one checkbox row "Home Assistant" with the daemon's status as
 *            its Infoline, in 600003 (or in an options drawer, target_drawer=).
 *
 * How the submenu opens (stock K3346, javap -c of CarScreenFactory, CarScreenBag4, CarSMM*,
 * AbstractSMM, MenuItemBuilder, StateMachineKeyHandler):
 *   a TYPE_SUBMENU row has no model and an SM event (setEvent); MenuItemBuilder gives it the
 *   StateMachineKeyHandler, which on a press fires the event to the Car state machine (CarSMM,
 *   generated tables, another bundle). The machine moves to the target state and shows that
 *   state's screen id, which the HMI asks from CarScreenFactory.createScreen(id). BACK
 *   (events 1741/1742, HK_RETURN and the screen's virtual back button) goes back to the state
 *   that opened it, by the machine's history. A screen id is shown only if a state shows it,
 *   and states cannot be added without changing the generated tables of the CarSM bundle.
 *   So the page REUSES a stock event / state / screen of a function the car does not have (the
 *   "host", hmi.conf "host=", see HOST_EVENTS): our row fires the host's event, and for the
 *   host's screen the factory takes the stock-built screen (ScreenWidgetEVO, title bar, list with
 *   glass plate and scrollbar) and replaces its content with our rows. Every other screen id goes
 *   to the stock factory unchanged.
 *     auxheat (1.0, the default) the parking-heater timer 2 page: event 600153
 *             (RD_CAR_AUXHEAT_PROGRAM_TIMER2) -> state 600166 -> screen 600140 (CarScreenBag2.
 *             cAROPTAUXHEATTIMER2MAIN). The car has no parking heater: its only stock entry, a
 *             row of the Car options drawer, shows only on the parking-heater page and only with
 *             the parking-heater menu entry available.
 *     adblue  (0.4 .. 0.9) the AdBlue page: event 600019 (CAR_SERVICE_MAIN_ADBLUE) -> state
 *             600044 -> screen 600068 (CarScreenBag4.cARSERVICECLEANDIESEL), whose stock row is
 *             hidden by the coding on this car (the car has AdBlue, the coding could show it).
 *
 * The focus cursor (0.7; javap -c of CarScreenBag4 cARSERVICEMAIN / cARSERVICEINFOMAIN /
 * cARSERVICECLEANDIESEL / cARSERVICEOIL, MenuController.add(w, role) / getChildOfRole,
 * MenuLayout.isFocusCursorVisible / layoutFocusCursor, MenuRendererHigh, ComboBoxMenuBuilder;
 * stock classes read for their structure only):
 *   the red frame around the focused row is a FocusCursorController (renderer
 *   FocusCursorRendererHigh, "Prefabs/c1") that the screen builder adds to the list with
 *   MenuController.add(cursor, 1): role 1 = the list's focusCursor. MenuLayout lays out and shows
 *   it on the focused row only if getChildOfRole(1) is not null. The stock AdBlue page 600068
 *   has only read-only text rows and NO cursor in its list (like the oil page 600036), so on our
 *   page the knob moved the focus (scrollbar tab) but nothing was drawn. 0.7 adds a cursor built
 *   exactly as in 600003 and 600053 (setKzbIDs {25, 25}, setBounds 0/0/100/100, setColorIndices
 *   {1, 2, 4, 0}) with add(cursor, 1), as ComboBoxMenuBuilder.createFocusCursor does at run time.
 *   Rows stay focusable (the MenuItemController default), as the read-only info rows of the
 *   stock "Informazioni vettura" page 600053: the frame walks over every visible row and the
 *   list scrolls with it; the first row "Attivo" gets the initial focus (MenuLayoutInitialization:
 *   first active item, or the last focused one on return). hmi.conf "cursor=off" = 0.6.
 *
 * How a text row follows its LabelModel while shown (0.5; javap -c of LabelModel, AbstractModel,
 * AbstractScreenWidget, ModelEventPropagator, ModelConnectServiceImpl, MenuItemBuilder,
 * LabelController):
 *   LabelModel.setText -> AbstractModel.fireModelUpdateEvent, which posts a ModelUpdateEvent
 *   only while the model is connected (references > 0) -> the shown screen's
 *   processModelUpdateEvent -> ModelEventPropagator: findViews(modelId), i.e. ONLY the views
 *   listed for that id in the screen's view table -> LabelController.processModelUpdateEvent ->
 *   updateContent (re-reads the model) -> triggerRepaint. The row's label is created when the
 *   row is configured (MenuItemBuilder.setupLabelMenuItem); setupScreenViews then appends it to
 *   the views of its model id ONLY if the screen already lists that id, and asks the
 *   ModelConnectService to connect it (setModel + addReference). 0.4 listed only the checkbox
 *   ids: the labels read the model when they connected (LabelController.initializeWidget) and
 *   never again. 0.5 lists every text model id (with no view yet) before the rows connect, so
 *   the stock code adds the label and the updates reach it; a check job reads the label text back
 *   and, only if it still differs, updates the label directly (updateContent + triggerRepaint).
 *
 *   models  602900 enabled, 602901 send_location, 602902 show_popups, 602903 tunnel_allowed
 *           (ChoiceModel); 602920..602925 status rows, 602926 position row (0.6), 602930..602932
 *           messages (LabelModel). The stock Car models end at 602332 (CarModelBank: 2334
 *           slots); none of these ids is a constant anywhere in the K3346 lsd.jxe.
 *   texts   609500 "Home Assistant", 609501 Infoline (checkbox style), 609510..609513 option
 *           labels, 609520..609532 fallbacks of the text rows, 609540 the popup text (0.6); used
 *           only while the stock text table has no text for them (getText guard; checked again
 *           on the car in the log).
 *
 * 0.6, two features (hmi.conf "popups=off" / "gps=off" turn each one off):
 *   popups  a NEW line of messages.log (HaMsgWatch: never the lines present at start) is shown in
 *           the stock Car partial popup 600298 (UnboundPartialPopupsCar.CARPOPUPAUXAC, the
 *           auxiliary-A/C hint of hybrids, never shown on this car): a PartialPopupController
 *           with one multi-line label, built by CarScreenFactory.getPartialPopup and shown with
 *           IHMIServiceApp.showPartialPopup(terminal, id). Our factory adapts it when it is built:
 *           label text id -> 609540 (our text), auto-hide 10 s (stock 3 s), BACK and OK hide it,
 *           a knob turn hides it and passes on, no fallback screen, no SM event. Plain text, no
 *           button. At most one popup per 5 s (newest + "(+N)"), only when show_popups=1, the
 *           ignition is not off and a screen is connected.
 *   gps     DSINavigation ATTR 28 (SoPosPosition) through a ServiceTracker, setNotification from
 *           our worker thread only while ignition=1, send_location=1 and the daemon is enabled
 *           (HaGps); the listener only copies ints; the worker writes /tmp/hamib_location at
 *           most every 5 s when the position changed; released on ignition off and on any error.
 *   extra   (0.8, hmi.conf "extra=off" turns it off) HaExtra: DSICarVehicleStates
 *           ATTR 11/18/13/12, DSICarEco ATTR 1/3/12/8, DSICarAuxHeaterCooler ATTR 1, DSICarKombi
 *           ATTR 4 (AdBlue, start/stop, BCmE consumption, view options), same pattern as gps,
 *           only while the daemon is enabled and ignition=1; the listeners only copy numbers; the
 *           worker writes /tmp/hamib_extra (key=value lines) at most every 5 s when a value changed.
 *   engine  (0.9, part of extra; hmi.conf "engine=off" turns it off, "engine_period=<s>" sets the
 *           period, 2..60, default 4) HaExtra: DSICarVehicleStates ATTR 14 (engineSpeed) subscribed
 *           for one short window per period only, engine_running=0|1|-1 in /tmp/hamib_extra,
 *           written at once when it changes.
 *   The worker stats messages.log and /tmp/hamib_status every 2 s while a feature is on (10 s
 *   while the ignition is off or the daemon is not running; 4 s with the engine sampler on, so
 *   that the first engine window follows the ignition promptly); a file is read only when its
 *   size or time changed.
 *
 * Modes, from /mnt/ota/app/hamib/hmi.conf ("mode=probe|on|off", "target_screen=<id>",
 * "target_drawer=<id>", "row_style=submenu|checkbox"); no file or no mode = probe:
 *   probe  nothing is added; every Car screen and options drawer is logged (diagnostics).
 *   on     the entry is added as above. Work on the HMI thread: building rows and screens in
 *          createScreen / getOptionDrawers, and short RunnableEvent jobs (set a model value or
 *          text, refresh the Infoline) only when something changed. Files are read and written
 *          by our worker thread only, and the log is written by it too (HaLog deferred). The
 *          worker reads files every 2 s ONLY while our checkbox row (checkbox style) or our
 *          page (submenu style) is connected; otherwise it waits without a timeout.
 *   off    the stock Car factory and model bank are used; nothing of ours runs.
 * HamibFiles.decideMode decides, in this order: firmware guard (/ifs/lsd.jxe must be the K3346
 * one, 58131096 bytes), off files (HamibFiles.OFF_FILES, also on an SD card or USB stick at
 * boot), hmi.conf.
 *
 * Technique (credits): the HMI Activator / ModelBank / ScreenFactory subclassing, reusing a
 * stock screen and refilling its list, registerScreenView, the checkbox set-up and the
 * connected/disconnecting hooks on a MenuItemController subclass follow LuKa's
 * mib2q-carplay-rgi (GPL-3.0, com.luka.carplay.connectivity.CarPlaySettingsUi,
 * AppLinksSettingsMenu and tone.SoundControlUi); posting work to the HMI thread with
 * RunnableEvent follows mib-cluster-map (GPL-3.0, local.clustermap.Hmi). Compiled against a
 * jxe2jar conversion of the K3346 lsd.jxe and checked with hmi_module/tools/linkage_audit.py.
 *
 * Rules kept from those projects: every hook falls back to stock on any Throwable; nothing
 * blocks or throws on the HMI thread; model and widget changes go through the HMI's event
 * dispatcher. Java 1.4 level, no "+" on strings.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.util.Enumeration;
import java.util.Hashtable;
import java.util.List;
import java.util.Vector;

import de.audi.atip.base.IFrameworkAccess;
import de.audi.atip.hmi.HMIService;
import de.audi.atip.hmi.IRootWindow;
import de.audi.atip.hmi.event.EventDispatcher;
import de.audi.atip.hmi.event.RunnableEvent;
import de.audi.atip.hmi.model.ChoiceModel;
import de.audi.atip.hmi.model.HMIModel;
import de.audi.atip.hmi.model.LabelModel;
import de.audi.atip.hmi.model.listener.DefaultChoiceListener;
import de.audi.atip.hmi.view.HMIView;
import de.audi.atip.hmi.view.IDrawerController;
import de.audi.atip.hmi.view.IPartialPopupController;
import de.audi.atip.hmi.view.Screen;
import de.audi.atip.model.CarModelBank;
import de.audi.tghu.car.hmi.evohigh.CarScreenFactory;
import de.audi.tghu.car.hmi.evohigh.FontFactory;
import de.esolutions.hmi.widgets.audi.base.AbstractScreenWidget;
import de.esolutions.hmi.widgets.audi.base.AbstractWidget;
import de.esolutions.hmi.widgets.audi.base.eal.IWrappedFont;
import de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController;
import de.esolutions.hmi.widgets.audi.evo.InstructionTextContoller;
import de.esolutions.hmi.widgets.audi.evo.PropertyObject;
import de.esolutions.hmi.widgets.audi.evo.high.widgets.AbstractRendererHigh;
import de.esolutions.hmi.widgets.audi.evo.high.widgets.CompositeRendererHigh;
import de.esolutions.hmi.widgets.audi.evo.high.widgets.FocusCursorRendererHigh;
import de.esolutions.hmi.widgets.audi.evo.widgets.AbstractPartialPopupController;
import de.esolutions.hmi.widgets.audi.evo.widgets.DrawerController;
import de.esolutions.hmi.widgets.audi.evo.widgets.FocusCursorController;
import de.esolutions.hmi.widgets.audi.evo.widgets.IconController;
import de.esolutions.hmi.widgets.audi.evo.widgets.LabelController;
import de.esolutions.hmi.widgets.audi.evo.widgets.TitleBarWidget;
import de.esolutions.hmi.widgets.audi.evo.widgets.menu.MenuController;
import de.esolutions.hmi.widgets.audi.evo.widgets.menu.MenuItemController;
import de.esolutions.hmi.widgets.audi.evo.widgets.menu.MenuItemIndex;

public final class HaCarUi implements Runnable {
    static final String VERSION = "hmi 1.0 (K3346)";
    static final String MENU_VERSION = "1.0";
    static final int MODE_OFF = HamibFiles.MODE_OFF, MODE_PROBE = HamibFiles.MODE_PROBE, MODE_ON = HamibFiles.MODE_ON;

    /* Models (Car module 6, index = id % 100000; the stock Car models end at 602332). */
    static final int MODEL_HA_ENABLED = 602900;
    static final int INDEX_HA_ENABLED = MODEL_HA_ENABLED % 100000;
    /* HamibFiles.FLAG_KEYS[k] -> ChoiceModel MODEL_FLAG0 + k (k = 0 is "enabled"). */
    static final int MODEL_FLAG0 = 602900;
    static final int FLAGS = 4;
    static final int MODEL_STATUS0 = 602920;
    static final int STATUS_ROWS = HamibFiles.STATUS_ROWS;   // 6
    static final int MODEL_MSG0 = 602930;
    static final int MSG_ROWS = 3;
    /* 0.6: the position row, last row of the page; its text is index POS_IDX (after the messages) */
    static final int MODEL_POS = 602926;
    static final int POS_IDX = STATUS_ROWS + MSG_ROWS;        // 9
    static final int TEXTS = STATUS_ROWS + MSG_ROWS + 1;      // LabelModels: status, messages, position
    static final int PAGE_ROWS = FLAGS + TEXTS;               // rows of one page
    static final int LAST_MODEL_INDEX = (MODEL_MSG0 + MSG_ROWS - 1) % 100000;

    /* Our text ids: used only while the stock factory has no text for them (getText guard). */
    static final int TEXT_HA_LABEL = 609500;
    static final int TEXT_HA_STATUS = 609501;
    static final int TEXT_FLAG0 = 609510;
    static final int TEXT_STATUS0 = 609520;
    static final int TEXT_MSG0 = 609530;
    static final int TEXT_POS = 609526;
    static final int TEXT_POPUP = 609540;
    static final int INTERNAL_ID_HA = 609500;
    static final String LABEL = "Home Assistant";
    static final String[] FLAG_LABELS_IT = new String[] {"Attivo", "Invia posizione", "Mostra popup", "Tunnel SSH consentito"};
    static final String[] FLAG_LABELS_EN = new String[] {"Active", "Send location", "Show pop-ups", "Allow SSH tunnel"};
    /* widgetID of LuKa's checkbox rows (CarPlaySettingsUi.createCheckboxItem). */
    static final int WIDGET_ID = 1;

    /*
     * 1.0: the stock host of the page (hmi.conf "host", HamibFiles.host; CarSMM tables, javap -c
     * of CarSMMInit*, CarSMM.checkGuard*, CarSMMActions, CarScreenFactory, CarScreenBag1/2/4).
     * Our entry row in state 600004 (screen 600003) fires HOST_EVENTS[host]; the state machine
     * finds the transition in 600004 or one of its superstates (600049, 600050, 600051, 600084,
     * root 600000) and shows the screen of the target state.
     *   auxheat event 600153 RD_CAR_AUXHEAT_PROGRAM_TIMER2: root transition 600334 (no guard; its
     *           action is only addScreenAnimation(8)) -> state 600166 in the options layer
     *           600153 (enter: pushDrawerIDs(0, 0), setScreenMode(2); exit: pop, mode 1) ->
     *           screen 600140. BACK: 1741 in 600153 -> transition 600284 (no guard, animation
     *           128) -> 600084, whose init transition 600111 enters it with its DEEP history;
     *           1742 -> root 600110 -> 600084 with history. Both end in 600004 / screen 600003,
     *           as the stock options pages return to the page under them.
     *   adblue  event 600019 -> transition 600107 (no guard) -> state 600044, screen 600068; BACK
     *           (1741/1742) in 600044 -> state 600049 with history -> 600004 / screen 600003.
     */
    static final int SUBMENU_PARENT = 600003;
    static final int HOST_AUXHEAT = HamibFiles.HOST_AUXHEAT, HOST_ADBLUE = HamibFiles.HOST_ADBLUE;
    static final int[] HOST_EVENTS = new int[] {600153, 600019};
    static final int[] HOST_STATES = new int[] {600166, 600044};
    static final int[] HOST_SCREENS = new int[] {600140, 600068};
    /* the host of this run (loadConfig); the offline tests set it directly */
    static volatile int host = HOST_AUXHEAT;
    /* widgetID of the entry row: not used by any row of 600003 (18, 14, 33, 20, 11, 26, 40). */
    static final int ENTRY_WIDGET_ID = 61;
    /* setBitmaps of every stock menu row (CarScreenBag4: {39, 39, 39, 39}). */
    static final int[] ROW_BITMAPS = new int[] {39, 39, 39, 39};
    /*
     * Widgets of the host screen's main area that are not list rows, by model id; removed, and
     * the views of HOST_DROP_VIEWS dropped. The list rows (MenuItemController, also the
     * parking-heater AuxHeaterProgrammingWidgetController) and an IconController of the list go
     * as well.
     *   auxheat the disclaimer (DisclaimerController 600731); views 600729 (the timer widget
     *           AuxHeaterProgrammingWidgetController, a list row) and 600731
     *   adblue  AdBlue level bar (600684, with its stub 600685), its three labels (601222..601224),
     *           the disclaimer (601045 = AdBlue MER visibility)
     */
    static final int[][] HOST_REMOVE_MODELS = new int[][] {{600731}, {600684, 601222, 601223, 601224, 601045}};
    static final int[][] HOST_DROP_VIEWS = new int[][] {{600729, 600731}, {600684, 600685, 601222, 601223, 601224, 601045}};
    /*
     * The breadcrumbs of the host screens (TitleBarWidget.addBreadcrumb, labels found by text id):
     *   auxheat one label, text 602339 (the parking-heater menu); no condition on the screen.
     *           1.0 gives it text 601836 ("Serv. & contr.", the breadcrumb of the 600003 pages).
     *   adblue  601836 and 604318 are set visible by the stock condition 601056
     *           (CarScreenFactory.executeConditioncARSERVICECLEANDIESELScreen: slot 0 = 601836
     *           visible iff component condition 601820, slot 1 = 604318 visible iff ChoiceModel
     *           601056 == 600044, i.e. the page was reached by a search jump). 0.4 dropped every
     *           condition, so both stayed visible ("Serv. & contr.Ricerca"). 0.5 keeps condition
     *           601056 with these two labels.
     */
    static final int[][] HOST_CRUMBS = new int[][] {{602339}, {601836, 604318}};
    static final int CRUMB_CONDITION = 601056;
    static final int CRUMB_SERVICE = 601836;
    /*
     * auxheat: the list of 600140 is laid out for the timer widget (glass plate 0/0/900/100,
     * scrollbar 605/12/5/302, MenuLayout scrollbar mode 0 = the bounds are used as they are).
     * 1.0 gives them the bounds of the 600068 list (CarScreenBag4: glass plate 0/0/100/100,
     * scrollbar 933/12/5/302), so that our full-width rows look as on 0.9. MenuController roles
     * (getChildOfRole): 3 = scrollbar, 4 = background (glass plate).
     */
    static final int ROLE_SCROLLBAR = 3, ROLE_GLASS = 4;
    static final int[] LIST_SCROLLBAR_BOUNDS = new int[] {933, 12, 5, 302};
    static final int[] LIST_GLASS_BOUNDS = new int[] {0, 0, 100, 100};

    static int hostEvent() {
        return HOST_EVENTS[host];
    }

    static int hostScreen() {
        return HOST_SCREENS[host];
    }

    static String hostName() {
        return HamibFiles.HOST_NAMES[host];
    }

    /*
     * 0.7 focus cursor, as CarScreenBag4 builds it for the lists of 600003 and 600053 (javap -c):
     * new FocusCursorController(); renderer new FocusCursorRendererHigh(cursor) with
     * setKzbIDs {25, 25}; setBounds(0, 0, 100, 100); setColorIndices {1, 2, 4, 0}; then
     * MenuController.add(cursor, 1). Role 1 = MenuController.focusCursor (add / getChildOfRole).
     */
    static final int CURSOR_ROLE = 1;
    static final int[] CURSOR_KZB = new int[] {25, 25};
    static final int[] CURSOR_COLORS = new int[] {1, 2, 4, 0};
    /* lines "submenu focus moved" per page visit, at most */
    static final int FOCUS_LOG_MAX = 40;

    /*
     * 0.6 popups: the stock Car partial popup reused (CarScreenFactory.getPartialPopup /
     * getPartialPopupStubs, CarScreenBag2.cARPOPUPAUXAC, javap -c): a
     * PartialPopupController (auto-hide 3000 ms, dynamic size, grey-out background, ZPM slot 12
     * priority 1200, slot 0) with an InstructionTextContoller whose hint label shows text 605819
     * and has event 600094. Shown with IHMIServiceApp.showPartialPopup(terminal, id).
     */
    static final int POPUP_ID = 600298;
    static final int POPUP_STOCK_TEXT = 605819;
    static final int POPUP_TERMINAL = 0;                    // FwHMI.getDefaultTerminalId on the front unit
    static final int POPUP_SLOT = 0;                        // IPartialPopupManager.SLOT_DEFAULT_POPUPS
    static final int POPUP_AUTOHIDE_MS = 10000;
    /* IPartialPopupController: ON_HKRETURN_CONSUME_AND_HIDE, ON_DDSPRESS_CONSUME_AND_HIDE,
     * ON_KEYTURNED_DONT_CONSUME_BUT_HIDE (the knob turn hides the popup and still reaches the screen) */
    static final int POPUP_HKRETURN = 1, POPUP_DDSPRESS = 1, POPUP_KEYTURNED = 3;

    static final int ROLE_MAIN = 0, ROLE_ENTRY = 1, ROLE_SUB = 2;

    private static final long START_DELAY_MS = 15000L;      // probe only
    static final long POLL_MS = 2000L;                       // re-read while shown; 0.6 side work
    static final long SLOW_POLL_MS = 10000L;                 // 0.6 side work, ignition off / no daemon
    static final long ENGINE_SLOW_POLL_MS = 4000L;           // 0.9: the same with the engine sampler on
    static final long VERIFY_SHOWN_MS = 900000L;             // 15 min shown: re-check on the HMI thread
    private static final long PROBE_RESCAN_MS = 10000L;
    private static final int PROBE_RESCANS = 180;           // 30 minutes

    static volatile int mode = MODE_OFF;
    static volatile int targetScreen = -1;
    static volatile int targetDrawer = -1;
    /* row_style=submenu AND target_screen 600003 (the only screen the reused transition leaves) */
    static volatile boolean submenu;
    private static boolean configLoaded;
    /* Set once our models are in the Car bank: without them no row is added. */
    static volatile boolean bankReady;

    /* Files, as fields so the offline test can point them elsewhere. */
    static String settingsPath = HamibFiles.SETTINGS;
    static String statusPath = HamibFiles.STATUS;
    static String messagesPath = HamibFiles.MESSAGES;

    static volatile String statusLine = "...";
    /* Our models (written on the HMI thread by the bank, read by the worker). */
    static final ChoiceModel[] FLAG_MODELS = new ChoiceModel[FLAGS];
    static final LabelModel[] TEXT_MODELS = new LabelModel[TEXTS];
    static volatile ChoiceModel enabledModel;
    /* settings.conf flags as last read or written by the worker: -1 unknown, 0, 1 */
    static final int[] FLAG_CACHE = new int[] {-1, -1, -1, -1};
    static volatile int enabledCache = -1;
    /* The page's texts (status rows, then messages), made by the worker; a new array per change. */
    static volatile String[] subTexts = initialTexts();
    /* HMI language: true = English texts (HamibFiles.isEnglishLanguage of getLanguage()) */
    static volatile boolean english;
    private static int languageLogged = -9999;               // HMI thread only
    static volatile IFrameworkAccess framework;

    /* Our rows (HMI thread only): checkbox / entry rows (at most 4), page rows (two pages). */
    private static final Vector ROWS = new Vector();
    private static final Vector SUB_ROWS = new Vector();
    /* Connected rows that make the worker poll (MAIN and SUB); HMI thread writes, worker reads. */
    static volatile int shownRows;
    static volatile int subShown;                             // connected page rows
    static volatile long shownSince;
    static volatile boolean logTexts;                         // first texts of a page visit
    static volatile boolean newVisit;                         // page shown again: worker restarts its round count
    static volatile boolean prefetch;                         // entry row shown: read the page texts once
    private static int visitRounds;                           // worker only: rounds of this page visit
    private static boolean checkDue;                          // worker only: post CHECK_TEXTS next round
    /* The last page built (HMI thread only): its screen and breadcrumb labels, for the checks. */
    private static AbstractScreenWidget pageScreen;
    private static LabelController[] pageCrumbs;
    private static int[] pageCrumbIds;                        // their stock text ids (HOST_CRUMBS)
    /* 0.7: the last page's list and whether its cursor is ours (HMI thread only), for the focus log */
    private static MenuController pageMenu;
    private static String pageCursor = "none";
    private static Object focusLogged;                        // HMI thread only: last logged focused widget
    private static int focusLines;                            // HMI thread only: "focus moved" lines this visit
    static volatile boolean focusFirst;                       // page shown again: next focus job logs in full
    static int focusJobs;                                     // HMI thread only: focus jobs run (test)
    private static boolean firstSetOfVisit;                   // HMI thread only
    private static int checkState = -1;                       // HMI thread only: last logged check result
    /* Incremented on every checkbox press (HMI thread): a sync job older than a press is dropped. */
    static volatile int writeSeq;

    private static final Object WAKE = new Object();
    private static final int[] PENDING = new int[] {-1, -1, -1, -1};  // guarded by WAKE; -1 = nothing
    private static boolean kicked;                 // guarded by WAKE
    private static boolean initialRead;            // worker only
    static int fileReads;                          // worker only: status/settings read rounds (test)
    static int messageReads;                       // worker only: messages.log reads (test)
    private static long msgLen = -2, msgTime = -2; // worker only: messages.log last read
    private static String msgTail;                 // worker only
    private static boolean msgPartial;             // worker only
    private static final Object START = new Object();
    private static Thread worker;                  // guarded by START (no class literal: J9 1.4 level)
    /* probe: key (screen id, or -drawer id - 1) -> last logged row text; touched on the HMI thread only */
    private static final Hashtable PROBED = new Hashtable();
    /* probe: key -> MenuController, for the re-reads; HMI thread only */
    private static final Hashtable PROBED_MENUS = new Hashtable();
    static volatile CarScreenFactory probeFactory;

    /* 0.6 features, from hmi.conf in mode=on (false otherwise, and in the 0.5 offline tests) */
    static volatile boolean popupsOn;
    static volatile boolean gpsOn;
    /* 0.8: the extra DSI subscriptions (HaExtra), hmi.conf "extra=off" turns them off */
    static volatile boolean extraOn;
    /* 0.9: the engine sampler of HaExtra (needs extraOn), hmi.conf "engine=off" turns it off */
    static volatile boolean engineOn;
    /* 0.7: add the focus cursor to the page's list (hmi.conf "cursor=off" = 0.6); default on, also in the tests */
    static volatile boolean cursorOn = true;
    /* Test hook: >= 0 replaces the clock (IFrameworkAccess.getMonotonicTime, ms). */
    static volatile long clockOverride = -1L;
    private static long startClock = Long.MIN_VALUE;          // worker only: module "uptime" 0
    /* The popup: text for TEXT_POPUP while armed (worker writes, HMI thread reads). */
    static volatile String popupText = "";
    static volatile long popupArmedUntil = Long.MIN_VALUE;
    /* The adapted stock popup and its label (HMI thread only). */
    static AbstractPartialPopupController popupCtl;
    static LabelController popupLabel;
    private static boolean stubsLogged;                       // HMI thread only
    /* worker only: /tmp/hamib_status cache for the side work (the message watch is HaMsgWatch) */
    private static long stLen = -2L, stTime = -2L;
    static Hashtable stCache = new Hashtable();
    static boolean stFound;
    static int statusReads;                                   // worker only (test)
    static int sideRounds;                                    // worker only (test)
    private static boolean deferLogged;                       // worker only

    private HaCarUi() {
    }

    static String[] initialTexts() {
        return new String[] {"Stato: ...", "Ultimo invio: ...", "Connessione: ...", "Quadro: ...", "Tunnel SSH: ...",
            new StringBuffer(24).append("Versione: menu ").append(MENU_VERSION).toString(), "Messaggi: ...", "", "",
            "Posizione: ..."};
    }

    /** Index into TEXT_MODELS / subTexts of one of our LabelModel ids, or -1. */
    static int textIndexOfModel(int id) {
        if (id >= MODEL_STATUS0 && id < MODEL_STATUS0 + STATUS_ROWS) {
            return id - MODEL_STATUS0;
        }
        if (id >= MODEL_MSG0 && id < MODEL_MSG0 + MSG_ROWS) {
            return STATUS_ROWS + id - MODEL_MSG0;
        }
        return id == MODEL_POS ? POS_IDX : -1;
    }

    /** Monotonic milliseconds (the HMI framework's clock; wall clock only as a fallback). */
    static long clock() {
        long t = clockOverride;
        if (t >= 0L) {
            return t;
        }
        try {
            IFrameworkAccess fw = framework;
            if (fw != null) {
                return fw.getMonotonicTime();
            }
        } catch (Throwable ignored) {
            // fall back below
        }
        return System.currentTimeMillis();
    }

    /** Module "uptime" in ms (the ts= of /tmp/hamib_location). Worker thread. */
    static long uptimeMs(long now) {
        if (startClock == Long.MIN_VALUE) {
            startClock = now;
        }
        return now - startClock;
    }

    // ------------------------------------------------------------------ set-up (Activator)

    static synchronized void loadConfig() {
        if (configLoaded) {
            return;
        }
        configLoaded = true;
        mode = MODE_OFF;
        try {
            String conf = HamibFiles.readText(HamibFiles.HMI_CONF);
            StringBuffer why = new StringBuffer(96);
            int m = HamibFiles.decideMode(HamibFiles.LSD_JXE, HamibFiles.LSD_JXE_SIZE, HamibFiles.OFF_FILES,
                    conf, why);
            int[] t = HamibFiles.targets(conf);
            targetScreen = t[0];
            targetDrawer = t[1];
            boolean wantSub = HamibFiles.rowStyle(conf) == HamibFiles.ROW_SUBMENU;
            submenu = wantSub && targetScreen == SUBMENU_PARENT;
            host = HamibFiles.host(conf);
            popupsOn = m == MODE_ON && HamibFiles.featureOn(conf, "popups");
            gpsOn = m == MODE_ON && HamibFiles.featureOn(conf, "gps");
            extraOn = m == MODE_ON && HamibFiles.featureOn(conf, "extra");
            engineOn = extraOn && HamibFiles.featureOn(conf, "engine");
            int period = HamibFiles.enginePeriodS(conf);
            if (engineOn) {
                HaExtra.enginePeriodMs = period * 1000L;
            }
            cursorOn = HamibFiles.featureOn(conf, "cursor");
            mode = m;
            StringBuffer sb = new StringBuffer(160).append("start, ").append(VERSION).append(", mode ")
                    .append(why.toString());
            if (m == MODE_ON) {
                sb.append(", target_screen ").append(targetScreen).append(", target_drawer ").append(targetDrawer)
                        .append(", row_style ").append(submenu ? "submenu" : "checkbox");
                if (wantSub && !submenu) {
                    sb.append(" (submenu needs target_screen 600003)");
                }
                sb.append(", popups ").append(popupsOn ? "on" : "off (hmi.conf)").append(", gps ")
                        .append(gpsOn ? "on" : "off (hmi.conf)").append(", extra ")
                        .append(extraOn ? "on" : "off (hmi.conf)").append(", engine ")
                        .append(engineOn ? "on" : extraOn ? "off (hmi.conf)" : "off (extra off)");
                if (engineOn && period != HamibFiles.ENGINE_PERIOD_DEFAULT_S) {
                    sb.append(" (every ").append(period).append(" s)");
                }
                if (submenu) {
                    sb.append(", cursor ").append(cursorOn ? "on" : "off (hmi.conf)");
                    sb.append(", host ").append(hostName()).append(" (").append(HamibFiles.hostWhy(conf))
                            .append("): event ").append(hostEvent()).append(" -> state ").append(HOST_STATES[host])
                            .append(" -> screen ").append(hostScreen());
                }
            }
            HaLog.w(sb.toString());
        } catch (Throwable t) {
            mode = MODE_OFF;
            popupsOn = false;
            gpsOn = false;
            extraOn = false;
            engineOn = false;
            HaLog.w("start, mode off (error): ", t);
        }
    }

    /** For the Car Activator. Stock bank unless mode=on. */
    public static CarModelBank newBank() {
        loadConfig();
        if (mode != MODE_ON) {
            return new CarModelBank();
        }
        return new Bank(submenu);
    }

    /** For the Car Activator. Null = use the stock CarScreenFactory. */
    public static CarScreenFactory newFactory(IFrameworkAccess fw) {
        loadConfig();
        if (mode == MODE_OFF) {
            return null;
        }
        framework = fw;
        Factory f = new Factory(fw);
        probeFactory = f;
        if (mode == MODE_ON) {
            HaLog.deferred = true;      // from here on the log is written by the worker
        }
        startWorker();                  // on: files while shown; probe: re-reads of the logged rows
        return f;
    }

    // ------------------------------------------------------------------ model bank

    static final class Bank extends CarModelBank {
        Bank(boolean page) {
            super();
            int[] add = page ? pageModelIds() : new int[] {MODEL_HA_ENABLED};
            int need = (page ? LAST_MODEL_INDEX : INDEX_HA_ENABLED) + 1;
            if (this.models.length < need) {
                HMIModel[] grown = new HMIModel[need];
                System.arraycopy(this.models, 0, grown, 0, this.models.length);
                this.models = grown;
            }
            int n = this.modelIDs.length;
            int[] ids = new int[n + add.length];
            System.arraycopy(this.modelIDs, 0, ids, 0, n);
            System.arraycopy(add, 0, ids, n, add.length);
            this.modelIDs = ids;
            bankReady = true;
        }

        protected synchronized void createModel(int i) {
            int id = 600000 + i;
            int flag = id - MODEL_FLAG0;
            int text = textIndexOfModel(id);
            boolean isFlag = flag >= 0 && flag < FLAGS && (flag == 0 || submenu);
            boolean isText = submenu && text >= 0;
            if (!isFlag && !isText) {
                super.createModel(i);
                return;
            }
            if (this.models[i] != null) {
                return;
            }
            if (isFlag) {
                final ChoiceModel m = new ChoiceModel(id);
                final int k = flag;
                m.setChoiceListener(new DefaultChoiceListener() {
                    public void itemSelected(int mid, int value, int unused, int terminal) {
                        try {
                            int v = value != 0 ? 1 : 0;
                            m.setValue(v);
                            requestWrite(k, v);
                        } catch (Throwable t) {
                            // never into the HMI thread
                        }
                    }
                });
                // no file read here (HMI thread): the worker's last value, else the daemon's default
                m.setValue(FLAG_CACHE[k] == 0 ? 0 : 1);
                this.models[i] = m;
                FLAG_MODELS[k] = m;
                if (k == 0) {
                    enabledModel = m;
                }
            } else {
                LabelModel m = new LabelModel(id);
                m.setText(subTexts[text]);
                this.models[i] = m;
                TEXT_MODELS[text] = m;
            }
        }
    }

    static int[] pageModelIds() {
        int[] ids = new int[FLAGS + TEXTS];
        int o = 0;
        for (int k = 0; k < FLAGS; k++) {
            ids[o++] = MODEL_FLAG0 + k;
        }
        for (int k = 0; k < STATUS_ROWS; k++) {
            ids[o++] = MODEL_STATUS0 + k;
        }
        ids[o++] = MODEL_POS;
        for (int k = 0; k < MSG_ROWS; k++) {
            ids[o++] = MODEL_MSG0 + k;
        }
        return ids;
    }

    // ------------------------------------------------------------------ screen factory

    static final class Factory extends CarScreenFactory {
        Factory(IFrameworkAccess fw) {
            super(fw);
        }

        protected Screen createScreen(int id, int terminal) {
            Screen s = super.createScreen(id, terminal);
            try {
                if (mode == MODE_PROBE) {
                    probeScreen(this, id, s);
                } else if (mode == MODE_ON && bankReady) {
                    if (id == targetScreen && id >= 0) {
                        if (submenu) {
                            addEntryRow(this, s, terminal);
                        } else {
                            addRowToScreen(this, s, terminal);
                        }
                    } else if (submenu && id == hostScreen()) {
                        int built = buildPage(s, terminal);
                        if (built < 0) {
                            return super.createScreen(id, terminal);   // a change failed: fresh stock screen
                        }
                        if (built > 0) {
                            // our text ids that the stock text table already uses (then the stock text wins)
                            StringBuffer used = new StringBuffer(64);
                            int[] ids = ourTextIds();
                            for (int i = 0; i < ids.length; i++) {
                                String st = super.getText(ids[i]);
                                if (st != null && st.length() > 0) {
                                    used.append(' ').append(ids[i]);
                                }
                            }
                            HaLog.w(used.length() == 0 ? "submenu texts: stock text none for all our ids (609500..609540)"
                                    : new StringBuffer(80).append("submenu texts: stock text IN USE for")
                                            .append(used.toString()).toString());
                        }
                    }
                }
            } catch (Throwable t) {
                HaLog.w("createScreen hook failed (stock screen kept): ", t);
            }
            return s;
        }

        public IDrawerController[] getOptionDrawers(int terminal) {
            IDrawerController[] drawers = super.getOptionDrawers(terminal);
            try {
                for (int i = 0; drawers != null && i < drawers.length; i++) {
                    if (!(drawers[i] instanceof DrawerController)) {
                        continue;
                    }
                    DrawerController dc = (DrawerController) drawers[i];
                    if (mode == MODE_PROBE) {
                        probeDrawer(this, dc);
                    } else if (mode == MODE_ON && bankReady && targetDrawer >= 0 && dc.getID() == targetDrawer) {
                        addRowToDrawer(this, dc, terminal);
                    }
                }
            } catch (Throwable t) {
                HaLog.w("getOptionDrawers hook failed (stock drawer kept): ", t);
            }
            return drawers;
        }

        /*
         * 0.6: the stock Car partial popup 600298, adapted for the HA messages when popups are on
         * (adaptPopup); every other id, and 600298 with popups off, is the stock object as built.
         */
        public IPartialPopupController getPartialPopup(int id, int terminal) {
            IPartialPopupController p = super.getPartialPopup(id, terminal);
            try {
                if (id == POPUP_ID && mode == MODE_ON && popupsOn) {
                    adaptPopup(p);
                }
            } catch (Throwable t) {
                HaLog.w("popup 600298 not adapted (stock popup kept): ", t);
            }
            return p;
        }

        /* 0.6: the stub of 600298 gets no fallback screen (never shown on an empty screen). */
        public IPartialPopupController[] getPartialPopupStubs(int terminal) {
            IPartialPopupController[] s = super.getPartialPopupStubs(terminal);
            try {
                if (mode == MODE_ON && popupsOn) {
                    adaptStubs(s, terminal);
                }
            } catch (Throwable t) {
                HaLog.w("popup stubs not adapted (stock stubs kept): ", t);
            }
            return s;
        }

        /*
         * Texts: the stock answer for every id, except our ids in mode=on when the stock factory
         * has no text for them. In probe mode all four are pure pass-through.
         */
        public String getText(int id) {
            String s = super.getText(id);
            if ((s == null || s.length() == 0) && ours(id)) {
                noteLanguage(this);
                if (id == TEXT_POPUP && !popupArmed()) {
                    return super.getText(POPUP_STOCK_TEXT);      // the stock component's own text
                }
                return ourText(id);
            }
            return s;
        }

        public int getTextStatus(int id) {
            int st = super.getTextStatus(id);
            if (st == 0 && ours(id)) {
                return 8;                   // "text available", as LuKa's factories return
            }
            return st;
        }

        public String getAltText(int id) {
            String s = super.getAltText(id);
            return (s == null || s.length() == 0) && ours(id) ? getText(id) : s;
        }

        public int getAltTextStatus(int id) {
            int st = super.getAltTextStatus(id);
            return st == 0 && ours(id) ? getTextStatus(id) : st;
        }
    }

    static boolean ours(int id) {
        if (mode != MODE_ON) {
            return false;
        }
        return id == TEXT_HA_LABEL || id == TEXT_HA_STATUS || (id >= TEXT_FLAG0 && id < TEXT_FLAG0 + FLAGS)
                || (id >= TEXT_STATUS0 && id < TEXT_STATUS0 + STATUS_ROWS) || (id >= TEXT_MSG0 && id < TEXT_MSG0 + MSG_ROWS)
                || id == TEXT_POS || (id == TEXT_POPUP && popupsOn);
    }

    /** Our text for one of our ids (ours(id) true). */
    static String ourText(int id) {
        if (id == TEXT_HA_LABEL) {
            return LABEL;
        }
        if (id == TEXT_HA_STATUS) {
            return statusLine;
        }
        if (id == TEXT_POPUP) {
            return popupText;
        }
        if (id >= TEXT_FLAG0 && id < TEXT_FLAG0 + FLAGS) {
            return english ? FLAG_LABELS_EN[id - TEXT_FLAG0] : FLAG_LABELS_IT[id - TEXT_FLAG0];
        }
        String[] t = subTexts;
        if (id == TEXT_POS) {
            return t[POS_IDX];
        }
        return id >= TEXT_MSG0 ? t[STATUS_ROWS + id - TEXT_MSG0] : t[id - TEXT_STATUS0];
    }

    /** All our text ids (for the "stock text ... none / IN USE" log line). */
    static int[] ourTextIds() {
        int[] ids = new int[3 + FLAGS + TEXTS];
        int o = 0;
        ids[o++] = TEXT_HA_LABEL;
        ids[o++] = TEXT_HA_STATUS;
        for (int k = 0; k < FLAGS; k++) {
            ids[o++] = TEXT_FLAG0 + k;
        }
        for (int k = 0; k < STATUS_ROWS; k++) {
            ids[o++] = TEXT_STATUS0 + k;
        }
        ids[o++] = TEXT_POS;
        for (int k = 0; k < MSG_ROWS; k++) {
            ids[o++] = TEXT_MSG0 + k;
        }
        ids[o++] = TEXT_POPUP;
        return ids;
    }

    /** True while our popup text is meant to show (from the request until 5 s after its auto-hide). */
    static boolean popupArmed() {
        long until = popupArmedUntil;
        return until != Long.MIN_VALUE && clock() <= until;
    }

    // ------------------------------------------------------------------ the popup (0.6, HMI thread)

    /**
     * HMI thread (CarScreenFactory.getPartialPopup, when the partial popup manager first needs
     * 600298): checks the stock shape first (an AbstractPartialPopupController with an
     * InstructionTextContoller and its hint label), then adapts it: our text id, auto-hide
     * 10 s, BACK / OK / knob turn hide it, no SM event on the label, no fallback screen. A failed
     * check leaves the stock popup untouched (the popup then shows the stock text if anything
     * shows it, and the log says why).
     */
    static void adaptPopup(IPartialPopupController p) {
        if (!(p instanceof AbstractPartialPopupController)) {
            HaLog.w("popup 600298 not adapted (not a partial popup controller): stock popup kept");
            return;
        }
        AbstractPartialPopupController c = (AbstractPartialPopupController) p;
        LabelController label = null;
        for (int i = 0; i < c.getChildrenSize() && label == null; i++) {
            if (c.getChild(i) instanceof InstructionTextContoller) {
                label = ((InstructionTextContoller) c.getChild(i)).getHintText();
            }
        }
        int[] stockIds = label == null ? null : label.getTextIds();
        if (label == null || c.getID() != POPUP_ID) {
            HaLog.w(new StringBuffer(96).append("popup 600298 not adapted (id ").append(c.getID())
                    .append(label == null ? ", no hint label" : "").append("): stock popup kept").toString());
            return;
        }
        c.setAutoHideTime(POPUP_AUTOHIDE_MS);
        c.setConsumeHKReturn(POPUP_HKRETURN);
        c.setConsumeDDSPress(POPUP_DDSPRESS);
        c.setConsumeKeyTurned(POPUP_KEYTURNED);
        c.setFallbackScreenAllowed(false);
        label.setEvent(0);
        label.setTextIds(new int[] {TEXT_POPUP});
        popupCtl = c;
        popupLabel = label;
        HaLog.w(new StringBuffer(160).append("popup 600298 adapted: text id ").append(TEXT_POPUP).append(" (stock ")
                .append(stockIds != null && stockIds.length > 0 ? stockIds[0] : -1).append("), auto-hide ")
                .append(POPUP_AUTOHIDE_MS).append(" ms, BACK/OK hide, knob hides, no fallback screen, slot ")
                .append(c.getSlot()).toString());
    }

    /** HMI thread: the stub of 600298 (what the manager registers) gets no fallback screen. */
    static void adaptStubs(IPartialPopupController[] s, int terminal) {
        int found = 0;
        for (int i = 0; s != null && i < s.length; i++) {
            if (s[i] != null && s[i].getID() == POPUP_ID && s[i] instanceof AbstractPartialPopupController) {
                ((AbstractPartialPopupController) s[i]).setFallbackScreenAllowed(false);
                found++;
            }
        }
        if (!stubsLogged) {
            stubsLogged = true;
            HaLog.w(new StringBuffer(96).append("popup stubs (terminal ").append(terminal).append("): ")
                    .append(s == null ? 0 : s.length).append(", 600298 ").append(found > 0 ? "found, no fallback screen"
                            : "NOT FOUND").toString());
        }
    }

    /**
     * UiJob.SHOW_POPUP, HMI thread: shows the adapted popup with the current popupText, only on
     * a connected screen. Logs "popup shown id=..." or "popup skipped (reason) id=...".
     */
    static void showPopupNow(String id, int count) {
        String tag = new StringBuffer(48).append(" id=").append(id).append(count > 1 ? " +" : "")
                .append(count > 1 ? String.valueOf(count - 1) : "").toString();
        IFrameworkAccess fw = framework;
        HMIService s = fw == null ? null : fw.getHMIService();
        if (s == null) {
            HaLog.w("popup skipped (no HMI service)", tag);
            return;
        }
        IRootWindow rw = s.getRootWindow(POPUP_TERMINAL);
        if (rw == null || rw.getCurrentScreen() == null) {
            HaLog.w("popup skipped (no screen connected)", tag);  // never a fallback screen
            return;
        }
        LabelController l = popupLabel;
        if (l != null) {
            l.updateContent();                      // re-reads getText(609540) = popupText
        }
        s.showPartialPopup(POPUP_TERMINAL, POPUP_ID);
        l = popupLabel;
        boolean vis = s.isPartialPopupVisibleInSlot(POPUP_TERMINAL, POPUP_SLOT);
        HaLog.w(new StringBuffer(200).append("popup shown").append(tag).append(": partial popup ").append(POPUP_ID)
                .append(l == null ? " NOT adapted (getPartialPopup not called)" : "").append(", slot ").append(POPUP_SLOT)
                .append(vis ? " visible" : " NOT visible").append(", text \"")
                .append(l == null ? popupText : l.getText()).append('"').toString());
    }

    /** HMI thread: English texts when the HMI language is English, else Italian. A field read. */
    static void noteLanguage(CarScreenFactory f) {
        try {
            int l = f.getLanguage();
            english = HamibFiles.isEnglishLanguage(l);
            if (l != languageLogged) {
                languageLogged = l;
                HaLog.w(english ? "hmi language index (English texts) " : "hmi language index (Italian texts) ",
                        String.valueOf(l));
            }
        } catch (Throwable t) {
            english = false;
        }
    }

    // ------------------------------------------------------------------ our rows

    /**
     * Our rows. Their connect / disconnect (the HMI shows or leaves their screen, or scrolls them
     * in and out) is the only thing that starts and stops the re-reads.
     */
    static final class HaRow extends MenuItemController {
        final int role;
        final String name;
        int textIdx = -1;               // text rows: index into TEXT_MODELS / subTexts
        boolean shown;                  // HMI thread only
        boolean everShown;              // HMI thread only

        HaRow(int role, String name) {
            super();
            this.role = role;
            this.name = name;
        }

        protected void afterConnected() {
            super.afterConnected();
            try {
                if (!shown) {
                    shown = true;
                    rowShown(this);
                }
            } catch (Throwable t) {
                // never into the HMI thread
            }
        }

        public void disconnecting() {
            try {
                if (shown) {
                    shown = false;
                    rowHidden(this);
                }
            } catch (Throwable t) {
                // never into the HMI thread
            }
            super.disconnecting();
        }
    }

    static void rowShown(HaRow r) {
        if (r.role == ROLE_ENTRY) {
            HaLog.w("submenu row shown, type ", String.valueOf(r.getType()));
            // the entry row does not count for polling (its "hidden" when the page replaces
            // 600003 changes nothing); it only asks for ONE read, so the page opens with
            // current texts instead of those of the last visit
            prefetch = true;
            kick();
            return;
        }
        shownRows = shownRows + 1;
        shownSince = System.currentTimeMillis();
        if (r.role == ROLE_MAIN) {
            HaLog.w("row shown, type ", String.valueOf(r.getType()));
        } else {
            if (subShown == 0) {
                logTexts = true;
                newVisit = true;
                firstSetOfVisit = true;
                focusFirst = true;
                HaLog.w("submenu shown");
            }
            subShown = subShown + 1;
            if (!r.everShown) {
                r.everShown = true;
                HaLog.w(new StringBuffer(64).append("submenu row ").append(r.name).append(" shown, type ")
                        .append(r.getType()).toString());
            }
        }
        kick();
    }

    static void rowHidden(HaRow r) {
        if (r.role == ROLE_ENTRY) {
            HaLog.w("submenu row hidden");
            return;
        }
        int n = shownRows - 1;
        shownRows = n < 0 ? 0 : n;
        if (r.role == ROLE_MAIN) {
            HaLog.w("row hidden");
        } else {
            int k = subShown - 1;
            subShown = k < 0 ? 0 : k;
            if (subShown == 0) {
                HaLog.w("submenu hidden");
            }
        }
        kick();
    }

    // ------------------------------------------------------------------ rows

    private static MenuController findMenu(AbstractScreenWidget screen) {
        Object main = screen.getMainArea();
        if (!(main instanceof AbstractWidgetController)) {
            return null;
        }
        AbstractWidgetController c = (AbstractWidgetController) main;
        for (int i = 0; i < c.getChildrenSize(); i++) {
            if (c.getChild(i) instanceof MenuController) {
                return (MenuController) c.getChild(i);
            }
        }
        return null;
    }

    /** Index of the last row (decorations such as cursor or scrollbar are not rows), or -1. */
    private static int lastRow(MenuController menu) {
        List children = menu.getChildren();
        int last = -1;
        for (int i = 0; i < children.size(); i++) {
            if (children.get(i) instanceof MenuItemController) {
                last = i;
            }
        }
        return last;
    }

    /** The reference row for fonts: the last row of type want, else the last row, or null. */
    private static MenuItemController refRow(MenuController menu, int want) {
        List children = menu.getChildren();
        MenuItemController last = null;
        MenuItemController lastOfType = null;
        for (int i = 0; i < children.size(); i++) {
            Object c = children.get(i);
            if (c instanceof MenuItemController) {
                last = (MenuItemController) c;
                if (last.getType() == want) {
                    lastOfType = last;
                }
            }
        }
        return lastOfType != null ? lastOfType : last;
    }

    static boolean hasOurRow(MenuController menu) {
        List children = menu.getChildren();
        for (int i = 0; children != null && i < children.size(); i++) {
            if (children.get(i) instanceof HaRow) {
                return true;
            }
        }
        return false;
    }

    /** Renderer and fonts of a new row: the fonts of ref, else the Car factory's set 0. */
    private static void setRenderer(HaRow item, MenuItemController ref, int terminal) {
        CompositeRendererHigh r = new CompositeRendererHigh(item);
        item.setRenderer(r);
        IWrappedFont[] fonts = null;
        if (ref != null && ref.getRenderer() instanceof AbstractRendererHigh) {
            fonts = ((AbstractRendererHigh) ref.getRenderer()).getFonts();
        }
        // AbstractScreenFactory.getFramework() is protected (K3346): use the framework the
        // Activator gave newFactory.
        r.setFonts(fonts != null ? fonts : FontFactory.getFonts(0, terminal, framework));
    }

    /** The 0.3 checkbox row (row_style=checkbox): unchanged. */
    static HaRow newCheckboxRow(MenuItemController ref, int terminal) {
        HaRow item = new HaRow(ROLE_MAIN, "checkbox");
        setRenderer(item, ref, terminal);
        item.setModelID(MODEL_HA_ENABLED);
        item.setMapping(new int[][] {{0}, {1}});
        item.setLabelId(TEXT_HA_LABEL);
        item.setInfolineTextIdEnabled(TEXT_HA_STATUS);
        item.setHasInfolineDisclaimer(false);
        item.setGlassplateInsetsBottom(6);
        item.setGlassplateInsetsTop(7);
        item.setInternalID(INTERNAL_ID_HA);
        item.setType(MenuItemController.TYPE_CHECKBOX);
        item.setWidgetID(WIDGET_ID);
        return item;
    }

    /**
     * The entry row of the submenu in 600003: like the stock submenu rows of that list
     * (CarScreenBag4.cARSERVICEMAIN), without a model (so MenuItemBuilder gives it the
     * StateMachineKeyHandler) and with the event of the host (1.0: hmi.conf host=).
     */
    static HaRow newEntryRow(MenuItemController ref, int terminal) {
        HaRow item = new HaRow(ROLE_ENTRY, "entry");
        setRenderer(item, ref, terminal);
        item.setBitmaps(ROW_BITMAPS);
        item.setEvent(hostEvent());
        item.setLabelId(TEXT_HA_LABEL);
        item.setGlassplateInsetsBottom(6);
        item.setGlassplateInsetsTop(7);
        item.setHasInfolineDisclaimer(false);
        item.setInternalID(INTERNAL_ID_HA);
        item.setType(4);                            // TYPE_SUBMENU
        item.setWidgetID(ENTRY_WIDGET_ID);
        return item;
    }

    /** A checkbox row of the page, bound to ChoiceModel MODEL_FLAG0 + k. */
    static HaRow newPageCheckbox(MenuItemController ref, int terminal, int k) {
        HaRow item = new HaRow(ROLE_SUB, HamibFiles.FLAG_KEYS[k]);
        setRenderer(item, ref, terminal);
        item.setBitmaps(ROW_BITMAPS);
        item.setModelID(MODEL_FLAG0 + k);
        item.setMapping(new int[][] {{0}, {1}});
        item.setLabelId(TEXT_FLAG0 + k);
        item.setHasInfolineDisclaimer(false);
        item.setGlassplateInsetsBottom(6);
        item.setGlassplateInsetsTop(7);
        item.setInternalID(TEXT_FLAG0 + k);
        item.setType(MenuItemController.TYPE_CHECKBOX);
        // != -1 gives the ChoiceModelKeyHandler (MenuItemBuilder.configureKeyHandler), which passes
        // the widget id to the model on a press: 1, exactly as the 0.3 row that toggled on the car
        item.setWidgetID(WIDGET_ID);
        return item;
    }

    /**
     * A read-only text row of the page (TYPE_LABEL_MULTILINE, like the stock text rows of
     * 600068 and 600036), bound to LabelModel model (TEXT_MODELS[index]). When the row is
     * configured, MenuItemBuilder.setupLabelMenuItem gives its label the model and appends the
     * label to the screen's views of that model id, which buildPage lists beforehand (see the
     * class comment); then LabelModel.setText reaches the label.
     */
    static HaRow newPageText(MenuItemController ref, int terminal, int model, int textId, String name, int index) {
        HaRow item = new HaRow(ROLE_SUB, name);
        item.textIdx = index;
        setRenderer(item, ref, terminal);
        item.setBitmaps(ROW_BITMAPS);
        item.setModelID(model);
        item.setLabelId(textId);
        item.setInfoLineEnabled(false);
        item.setGlassplateInsetsBottom(ref != null && ref.getType() == 32 ? ref.getGlassplateInsetsBottom() : 6);
        item.setGlassplateInsetsTop(ref != null && ref.getType() == 32 ? ref.getGlassplateInsetsTop() : 7);
        item.setInternalID(textId);
        item.setType(32);                           // TYPE_LABEL_MULTILINE
        return item;
    }

    private static void remember(HaRow item) {
        ROWS.addElement(item);
        while (ROWS.size() > 4) {
            ROWS.removeElementAt(0);
        }
    }

    static void addRowToScreen(Factory f, Screen s, int terminal) {
        if (!(s instanceof AbstractScreenWidget)) {
            HaLog.w("target screen not built: ", String.valueOf(targetScreen));
            return;
        }
        AbstractScreenWidget screen = (AbstractScreenWidget) s;
        MenuController menu = findMenu(screen);
        if (menu == null) {
            HaLog.w("target screen has no menu list: ", String.valueOf(targetScreen));
            return;
        }
        if (hasOurRow(menu)) {
            return;
        }
        int last = lastRow(menu);
        MenuItemController ref = refRow(menu, MenuItemController.TYPE_CHECKBOX);
        HaRow item = newCheckboxRow(ref, terminal);
        registerScreenView(screen, MODEL_HA_ENABLED, item);
        menu.addWithPosition(item, last + 1);
        remember(item);
        logAdded(f, "row added to screen ", targetScreen, last + 1, ref, menu);
    }

    /** row_style=submenu: the entry row at the end of 600003. */
    static void addEntryRow(Factory f, Screen s, int terminal) {
        if (!(s instanceof AbstractScreenWidget)) {
            HaLog.w("target screen not built: ", String.valueOf(targetScreen));
            return;
        }
        AbstractScreenWidget screen = (AbstractScreenWidget) s;
        MenuController menu = findMenu(screen);
        if (menu == null) {
            HaLog.w("target screen has no menu list: ", String.valueOf(targetScreen));
            return;
        }
        if (hasOurRow(menu)) {
            return;
        }
        int last = lastRow(menu);
        MenuItemController ref = refRow(menu, 4);
        HaRow item = newEntryRow(ref, terminal);
        menu.addWithPosition(item, last + 1);
        remember(item);
        logAdded(f, "submenu row added to screen ", targetScreen, last + 1, ref, menu);
    }

    private static void logAdded(Factory f, String what, int id, int pos, MenuItemController ref, MenuController menu) {
        StringBuffer sb = new StringBuffer(256).append(what).append(id).append(" at index ").append(pos);
        if (submenu) {
            sb.append(" (host ").append(hostName()).append(": event ").append(hostEvent()).append(" -> state ")
                    .append(HOST_STATES[host]).append(" -> screen ").append(hostScreen()).append(')');
        }
        if (ref != null) {
            sb.append(", fonts of [").append(ref.getType()).append(' ').append(ref.getLabelId()).append('/')
                    .append(ref.getInternalID()).append(" widget ").append(ref.getWidgetID()).append(']');
        }
        // getText gives our label only when the stock table has no text for the id
        String label = f.getText(TEXT_HA_LABEL);
        sb.append(", stock text ").append(TEXT_HA_LABEL).append(LABEL.equals(label) ? " none" : " IN USE");
        sb.append(";");
        appendRows(f, menu, sb);
        HaLog.w(sb.length() > 1500 ? sb.toString().substring(0, 1500) : sb.toString());
    }

    // ------------------------------------------------------------------ the page (submenu)

    /**
     * The host screen for row_style=submenu (HMI thread, from createScreen; 600140 for host
     * auxheat, 600068 for adblue): the stock-built screen s with its content replaced by our
     * rows. Checks first, changes after. Returns 1 = built; 0 = a check failed and s is untouched
     * (the stock page is shown); -1 = a change threw (the caller returns a fresh stock screen).
     * Our rows, in this order: Attivo, 6 status rows, 3 option checkboxes, 3 message rows, the
     * position row (0.6).
     */
    static int buildPage(Screen s, int terminal) {
        final int h = host;
        final int hostId = HOST_SCREENS[h];
        final String hostLabel = HamibFiles.HOST_NAMES[h];
        if (!(s instanceof AbstractScreenWidget)) {
            HaLog.w(new StringBuffer(96).append("submenu screen ").append(hostId).append(" not built (host ")
                    .append(hostLabel).append(", no screen widget): stock screen kept").toString());
            return 0;
        }
        AbstractScreenWidget screen = (AbstractScreenWidget) s;
        MenuController menu = findMenu(screen);
        Object mainArea = screen.getMainArea();
        if (screen.getID() != hostId || menu == null || !(mainArea instanceof AbstractWidgetController)) {
            HaLog.w(new StringBuffer(112).append("submenu screen ").append(hostId).append(" not built (host ")
                    .append(hostLabel).append(", screen id ").append(screen.getID())
                    .append(menu == null ? ", no menu list" : "").append("): stock screen kept").toString());
            return 0;
        }
        AbstractWidgetController main = (AbstractWidgetController) mainArea;
        // --- checks and new objects only
        Vector stockRows = new Vector();
        Vector removeDeco = new Vector();
        StringBuffer deco = new StringBuffer(64);
        StringBuffer gone = new StringBuffer(32);
        List mc = menu.getChildren();
        for (int i = 0; mc != null && i < mc.size(); i++) {
            Object c = mc.get(i);
            if (c instanceof MenuItemController) {
                stockRows.addElement(c);
            } else if (c instanceof IconController) {
                // the AdBlue picture (word + tank icon, bitmap 600102) at the top left of the
                // list: CarScreenBag4 adds it with MenuController.add(icon, 7), a list
                // decoration that does not scroll; MenuController.remove takes it out of its
                // role-7 list (otherNonMenuItems) too
                removeDeco.addElement(c);
                gone.append(' ').append(shortName(c));
            } else if (c != null) {
                deco.append(' ').append(shortName(c));
            }
        }
        Vector removeWidgets = new Vector();
        StringBuffer kept = new StringBuffer(64);
        List kids = main.getChildren();
        for (int i = 0; kids != null && i < kids.size(); i++) {
            Object c = kids.get(i);
            if (c instanceof AbstractWidget && contains(HOST_REMOVE_MODELS[h], ((AbstractWidget) c).getModelID())) {
                removeWidgets.addElement(c);
            } else if (c != null) {
                kept.append(' ').append(shortName(c));
            }
        }
        TitleBarWidget bar = findTitleBar(screen);
        LabelController title = titleLabel(bar);
        int[] crumbTexts = HOST_CRUMBS[h];
        LabelController[] crumbs = crumbLabels(bar, crumbTexts);
        // adblue: condition 601056 decides which breadcrumb shows; auxheat: no condition, its
        // one breadcrumb gets the text of the 600003 pages
        boolean keepCrumbs = h == HOST_ADBLUE && (crumbs[0] != null || crumbs[1] != null);
        int[] stockConds = screen.getConditionIDs();
        // auxheat: the list's scrollbar and glass plate get the geometry of the 600068 list
        AbstractWidget scrollbar = h == HOST_AUXHEAT ? menu.getChildOfRole(ROLE_SCROLLBAR) : null;
        AbstractWidget glass = h == HOST_AUXHEAT ? menu.getChildOfRole(ROLE_GLASS) : null;
        MenuItemController ref = refRow(menu, 32);
        HaRow[] rows = new HaRow[PAGE_ROWS];
        int o = 0;
        rows[o++] = newPageCheckbox(ref, terminal, 0);
        for (int k = 0; k < STATUS_ROWS; k++) {
            rows[o++] = newPageText(ref, terminal, MODEL_STATUS0 + k, TEXT_STATUS0 + k,
                    new StringBuffer(8).append("status").append(k + 1).toString(), k);
        }
        for (int k = 1; k < FLAGS; k++) {
            rows[o++] = newPageCheckbox(ref, terminal, k);
        }
        for (int k = 0; k < MSG_ROWS; k++) {
            rows[o++] = newPageText(ref, terminal, MODEL_MSG0 + k, TEXT_MSG0 + k,
                    new StringBuffer(8).append("message").append(k + 1).toString(), STATUS_ROWS + k);
        }
        rows[o++] = newPageText(ref, terminal, MODEL_POS, TEXT_POS, "location", POS_IDX);    // 0.6, last row
        // 0.7: the stock 600068 list has no focus cursor (role 1): without it MenuLayout draws no
        // frame on the focused row. A new one as in 600003 / 600053, unless the list has one
        // (1.0: the 600140 list has its own, built as ours: it stays).
        AbstractWidget stockCursor = menu.getChildOfRole(CURSOR_ROLE);
        FocusCursorController cursor = cursorOn && stockCursor == null ? newFocusCursor() : null;
        // --- changes
        try {
            for (int i = 0; i < stockRows.size(); i++) {
                menu.remove((AbstractWidget) stockRows.elementAt(i));
            }
            for (int i = 0; i < removeDeco.size(); i++) {
                menu.remove((AbstractWidget) removeDeco.elementAt(i));
            }
            for (int i = 0; i < removeWidgets.size(); i++) {
                main.remove((AbstractWidget) removeWidgets.elementAt(i));
            }
            if (cursor != null) {
                // after glass plate and scrollbar, before the rows (the order of 600053); the
                // renderer puts the role-1 child in its own node, so the order does not decide
                // what is drawn on top (MenuRendererHigh.prepareRedrawContextForChildren)
                menu.add(cursor, CURSOR_ROLE);
            }
            for (int i = 0; i < rows.length; i++) {
                menu.add(rows[i]);
            }
            // adblue: condition 600686 (AdBlue rows / bar / labels, by index and cast) and the
            // text replacements index the removed widgets: dropped. Condition 601056 touches only
            // the two breadcrumb labels (null-checked slots): kept, so the stock decides which one
            // shows. auxheat: the stock screen has no condition and no replacement.
            if (keepCrumbs) {
                screen.setConditionWidgets(new int[] {CRUMB_CONDITION}, new AbstractWidget[][] {{crumbs[0], crumbs[1]}});
            } else {
                screen.setConditionWidgets(new int[0], new AbstractWidget[0][]);
            }
            screen.setReplacementWidgets(new int[0], new HMIView[0][]);
            dropViews(screen, HOST_DROP_VIEWS[h]);
            // the checkbox rows are the views of their ChoiceModels (LuKa, as in 0.3/0.4); every
            // text model id gets an EMPTY view list BEFORE the rows are configured, so that
            // setupScreenViews appends the row's label to it (the label, not the row: a
            // MenuItemController is not meant to take LabelModel events, and an exception in a
            // view would stop the screen's model updates, AbstractScreenWidget.errorOccured)
            for (int k = 0; k < FLAGS; k++) {
                registerScreenView(screen, MODEL_FLAG0 + k, k == 0 ? rows[0] : rows[STATUS_ROWS + k]);
            }
            for (int i = 0; i < rows.length; i++) {
                if (rows[i].textIdx >= 0) {
                    registerScreenView(screen, rows[i].getModelID(), null);
                }
            }
            if (title != null) {
                title.setTextIds(new int[] {TEXT_HA_LABEL});
            }
            if (h == HOST_AUXHEAT) {
                if (crumbs[0] != null) {
                    crumbs[0].setTextIds(new int[] {CRUMB_SERVICE});
                }
                if (scrollbar != null) {
                    scrollbar.setBounds(LIST_SCROLLBAR_BOUNDS[0], LIST_SCROLLBAR_BOUNDS[1], LIST_SCROLLBAR_BOUNDS[2],
                            LIST_SCROLLBAR_BOUNDS[3]);
                }
                if (glass != null) {
                    glass.setBounds(LIST_GLASS_BOUNDS[0], LIST_GLASS_BOUNDS[1], LIST_GLASS_BOUNDS[2], LIST_GLASS_BOUNDS[3]);
                }
            }
        } catch (Throwable t) {
            HaLog.w(new StringBuffer(96).append("submenu screen ").append(hostId).append(" failed (host ").append(hostLabel)
                    .append(", fresh stock screen returned): ").toString(), t);
            return -1;
        }
        for (int i = 0; i < rows.length; i++) {
            SUB_ROWS.addElement(rows[i]);
        }
        while (SUB_ROWS.size() > 2 * rows.length) {
            SUB_ROWS.removeElementAt(0);
        }
        pageScreen = screen;
        pageCrumbs = crumbs;
        pageCrumbIds = crumbTexts;
        pageMenu = menu;
        pageCursor = cursor != null ? "ours" : stockCursor != null ? "stock" : "none";
        int hidden = applyRowVisibility(subTexts, false);
        StringBuffer sb = new StringBuffer(400).append("submenu screen ").append(hostId).append(" built (host ")
                .append(hostLabel).append(", state ").append(HOST_STATES[h]).append(", event ").append(HOST_EVENTS[h])
                .append("): ").append(stockRows.size()).append(" stock rows (").append(kinds(stockRows)).append(") and ")
                .append(removeWidgets.size()).append(" stock widgets (").append(kinds(removeWidgets)).append(") removed, ")
                .append(rows.length).append(" rows added, title ").append(title != null ? "set" : "NOT FOUND")
                .append(", decorations").append(deco.length() == 0 ? " none" : deco.toString())
                .append(", removed").append(gone.length() == 0 ? " none" : gone.toString())
                .append(", main area").append(kept.length() == 0 ? " none" : kept.toString());
        if (h == HOST_ADBLUE) {
            sb.append(", breadcrumb condition ").append(CRUMB_CONDITION)
                    .append(keepCrumbs ? " kept (" : " NOT kept (").append(crumbs[0] != null ? "601836" : "601836 missing")
                    .append(", ").append(crumbs[1] != null ? "604318" : "604318 missing").append(')');
        } else {
            sb.append(", breadcrumb ").append(crumbTexts[0]).append(crumbs[0] != null ? " -> " : " missing, not ")
                    .append(CRUMB_SERVICE).append(", stock conditions ");
            if (stockConds == null || stockConds.length == 0) {
                sb.append("none");
            } else {
                sb.append(stockConds.length).append(" dropped");
            }
            sb.append(", list geometry as 600068: scrollbar ")
                    .append(scrollbar != null ? boundsText(LIST_SCROLLBAR_BOUNDS) : "missing").append(", glass plate ")
                    .append(glass != null ? boundsText(LIST_GLASS_BOUNDS) : "missing");
        }
        sb.append(", views ").append(screen.getViewIDs() == null ? 0 : screen.getViewIDs().length)
                .append(", empty message rows hidden ").append(hidden).append(", focus cursor ");
        if (cursor != null) {
            sb.append("added (FocusCursorController, role ").append(CURSOR_ROLE).append(')');
        } else if (stockCursor != null) {
            sb.append("stock kept (").append(shortName(stockCursor)).append(')');
        } else {
            sb.append("none (hmi.conf cursor=off)");
        }
        sb.append(", rows focusable ").append(countFocusable(rows)).append('/').append(rows.length);
        HaLog.w(sb.toString());
        for (int i = 0; i < rows.length; i++) {
            HaRow r = rows[i];
            HaLog.w(new StringBuffer(112).append("submenu row ").append(i).append(' ').append(r.name).append(": type ")
                    .append(r.getType()).append(", model ").append(r.getModelID()).append(", text ")
                    .append(r.getLabelId()).append(", focusable ").append(r.isFocusable() ? "yes" : "no").toString());
        }
        return 1;
    }

    /**
     * 0.7: a focus cursor as the stock screen builders make it for a menu list (CarScreenBag4
     * cARSERVICEMAIN / cARSERVICEINFOMAIN, javap -c). New objects only; MenuController.add(c, 1)
     * puts it in the list.
     */
    static FocusCursorController newFocusCursor() {
        FocusCursorController c = new FocusCursorController();
        FocusCursorRendererHigh r = new FocusCursorRendererHigh(c);
        c.setRenderer(r);
        r.setKzbIDs(new int[] {CURSOR_KZB[0], CURSOR_KZB[1]});
        c.setBounds(0, 0, 100, 100);
        c.setColorIndices(new int[] {CURSOR_COLORS[0], CURSOR_COLORS[1], CURSOR_COLORS[2], CURSOR_COLORS[3]});
        return c;
    }

    static int countFocusable(HaRow[] rows) {
        int n = 0;
        for (int i = 0; i < rows.length; i++) {
            if (rows[i].isFocusable()) {
                n++;
            }
        }
        return n;
    }

    static String shortName(Object o) {
        String n = o.getClass().getName();
        return n.substring(n.lastIndexOf('.') + 1);
    }

    /** The distinct short class names of the widgets in v, "/"-separated, in order; "-" if none. */
    static String kinds(Vector v) {
        StringBuffer sb = new StringBuffer(64);
        Vector seen = new Vector();
        for (int i = 0; i < v.size(); i++) {
            String n = shortName(v.elementAt(i));
            if (!seen.contains(n)) {
                seen.addElement(n);
                sb.append(sb.length() == 0 ? "" : "/").append(n);
            }
        }
        return sb.length() == 0 ? "-" : sb.toString();
    }

    static String boundsText(int[] b) {
        return new StringBuffer(24).append(b[0]).append('/').append(b[1]).append('/').append(b[2]).append('/')
                .append(b[3]).toString();
    }

    /** The TitleBarWidget in a screen's title area, or null. */
    static TitleBarWidget findTitleBar(AbstractScreenWidget screen) {
        Object area = screen.getTitleArea();
        if (!(area instanceof AbstractWidgetController)) {
            return null;
        }
        AbstractWidgetController c = (AbstractWidgetController) area;
        for (int i = 0; i < c.getChildrenSize(); i++) {
            if (c.getChild(i) instanceof TitleBarWidget) {
                return (TitleBarWidget) c.getChild(i);
            }
        }
        return null;
    }

    /** The first title widget of a title bar if it is a label, or null. */
    static LabelController titleLabel(TitleBarWidget bar) {
        List t = bar == null ? null : bar.getTitleWidgets();
        return t != null && t.size() > 0 && t.get(0) instanceof LabelController ? (LabelController) t.get(0) : null;
    }

    /** The title label of a screen: title area -> TitleBarWidget -> first title widget. */
    static LabelController findTitleLabel(AbstractScreenWidget screen) {
        return titleLabel(findTitleBar(screen));
    }

    /**
     * The breadcrumb labels with the text ids texts[0], [1], ... (HOST_CRUMBS of the host; for
     * adblue the slots of condition 601056); null where absent.
     */
    static LabelController[] crumbLabels(TitleBarWidget bar, int[] texts) {
        LabelController[] out = new LabelController[texts.length];
        List b = bar == null ? null : bar.getBreadcrumbWidgets();
        for (int i = 0; b != null && i < b.size(); i++) {
            if (!(b.get(i) instanceof LabelController)) {
                continue;
            }
            LabelController l = (LabelController) b.get(i);
            int[] ids = l.getTextIds();
            for (int k = 0; ids != null && ids.length > 0 && k < texts.length; k++) {
                if (ids[0] == texts[k] && out[k] == null) {
                    out[k] = l;
                }
            }
        }
        return out;
    }

    /**
     * HMI thread: the message rows of the newest page are visible only with a text (an empty
     * text = no message for that row). Returns how many are hidden.
     */
    static int applyRowVisibility(String[] t, boolean repaint) {
        int hidden = 0;
        boolean changed = false;
        HaRow anyShown = null;
        int newest = SUB_ROWS.size() - PAGE_ROWS;
        for (int i = 0; i < SUB_ROWS.size(); i++) {
            HaRow r = (HaRow) SUB_ROWS.elementAt(i);
            if (r.shown) {
                anyShown = r;
            }
            if (r.textIdx < STATUS_ROWS || r.textIdx >= STATUS_ROWS + MSG_ROWS) {
                continue;                   // status and position rows are always visible
            }
            boolean vis = t[r.textIdx] != null && t[r.textIdx].length() > 0;
            if (!vis && i >= newest) {
                hidden++;
            }
            if (r.isVisible() != vis) {
                r.setVisible(vis);          // stock way to hide a row (condition 600686 does the same)
                changed = true;
            }
        }
        if (repaint && changed && anyShown != null) {
            anyShown.triggerRepaint();
        }
        return hidden;
    }

    static boolean contains(int[] a, int v) {
        for (int i = 0; i < a.length; i++) {
            if (a[i] == v) {
                return true;
            }
        }
        return false;
    }

    /** Removes the screen's views of the given model ids (their widgets are gone). */
    static void dropViews(AbstractScreenWidget screen, int[] drop) {
        int[] ids = screen.getViewIDs();
        if (ids == null) {
            return;
        }
        int keep = 0;
        for (int i = 0; i < ids.length; i++) {
            if (!contains(drop, ids[i])) {
                keep++;
            }
        }
        int[] nids = new int[keep];
        HMIView[][] views = new HMIView[keep][];
        int o = 0;
        for (int i = 0; i < ids.length; i++) {
            if (!contains(drop, ids[i])) {
                nids[o] = ids[i];
                views[o++] = screen.findViews(ids[i]);
            }
        }
        screen.setViews(nids, views);
    }

    /** The menu list of an options drawer (first child of its main area), or null. */
    private static MenuController drawerMenu(DrawerController drawer) {
        Object main = drawer.getDrawerMain();
        if (!(main instanceof AbstractWidgetController)) {
            return null;
        }
        AbstractWidgetController mainCtrl = (AbstractWidgetController) main;
        if (mainCtrl.getChildrenSize() == 0 || !(mainCtrl.getChild(0) instanceof MenuController)) {
            return null;
        }
        return (MenuController) mainCtrl.getChild(0);
    }

    /** Every context id of the drawer's rows, once each (the row then shows in every context). */
    static int[] allContextIds(PropertyObject[] props) {
        int[] acc = new int[16];
        int n = 0;
        for (int i = 0; props != null && i < props.length; i++) {
            int[] ctx = props[i] == null ? null : props[i].getContextIDs();
            for (int k = 0; ctx != null && k < ctx.length; k++) {
                boolean seen = false;
                for (int j = 0; j < n && !seen; j++) {
                    seen = acc[j] == ctx[k];
                }
                if (seen) {
                    continue;
                }
                if (n == acc.length) {
                    int[] g = new int[n * 2];
                    System.arraycopy(acc, 0, g, 0, n);
                    acc = g;
                }
                acc[n++] = ctx[k];
            }
        }
        int[] out = new int[n];
        System.arraycopy(acc, 0, out, 0, n);
        return out;
    }

    static void addRowToDrawer(Factory f, DrawerController drawer, int terminal) {
        MenuController menu = drawerMenu(drawer);
        if (menu == null) {
            HaLog.w("target drawer has no menu list: ", String.valueOf(targetDrawer));
            return;
        }
        if (hasOurRow(menu)) {
            return;                     // getOptionDrawers is called again for the same drawer
        }
        int last = lastRow(menu);
        MenuItemController ref = refRow(menu, MenuItemController.TYPE_CHECKBOX);
        HaRow item = newCheckboxRow(ref, terminal);
        menu.addWithPosition(item, last + 1);
        // The drawer shows a row only with a property object: menu specific (1), visible and
        // enabled always (-2 = CONDITION_TRUE), in every context its stock rows use.
        PropertyObject[] props = drawer.getPropertyObjects();
        if (props != null) {
            PropertyObject[] grown = new PropertyObject[props.length + 1];
            System.arraycopy(props, 0, grown, 0, props.length);
            grown[props.length] = new PropertyObject(item, 1, -2, -2, allContextIds(props), null, null, null, null);
            drawer.setPropertyObjects(grown);
        }
        remember(item);
        logAdded(f, "row added to drawer ", targetDrawer, last + 1, ref, menu);
    }

    /**
     * LuKa's registerScreenView: the screen forwards model updates only to views it lists.
     * view null = list the id with no view yet (the stock builder adds the row's label later).
     */
    private static void registerScreenView(AbstractScreenWidget screen, int modelId, HMIView view) {
        int[] ids = screen.getViewIDs();
        if (ids == null) {
            ids = new int[0];
        }
        HMIView[][] views = new HMIView[ids.length + 1][];
        int[] nids = new int[ids.length + 1];
        int o = 0;
        boolean placed = false;
        for (int k = 0; k < ids.length; k++) {
            if (ids[k] == modelId) {
                return;                     // already listed: leave the stock entry alone
            }
            if (!placed && ids[k] > modelId) {
                nids[o] = modelId;
                views[o++] = view == null ? new HMIView[0] : new HMIView[] {view};
                placed = true;
            }
            nids[o] = ids[k];
            views[o++] = screen.findViews(ids[k]);
        }
        if (!placed) {
            nids[o] = modelId;
            views[o] = view == null ? new HMIView[0] : new HMIView[] {view};
        }
        screen.setViews(nids, views);
    }

    // ------------------------------------------------------------------ probe (log only)

    /*
     * Log format (one line per list, again with "(changed)" when its rows change):
     *   probe screen <id> rows: [<type> <labelId>/<modelId>/<internalId> "<text>"] ... (+<n> other)
     *   probe drawer <id> rows: ...
     * type: MenuItemController.TYPE_* as set when the screen is built (2 action, 4 submenu,
     * 8 checkbox, 32 multi-line label, 64 combo box, 128 rotary); 16 (TYPE_CONFIGURABLE) once
     * the HMI has set the row up (the "(changed)" lines of the step-3 log).
     * All of it runs on the HMI thread (createScreen, getOptionDrawers, UiJob.PROBE_RESCAN).
     */
    static void probeScreen(CarScreenFactory f, int id, Screen s) {
        Integer key = new Integer(id);
        MenuController menu = s instanceof AbstractScreenWidget ? findMenu((AbstractScreenWidget) s) : null;
        if (menu != null) {
            PROBED_MENUS.put(key, menu);
        }
        probeLog(f, key, id, menu, s == null ? " (no screen)" : " (no menu list)");
    }

    static void probeDrawer(CarScreenFactory f, DrawerController dc) {
        int id = dc.getID();
        Integer key = new Integer(-id - 1);
        MenuController menu = drawerMenu(dc);
        if (menu != null) {
            PROBED_MENUS.put(key, menu);
        }
        probeLog(f, key, id, menu, " (no menu list)");
    }

    /** Logs one list when its rows differ from what was last logged for it. */
    private static void probeLog(CarScreenFactory f, Integer key, int id, MenuController menu, String none) {
        StringBuffer rows = new StringBuffer(256);
        if (menu != null) {
            appendRows(f, menu, rows);
        } else {
            rows.append(none);
        }
        String text = rows.length() > 1500 ? rows.toString().substring(0, 1500) : rows.toString();
        Object before = PROBED.get(key);
        if (text.equals(before)) {
            return;
        }
        PROBED.put(key, text);
        StringBuffer sb = new StringBuffer(text.length() + 40).append(key.intValue() < 0 ? "probe drawer " : "probe screen ")
                .append(id);
        if (before != null) {
            sb.append(" (changed)");
        }
        HaLog.w(sb.append(text).toString());
    }

    /** UiJob.PROBE_RESCAN, on the HMI thread: rows filled in after the screen was created. */
    static void probeRescan() {
        CarScreenFactory f = probeFactory;
        if (f == null) {
            return;
        }
        Enumeration keys = PROBED_MENUS.keys();
        while (keys.hasMoreElements()) {
            Integer key = (Integer) keys.nextElement();
            int k = key.intValue();
            try {
                probeLog(f, key, k < 0 ? -k - 1 : k, (MenuController) PROBED_MENUS.get(key), "");
            } catch (Throwable t) {
                PROBED_MENUS.remove(key);
            }
        }
    }

    private static void appendRows(CarScreenFactory f, MenuController menu, StringBuffer sb) {
        List children = menu.getChildren();
        int n = children == null ? 0 : children.size();
        int rows = 0;
        sb.append(" rows:");
        for (int i = 0; i < n; i++) {
            Object c = children.get(i);
            if (!(c instanceof MenuItemController)) {
                continue;
            }
            MenuItemController mi = (MenuItemController) c;
            String t;
            try {
                t = f.getText(mi.getLabelId());
                if (t == null || t.length() == 0) {
                    t = mi.getMainLabelText();
                }
            } catch (Throwable e) {
                t = "?";
            }
            sb.append(" [").append(mi.getType()).append(' ').append(mi.getLabelId()).append('/')
                    .append(mi.getModelID()).append('/').append(mi.getInternalID()).append(" \"")
                    .append(t == null ? "" : t).append("\"]");
            rows++;
        }
        if (rows == 0) {
            sb.append(" (none)");
        }
        if (n > rows) {
            sb.append(" (+").append(n - rows).append(" other)");
        }
    }

    // ------------------------------------------------------------------ worker thread

    /** HMI thread (checkbox k pressed): the worker writes settings.conf. */
    static void requestWrite(int k, int v) {
        writeSeq = writeSeq + 1;
        HaLog.w(new StringBuffer(48).append("toggle ").append(HamibFiles.FLAG_KEYS[k]).append('=').append(v).toString());
        synchronized (WAKE) {
            PENDING[k] = v;
            WAKE.notifyAll();
        }
    }

    /** 0.3 name, kept for the tests: the "enabled" checkbox. */
    static void requestWrite(int v) {
        requestWrite(0, v);
    }

    /** Any thread: run one worker step now (row shown or hidden, log line queued). */
    static void kick() {
        synchronized (WAKE) {
            kicked = true;
            WAKE.notifyAll();
        }
    }

    static void startWorker() {
        synchronized (START) {
            if (worker != null) {
                return;
            }
            worker = new Thread(new HaCarUi(), "HamibHmi");
            worker.setDaemon(true);
            try {
                // never above NORM (the creating thread may be the HMI's, at a higher priority)
                int p = Thread.currentThread().getPriority();
                worker.setPriority(p < Thread.NORM_PRIORITY ? p : Thread.NORM_PRIORITY);
            } catch (Throwable ignored) {
                // keep the inherited priority
            }
            worker.start();
        }
    }

    private static boolean anyPending() {
        for (int k = 0; k < FLAGS; k++) {
            if (PENDING[k] >= 0) {
                return true;
            }
        }
        return false;
    }

    public void run() {
        if (mode == MODE_PROBE) {
            try {
                Thread.sleep(START_DELAY_MS);
            } catch (Throwable ignored) {
                // go on
            }
            // probe: only asks the HMI thread to re-read the logged lists; no file is written
            for (int i = 0; i < PROBE_RESCANS; i++) {
                post(new UiJob(UiJob.PROBE_RESCAN, 0, 0, 0));
                try {
                    Thread.sleep(PROBE_RESCAN_MS);
                } catch (Throwable ignored) {
                    // go on
                }
            }
            post(new UiJob(UiJob.PROBE_END, 0, 0, 0));
            HaLog.w("probe: re-reads ended");
            return;
        }
        if (mode != MODE_ON) {
            return;
        }
        while (true) {
            try {
                long wait = step();
                synchronized (WAKE) {
                    if (!kicked && !anyPending()) {
                        WAKE.wait(wait);        // 0 = until notified: no timer while hidden
                    }
                }
            } catch (Throwable t) {
                HaLog.w("worker: ", t);
                try {
                    Thread.sleep(POLL_MS * 5);
                } catch (Throwable ignored) {
                    // go on
                }
            }
        }
    }

    /**
     * One round of the mode=on worker (worker thread; the offline test calls it directly).
     * Writes pending checkbox values (one atomic write of settings.conf); reads files only when a
     * counted row is shown, after a write, or once at start; flushes the log. Returns how long to
     * wait before the next round unless woken: POLL_MS while shown, 0 (= no timeout) when not.
     */
    static long step() {
        HaLog.flush();
        int[] w = new int[FLAGS];
        boolean wrote = false;
        synchronized (WAKE) {
            for (int k = 0; k < FLAGS; k++) {
                w[k] = PENDING[k];
                PENDING[k] = -1;
                wrote = wrote || w[k] >= 0;
            }
            kicked = false;
        }
        if (wrote) {
            boolean ok = HamibFiles.writeKeys(settingsPath, HamibFiles.FLAG_KEYS, w);
            for (int k = 0; k < FLAGS; k++) {
                if (w[k] < 0) {
                    continue;
                }
                if (ok) {
                    FLAG_CACHE[k] = w[k];
                    if (k == 0) {
                        enabledCache = w[k];
                    }
                }
                HaLog.w(new StringBuffer(48).append(ok ? "settings.conf " : "settings.conf NOT written, ")
                        .append(HamibFiles.FLAG_KEYS[k]).append('=').append(w[k]).toString());
            }
        }
        boolean shown = shownRows > 0;
        boolean pre = prefetch || !initialRead;     // entry row shown, or start: page texts once
        prefetch = false;
        if (newVisit) {
            newVisit = false;
            visitRounds = 0;
            checkDue = false;
        }
        if (shown || wrote || pre) {
            initialRead = true;
            readFiles(!wrote, shown, pre);
        }
        if (shown && System.currentTimeMillis() - shownSince > VERIFY_SHOWN_MS) {
            shownSince = System.currentTimeMillis();
            post(new UiJob(UiJob.VERIFY_SHOWN, 0, 0, 0));
        }
        long side = 0L;
        try {
            side = sideWork();
        } catch (Throwable t) {
            HaLog.w("side work: ", t);
            side = SLOW_POLL_MS;
        }
        HaLog.flush();
        if (shown) {
            long ew = HaExtra.engineWait;                           // 0.9: an engine window ends on time
            return extraOn && engineOn && ew > 0L && ew < POLL_MS ? ew : POLL_MS;
        }
        return side;
    }

    // ------------------------------------------------------------------ 0.6 side work (worker)

    /**
     * Worker thread, every round while popups or gps are on: the daemon's status file (re-read
     * only when its size or time changed), then the popup check and the position work. Returns
     * the wait before the next round: POLL_MS (2 s), SLOW_POLL_MS (10 s) while the ignition is
     * off or the daemon is not running, shorter when a rate-limited popup is due; 0 = both off.
     */
    static long sideWork() {
        if (mode != MODE_ON || (!popupsOn && !gpsOn && !extraOn)) {
            return 0L;
        }
        sideRounds++;
        long now = clock();
        uptimeMs(now);
        refreshStatus();
        int ign = stFound ? HamibFiles.statusFlag(stCache, "ignition", -1) : -1;
        boolean known = HamibFiles.statusFlag(stCache, "ignition_known", 1) != 0;
        boolean ignOn = stFound && ign == 1;
        boolean ignOff = stFound && ign == 0 && known;
        long wait = ignOn || (stFound && !ignOff) ? POLL_MS : extraOn && engineOn ? ENGINE_SLOW_POLL_MS : SLOW_POLL_MS;
        if (popupsOn) {
            long gate = popupRound(now, ignOff);
            if (gate > 0L && gate < wait) {
                wait = gate;
            }
        }
        if (gpsOn) {
            boolean statusSend = HamibFiles.statusFlag(stCache, "send_location", 1) != 0;
            boolean sendLoc = FLAG_CACHE[1] != 0 && (!stFound || statusSend);
            boolean enabled = stFound && HamibFiles.statusFlag(stCache, "enabled", 1) != 0;
            boolean want = ignOn && sendLoc && enabled;
            String why = !sendLoc ? "send_location=0" : !stFound ? "daemon status missing" : !enabled ? "daemon disabled"
                    : !ignOn ? (ignOff ? "ignition off" : "ignition unknown") : "";
            HaGps.step(want, why, sendLoc, now, framework);
        }
        if (extraOn) {
            // 0.8: subscribed only with the daemon enabled and the ignition on (unknown = no)
            boolean enabled = stFound && HamibFiles.statusFlag(stCache, "enabled", 1) != 0;
            String why = !stFound ? "daemon status missing" : !enabled ? "daemon disabled"
                    : !ignOn ? (ignOff ? "ignition off" : "ignition unknown") : "";
            HaExtra.step(ignOn && enabled, why, now, framework);
            // 0.9: an engine window open, or the next one due before the next round
            long ew = HaExtra.engineWait;
            if (ew > 0L && ew < wait) {
                wait = ew;
            }
        }
        return wait;
    }

    /** Worker thread: /tmp/hamib_status into stCache, read only when its size or time changed. */
    static void refreshStatus() {
        long len = HamibFiles.fileSize(statusPath);
        long time = len < 0 ? 0L : new java.io.File(statusPath).lastModified();
        if (len == stLen && time == stTime) {
            return;
        }
        stLen = len;
        stTime = time;
        String text = len < 0 ? null : HamibFiles.readText(statusPath);
        stFound = text != null;
        stCache = HamibFiles.parse(text);
        statusReads++;
    }

    /**
     * Worker thread: new lines of messages.log -> at most one popup per 5 s (HaMsgWatch). The
     * popup itself is shown by UiJob.SHOW_POPUP on the HMI thread. Returns the ms until a
     * waiting popup may show (0 = none waiting).
     */
    static long popupRound(long now, boolean ignOff) {
        String tail = readMessages();
        int fresh = HaMsgWatch.update(msgLen >= 0, tail, msgPartial);
        if (fresh > 0) {
            HaLog.w(new StringBuffer(64).append("messages: ").append(fresh).append(" new, newest id=")
                    .append(HaMsgWatch.pendingId()).toString());
        }
        if (HaMsgWatch.pending() == 0) {
            return 0L;
        }
        int show = stFound ? HamibFiles.statusFlag(stCache, "show_popups", 1) : 1;
        String why = null;
        if (show == 0 || FLAG_CACHE[2] == 0) {
            why = "show_popups=0";
        } else if (ignOff) {
            why = "ignition off";
        }
        String text = HaMsgWatch.take(now, why == null);
        if (text != null) {
            deferLogged = false;
            popupText = text;
            popupArmedUntil = now + POPUP_AUTOHIDE_MS + 5000L;
            post(new UiJob(UiJob.SHOW_POPUP, HaMsgWatch.takenCount, 0, 0, HaMsgWatch.takenId));
            return 0L;
        }
        if (HaMsgWatch.skippedCount > 0) {
            int k = HaMsgWatch.skippedCount;
            HaLog.w(new StringBuffer(96).append("popup skipped (").append(why).append(") id=")
                    .append(HaMsgWatch.skippedId).append(k > 1 ? " +" : "").append(k > 1 ? String.valueOf(k - 1) : "")
                    .toString());
            return 0L;
        }
        if (!deferLogged) {
            deferLogged = true;
            HaLog.w(new StringBuffer(80).append("popup waiting (rate limit 5 s) id=").append(HaMsgWatch.pendingId())
                    .toString());
        }
        return HaMsgWatch.gateWait(now);
    }

    /** The position row of the page (worker thread). */
    static String locationRow(boolean en) {
        if (!gpsOn) {
            return en ? "Location: off (hmi.conf gps=off)" : "Posizione: spenta (hmi.conf gps=off)";
        }
        return HaGps.statusRow(en, clock());
    }

    /** Worker thread: status (Infoline or page texts), messages, and unless a write just
     *  happened, the checkbox values. Page texts only while the page is shown, or once when
     *  pre (entry row shown, or start). */
    private static void readFiles(boolean syncModels, boolean shown, boolean pre) {
        fileReads++;
        int seq = writeSeq;
        String text = HamibFiles.readText(statusPath);
        long since = text == null ? 0L : HamibFiles.ageSeconds(statusPath);
        Hashtable st = HamibFiles.parse(text);
        boolean page = shown && subShown > 0;
        if (!submenu) {
            String line = HamibFiles.statusLine(st, text != null, english, since);
            if (!line.equals(statusLine)) {
                statusLine = line;
                post(new UiJob(UiJob.REFRESH_INFOLINE, 0, 0, 0));
            }
        } else if (page || pre) {
            if (page) {
                visitRounds++;
                // the label text read back on the HMI thread, one round after the texts were set
                // (the model events queued by setText are dispatched by then); also on round 2
                if (checkDue || visitRounds == 2) {
                    checkDue = false;
                    post(new UiJob(UiJob.CHECK_TEXTS, visitRounds == 2 ? 1 : 0, 0, 0));
                }
                // 0.7: the list's focus (focused row, cursor) read on the HMI thread; logged in
                // full once per visit, then only when the focused row changes
                post(new UiJob(UiJob.FOCUS_STATE, 0, 0, 0));
            }
            boolean en = english;
            String[] rows = HamibFiles.statusRows(st, text != null, en, since, MENU_VERSION);
            long up = HamibFiles.toLong((String) st.get("uptime"), -1);
            long nowUp = text != null && up >= 0 ? up + since : -1;
            String[] msgs = HamibFiles.messageRows(readMessages(), msgPartial, nowUp, en, MSG_ROWS);
            String[] all = new String[TEXTS];
            System.arraycopy(rows, 0, all, 0, STATUS_ROWS);
            System.arraycopy(msgs, 0, all, STATUS_ROWS, MSG_ROWS);
            all[POS_IDX] = locationRow(en);
            String[] old = subTexts;
            int changed = 0;
            for (int i = 0; i < TEXTS; i++) {
                if (!all[i].equals(old[i])) {
                    changed++;
                }
            }
            if (changed > 0) {
                subTexts = all;
                post(new UiJob(UiJob.SET_TEXTS, 0, 0, 0));
                checkDue = page;
            }
            if (!page) {
                HaLog.w(new StringBuffer(64).append("submenu texts prefetched (page not shown): ").append(changed)
                        .append(" changed").toString());
            } else if (visitRounds <= 3 || visitRounds % 30 == 0) {
                // proof that the 2 s rounds go on while the page is open (first 3, then every minute)
                HaLog.w(new StringBuffer(64).append("submenu poll ").append(visitRounds).append(": ").append(changed)
                        .append(" texts changed").toString());
            }
            if (page && logTexts) {
                logTexts = false;
                StringBuffer sb = new StringBuffer(256).append("submenu texts:");
                for (int i = 0; i < TEXTS; i++) {
                    sb.append(i == 0 ? " " : " | ").append(all[i]);
                }
                HaLog.w(sb.length() > 1500 ? sb.toString().substring(0, 1500) : sb.toString());
            }
        }
        if (!syncModels) {
            return;
        }
        boolean[] flags = HamibFiles.readFlags(settingsPath);
        if (flags == null) {
            return;
        }
        int n = submenu ? FLAGS : 1;
        for (int k = 0; k < n; k++) {
            int want = flags[k] ? 1 : 0;
            FLAG_CACHE[k] = want;
            if (k == 0) {
                enabledCache = want;
            }
            ChoiceModel m = FLAG_MODELS[k];
            if (m != null && m.getValue() != want) {
                post(new UiJob(UiJob.SYNC_MODEL, want, seq, k));
            }
        }
    }

    /** Worker thread: the tail of messages.log, re-read only when its size or time changed. */
    private static String readMessages() {
        long len = HamibFiles.fileSize(messagesPath);
        long time = len < 0 ? 0L : new java.io.File(messagesPath).lastModified();
        if (len == msgLen && time == msgTime && (len < 0 || msgTail != null)) {
            return msgTail;                 // unchanged (an unreadable file is tried again)
        }
        msgLen = len;
        msgTime = time;
        boolean[] partial = new boolean[1];
        msgTail = len < 0 ? null : HamibFiles.readTail(messagesPath, HamibFiles.MESSAGES_TAIL, partial);
        msgPartial = partial[0];
        messageReads++;
        HaLog.w(len < 0 ? "messages.log: none" : new StringBuffer(48).append("messages.log: ").append(len)
                .append(" bytes, tail read").toString());
        return msgTail;
    }

    /** Work for the HMI thread: the only place where our models or rows are changed. */
    static final class UiJob implements Runnable {
        static final int REFRESH_INFOLINE = 1, SYNC_MODEL = 2, PROBE_RESCAN = 3, PROBE_END = 4, VERIFY_SHOWN = 5,
                SET_TEXTS = 6, CHECK_TEXTS = 7, SHOW_POPUP = 8, FOCUS_STATE = 9;
        private final int kind, value, seq, key;
        private final String text;

        UiJob(int kind, int value, int seq, int key, String text) {
            this.kind = kind;
            this.value = value;
            this.seq = seq;
            this.key = key;
            this.text = text;
        }

        UiJob(int kind, int value, int seq, int key) {
            this(kind, value, seq, key, null);
        }

        /** 0.3 form (key 0 = "enabled"), kept for the tests. */
        UiJob(int kind, int value, int seq) {
            this(kind, value, seq, 0);
        }

        public void run() {
            try {
                if (kind == PROBE_RESCAN) {
                    probeRescan();
                } else if (kind == PROBE_END) {
                    PROBED_MENUS.clear();
                } else if (kind == SYNC_MODEL) {
                    // dropped when a checkbox was pressed after the file was read
                    ChoiceModel m = FLAG_MODELS[key];
                    if (m != null && seq == writeSeq && m.getValue() != value) {
                        m.setValue(value);
                        HaLog.w(new StringBuffer(48).append("checkbox ").append(HamibFiles.FLAG_KEYS[key]).append('=')
                                .append(value).append(" (from settings.conf)").toString());
                    }
                } else if (kind == REFRESH_INFOLINE) {
                    for (int i = 0; i < ROWS.size(); i++) {
                        HaRow r = (HaRow) ROWS.elementAt(i);
                        if (r.shown && r.role == ROLE_MAIN) {
                            r.updateInfoLineText();
                        }
                    }
                } else if (kind == SET_TEXTS) {
                    setTexts();
                } else if (kind == CHECK_TEXTS) {
                    checkTexts(value != 0);
                } else if (kind == VERIFY_SHOWN) {
                    verifyShown();
                } else if (kind == SHOW_POPUP) {
                    showPopupNow(text, value);
                } else if (kind == FOCUS_STATE) {
                    focusState();
                }
            } catch (Throwable t) {
                // never let ours stop the HMI thread
                if (kind == SHOW_POPUP) {
                    HaLog.w("popup skipped (error) id=", text);
                }
            }
        }
    }

    /**
     * UiJob.SET_TEXTS, HMI thread: the stock update path. LabelModel.setText stores the text and,
     * while the model is connected, posts a ModelUpdateEvent that the screen hands to the views
     * listed for the model id (our row and, once configured, its label). Empty message rows hidden.
     */
    static void setTexts() {
        String[] t = subTexts;
        int set = 0;
        for (int i = 0; i < TEXTS; i++) {
            LabelModel m = TEXT_MODELS[i];
            if (m != null && t[i] != null && !t[i].equals(m.getText())) {
                m.setText(t[i]);
                set++;
            }
        }
        applyRowVisibility(t, subShown > 0);
        if (firstSetOfVisit && subShown > 0) {
            firstSetOfVisit = false;
            LabelModel m = TEXT_MODELS[0];
            HaLog.w(new StringBuffer(160).append("submenu texts set: ").append(set)
                    .append(" via LabelModel.setText (model event path), model 602920 connected ")
                    .append(m == null ? "?" : m.connected() ? "yes" : "NO").append(", views for 602920:")
                    .append(viewsOf(MODEL_STATUS0)).toString());
        }
    }

    /** HMI thread: the class names of the screen views listed for a model id of the last page. */
    static String viewsOf(int modelId) {
        AbstractScreenWidget s = pageScreen;
        HMIView[] v = s == null ? null : s.findViews(modelId);
        if (v == null || v.length == 0) {
            return " none";
        }
        StringBuffer sb = new StringBuffer(48);
        for (int i = 0; i < v.length; i++) {
            sb.append(' ').append(v[i] instanceof HaRow ? "row" : v[i] instanceof LabelController ? "label"
                    : v[i] == null ? "null" : shortName(v[i]));
        }
        return sb.toString();
    }

    /** The label the stock builder put into a text row (model id of the row), else its first label. */
    static LabelController labelOf(HaRow r) {
        List c = r.getChildren();
        LabelController first = null;
        for (int i = 0; c != null && i < c.size(); i++) {
            Object o = c.get(i);
            if (o instanceof LabelController) {
                LabelController l = (LabelController) o;
                if (l.getModelID() == r.getModelID()) {
                    return l;
                }
                if (first == null) {
                    first = l;
                }
            }
        }
        return first;
    }

    /**
     * UiJob.CHECK_TEXTS, HMI thread, one round (2 s) after SET_TEXTS: reads back the text each
     * shown text row really displays (its label's text) and compares it with its model. A stale
     * label (the model event did not reach it) is updated directly, as LabelController does on a
     * model event: updateContent (re-reads the model), then triggerRepaint. Logged on the first
     * check of a visit (with the breadcrumbs) and whenever the result changes.
     */
    static void checkTexts(boolean first) {
        int rows = 0, match = 0, stale = 0, fixed = 0, unconfigured = 0;
        StringBuffer detail = new StringBuffer(160);
        for (int i = 0; i < SUB_ROWS.size(); i++) {
            HaRow r = (HaRow) SUB_ROWS.elementAt(i);
            if (!r.shown || r.textIdx < 0) {
                continue;
            }
            LabelModel m = TEXT_MODELS[r.textIdx];
            if (m == null) {
                continue;
            }
            rows++;
            LabelController l = labelOf(r);
            if (l == null) {
                unconfigured++;
                continue;
            }
            String want = m.getText();
            String seen = l.getText();
            if (same(want, seen)) {
                match++;
                continue;
            }
            stale++;
            if (detail.length() < 120) {
                detail.append(" [").append(r.name).append(": view \"").append(seen).append("\" model \"").append(want)
                        .append("\"]");
            }
            l.updateContent();
            l.triggerRepaint();
            if (same(want, l.getText())) {
                fixed++;
            }
        }
        int state = stale > 0 ? 1 : 0;
        if (first || state != checkState) {
            checkState = state;
            StringBuffer sb = new StringBuffer(320).append("submenu view check: ").append(rows)
                    .append(" text rows shown, ").append(match).append(" show the model text");
            if (unconfigured > 0) {
                sb.append(", ").append(unconfigured).append(" without a label yet");
            }
            if (stale > 0) {
                sb.append(", ").append(stale).append(" STALE -> direct label update (updateContent + triggerRepaint), ")
                        .append(fixed).append(" fixed").append(detail.toString());
            } else {
                sb.append(" (path: model event)");
            }
            LabelModel m0 = TEXT_MODELS[0];
            sb.append("; model 602920 connected ").append(m0 == null ? "?" : m0.connected() ? "yes" : "NO")
                    .append(", views for 602920:").append(viewsOf(MODEL_STATUS0));
            HaLog.w(sb.length() > 1500 ? sb.toString().substring(0, 1500) : sb.toString());
        }
        if (first) {
            LabelController[] c = pageCrumbs;
            int[] stock = pageCrumbIds;
            StringBuffer sb = new StringBuffer(160).append("submenu breadcrumbs:");
            for (int k = 0; c != null && stock != null && k < c.length && k < stock.length; k++) {
                int[] now = c[k] == null ? null : c[k].getTextIds();
                sb.append(k == 0 ? " " : " | ").append(now != null && now.length > 0 ? now[0] : stock[k]);
                if (now != null && now.length > 0 && now[0] != stock[k]) {
                    sb.append(" (stock ").append(stock[k]).append(')');
                }
                if (c[k] == null) {
                    sb.append(" missing");
                } else {
                    sb.append(c[k].isVisible() ? " visible \"" : " hidden \"").append(c[k].getText()).append('"');
                }
            }
            HaLog.w(sb.toString());
        }
    }

    static boolean same(String a, String b) {
        return a == null || a.length() == 0 ? b == null || b.length() == 0 : a.equals(b);
    }

    /**
     * 0.7, UiJob.FOCUS_STATE, HMI thread, every round while the page is shown (no I/O): the
     * list's focused item (MenuController.hasFocusedItem / getFocusedIndex: MenuItemIndex.widget
     * = child index of the list) and, on the first round of a visit, the cursor
     * (getChildOfRole(1), isOnScreen, isFocusCursorVisible = no hide reason) and every row of the
     * page: F focusable, - not focusable, h hidden (MenuController skips hidden rows). Later
     * rounds log only a change of the focused row, at most FOCUS_LOG_MAX lines per visit.
     */
    static void focusState() {
        focusJobs++;
        MenuController menu = pageMenu;
        if (menu == null || subShown == 0) {
            return;
        }
        List kids = menu.getChildren();
        Object focused = null;
        int index = -1;
        if (menu.hasFocusedItem()) {
            MenuItemIndex fi = menu.getFocusedIndex();
            if (fi != null) {
                index = fi.widget;
                if (kids != null && index >= 0 && index < kids.size()) {
                    focused = kids.get(index);
                }
            }
        }
        boolean full = focusFirst;
        if (!full && focused == focusLogged) {
            return;
        }
        focusLogged = focused;
        if (full) {
            focusFirst = false;
            focusLines = 0;
        } else if (focusLines >= FOCUS_LOG_MAX) {
            return;
        } else {
            focusLines++;
        }
        StringBuffer sb = new StringBuffer(full ? 480 : 96).append(full ? "submenu focus: " : "submenu focus moved: ");
        if (index < 0) {
            sb.append("no focused row");
        } else {
            sb.append("child ").append(index).append(" = ");
            int k = rowNumber(kids, focused);
            if (k >= 0) {
                HaRow r = (HaRow) focused;
                sb.append("row ").append(k).append(' ').append(r.name).append(r.isFocusable() ? "" : " (not focusable)");
            } else {
                sb.append(focused == null ? "null" : shortName(focused));
            }
        }
        if (full) {
            AbstractWidget c = menu.getChildOfRole(CURSOR_ROLE);
            sb.append("; cursor ").append(c == null ? "NONE" : shortName(c)).append(" (").append(pageCursor).append(')');
            if (c != null) {
                sb.append(", on screen ").append(c.isOnScreen() ? "yes" : "no");
            }
            sb.append(", hidden by the menu ").append(menu.isFocusCursorVisible() ? "no" : "YES");
            sb.append("; rows (F focusable, - not, h hidden):");
            int k = 0;
            for (int i = 0; kids != null && i < kids.size(); i++) {
                if (kids.get(i) instanceof HaRow) {
                    HaRow r = (HaRow) kids.get(i);
                    sb.append(' ').append(k++).append(r.isVisible() ? (r.isFocusable() ? "F" : "-") : "h");
                }
            }
        }
        HaLog.w(sb.toString());
    }

    /** Our row number of a list child (0 = first of our rows), or -1 if it is not one of them. */
    static int rowNumber(List kids, Object child) {
        if (!(child instanceof HaRow)) {
            return -1;
        }
        int k = 0;
        for (int i = 0; kids != null && i < kids.size(); i++) {
            Object o = kids.get(i);
            if (o == child) {
                return k;
            }
            if (o instanceof HaRow) {
                k++;
            }
        }
        return -1;
    }

    /** HMI thread, after 15 min of polling: recount the rows that are really connected. */
    static void verifyShown() {
        int n = 0;
        int sub = 0;
        for (int v = 0; v < 2; v++) {
            Vector rows = v == 0 ? ROWS : SUB_ROWS;
            for (int i = 0; i < rows.size(); i++) {
                HaRow r = (HaRow) rows.elementAt(i);
                if (r.shown && !r.isConnected()) {
                    r.shown = false;
                }
                if (r.shown && r.role != ROLE_ENTRY) {
                    n++;
                    if (r.role == ROLE_SUB) {
                        sub++;
                    }
                }
            }
        }
        if (n != shownRows) {
            HaLog.w("rows shown recounted: ", String.valueOf(n));
        }
        shownRows = n;
        subShown = sub;
        shownSince = System.currentTimeMillis();
        kick();
    }

    /** Posts to the HMI's event thread; drops the job if the dispatcher is not reachable. */
    static void post(Runnable r) {
        try {
            IFrameworkAccess fw = framework;
            HMIService s = fw == null ? null : fw.getHMIService();
            EventDispatcher d = s == null ? null : s.getEventDispatcher();
            if (d == null) {
                return;
            }
            if (d.isDispatchThread()) {
                r.run();
            } else {
                d.postEvent(new RunnableEvent(r));
            }
        } catch (Throwable t) {
            HaLog.w("post failed: ", t);
        }
    }
}
