/*
 * hamib HMI module (0.8, engine sampler 0.9): active DSI subscriptions for data the stock HMI
 * does not subscribe to on this car (AdBlue, start/stop, efficiency-program consumption) and the
 * view options that say whether the car has them. The values go to /tmp/hamib_extra for the
 * daemon; nothing depends on the DSITracer seeing our subscriptions. Plan section 17.
 *
 * 0.9 engine sampler (hmi.conf "engine=off" turns it off, "engine_period=<s>" sets the period):
 * the car has no low-rate "engine running" signal (StartStopState and BCmE are invalid on the
 * test car, ClampSignal has only clamp15 / clamp50 = cranking, OilLevelData.warnings stays 4 with
 * the engine running, MidFrequent has no engine field), so whether the engine runs comes from
 * DynamicVehicleInfoHighFrequent.engineSpeed (rpm), DSICarVehicleStates ATTR 14. That attribute
 * updates at a high rate (the stock Sport page draws gauges from it; no Java-side throttle in
 * SportComponentEvo / AbstractDrivingSchoolComponent) and DSICarVehicleStates is traced at
 * "full", so every update is also a line in the DSITracer stream. It is therefore subscribed
 * only for one short WINDOW per period: setNotification({14}) with the same HaVsListener, at
 * least ENGINE_WINDOW_MS (the LAST value counts: a first value may be the provider's cached
 * one), at most ENGINE_WINDOW_MAX_MS, then clearNotification({14}). Only while the view option
 * engineSpeed (ATTR 12) is 2 (exists) and the extra subscriptions are on (ignition on, daemon
 * enabled). running = engineSpeed >= ENGINE_ON_RPM, stopped = engineSpeed <= ENGINE_OFF_RPM,
 * in between (cranking, spinning down) = the previous state (stopped if none): hysteresis.
 * ENGINE_MISSES windows in a row without a valid value = unknown (-1). A change is written to
 * /tmp/hamib_extra at once (not after the 5 s of the other values), as engine_running=0|1|-1;
 * the key is left out until the first window of an ignition cycle.
 *
 * Services, attributes and listener methods (javap of the K3346 lsd.jxe; the attribute id of
 * every update method checked in the stock dispatchers, e.g. DSICarEcoDispatcher.
 * updateBCmEConsumption -> getNotificationListenerIterator(3)):
 *   DSICarVehicleStates   11 updateVehicleInfoViewOptions (scrInfo = AdBlue availability)
 *                         18 updateDynamicVehicleInfoSCR (AdBlue; the stock AbstractAdBlueComponent
 *                            subscribes exactly {11, 18})
 *                         13 updateDynamicVehicleInfoMidFrequentViewOptions (15 batteryVoltage)
 *                         12 updateDynamicVehicleInfoHighFrequentViewOptions (1 engineSpeed,
 *                            12 vehicleSpeed); 14 updateDynamicVehicleInfoHighFrequent (1
 *                            engineSpeed) only in the 0.9 engine windows, never all the time
 *   DSICarEco             1 updateBCmEViewOptions (1 consumption), 3 updateBCmEConsumption(
 *                         consumptionValue, maxConsumptionValue, consumptionUnit, validFlag) (the
 *                         stock AbstractConsumerDisplayComponent log text), 12
 *                         updateStartStopViewOptions (0 state), 8 updateStartStopState(state, valid)
 *   DSICarAuxHeaterCooler 1 updateAuxHeaterCoolerViewOptions (0 auxHeaterCoolerState)
 *   DSICarKombi           4 updateBCViewOptions: the temperature view options have no attribute of
 *                         their own, they are fields of BCViewOptions (27 oilTemperature, 35
 *                         outsideTemperature, 56 oilTemperatureValue, 57 coolantTemperature, by
 *                         javap field order; 0 currentConsumption1). The stock HMI already
 *                         subscribes ATTR 4, so this adds no request to the car.
 *
 * Same pattern as HaGps (0.6, proven in the car): one org.osgi.util.tracker.ServiceTracker per
 * service name (as AbstractCarComponent.registerDSI), the main instance only (DEVICE_INSTANCE
 * Integer 0 or no property), setNotification(int[], listener) (DSIBase, as
 * AbstractCarComponent.setDSIAttributeNotification) from OUR worker thread; release =
 * clearNotification(int[], listener), ServiceTracker.close() -> removedService -> ungetService.
 * Subscribed only while hmi.conf extra is on, the daemon is enabled and the ignition is on
 * (/tmp/hamib_status); released when any of these stops, on a DSI asyncException of that service
 * (retry after 60 s, at most 3 times per ignition cycle) and on any Throwable (retry after 60 s).
 * A service that is not registered is waited for, logged once after 30 s, and never started:
 * no startDSIService (the stock components call ICarApplication.startDSIServiceForComponent,
 * we do not), no IPowerManager, no OOC, no setCarMenuState, no request of any kind.
 *
 * Threads:
 *   DSI dispatcher  Ha*Listener -> on*: copy numbers under the VAL lock, count; no I/O, no log,
 *                   no allocation, never throws (check.sh scans the bytecode).
 *   OSGi            addingService / removedService: keep or drop the service object.
 *   worker          step(): subscribe / release, the /tmp/hamib_extra writer, the log.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import org.dsi.ifc.base.DSIBase;
import org.dsi.ifc.base.DSIListener;
import org.dsi.ifc.carauxheatercooler.AuxHeaterCoolerViewOptions;
import org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCooler;
import org.dsi.ifc.careco.BCmEViewOptions;
import org.dsi.ifc.careco.DSICarEco;
import org.dsi.ifc.careco.StartStopViewOptions;
import org.dsi.ifc.carkombi.BCViewOptions;
import org.dsi.ifc.carkombi.DSICarKombi;
import org.dsi.ifc.carvehiclestates.DSICarVehicleStates;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequent;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequentViewOptions;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoMidFrequentViewOptions;
import org.dsi.ifc.carvehiclestates.DynamicVehicleInfoSCR;
import org.dsi.ifc.carvehiclestates.VehicleInfoViewOptions;
import org.dsi.ifc.global.CarViewOption;
import org.osgi.framework.BundleContext;
import org.osgi.framework.ServiceReference;
import org.osgi.util.tracker.ServiceTracker;
import org.osgi.util.tracker.ServiceTrackerCustomizer;

import de.audi.atip.base.IFrameworkAccess;

final class HaExtra implements ServiceTrackerCustomizer {
    static final String DEVICE_INSTANCE = "DEVICE_INSTANCE";     // DSIBase.DEVICE_INSTANCE

    /* Services. */
    static final int S_VS = 0, S_ECO = 1, S_AUX = 2, S_KOMBI = 3, SERVICES = 4;
    static final String[] DSI_NAMES = new String[] {
        "org.dsi.ifc.carvehiclestates.DSICarVehicleStates", "org.dsi.ifc.careco.DSICarEco",
        "org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCooler", "org.dsi.ifc.carkombi.DSICarKombi"};
    static final String[] SHORT = new String[] {"DSICarVehicleStates", "DSICarEco", "DSICarAuxHeaterCooler", "DSICarKombi"};
    static final String[] SVC_KEY = new String[] {"vehiclestates", "eco", "auxheater", "kombi"};
    /* The attributes of each service (DSICarVehicleStates.ATTR_*, DSICarEco.ATTR_*, ...). */
    static final int[][] ATTRS = new int[][] {{11, 18, 13, 12}, {1, 3, 12, 8}, {1}, {4}};
    static final String[] ATTR_TEXT = new String[] {"ATTR 11,18,13,12", "ATTR 1,3,12,8", "ATTR 1", "ATTR 4"};

    /* Groups = one attribute each; the prefix of their keys in /tmp/hamib_extra. */
    static final int G_VINFO = 0, G_SCR = 1, G_MIDVIEW = 2, G_HIGHVIEW = 3, G_BCMEVIEW = 4, G_BCME = 5,
            G_SSVIEW = 6, G_SS = 7, G_AUXVIEW = 8, G_BCVIEW = 9, GROUPS = 10;
    static final String[] GNAME = new String[] {"vinfo", "scr", "midview", "highview", "bcmeview", "bcme", "ssview",
        "startstop", "auxview", "bcview"};
    /* CarViewOption fields stored per group (state, reason pairs); 0 = a data group. */
    static final int[] GVIEWS = new int[] {2, 0, 21, 19, 11, 0, 4, 0, 14, 5};
    /* Named keys of the view groups: key -> pair index (javap field order of the stock class). */
    static final String[][] VIEW_KEYS = new String[][] {
        {"scr_view", "drvschool_view"}, null, {"view_batt_voltage"}, {"view_engine_speed", "view_vehicle_speed"},
        {"bcme_consumption_view"}, null, {"startstop_view"}, null, {"aux_heater_view"},
        {"view_outside_temp", "view_oil_temp", "view_coolant_temp", "view_oil_temp_setting", "view_current_consumption"}};
    static final int[][] VIEW_IDX = new int[][] {
        {1, 0}, null, {15}, {1, 12}, {1}, null, {0}, null, {0}, {2, 3, 4, 1, 0}};
    static final long WRITE_MS = 5000L;
    static final long RETRY_MS = 60000L;
    static final long MISSING_MS = 30000L;
    static final int ASYNC_MAX = 3;                 // asyncExceptions per service and ignition cycle
    static final int VIEW_LOG_MAX = 40;             // "extra view changed" lines per module run

    /* 0.9 engine sampler: DSICarVehicleStates ATTR 14 in short windows (see the header). */
    static final int[] ENGINE_ATTRS = new int[] {14};
    static final int ENGINE_VIEW_PAIR = 1;          // engineSpeed: pair 1 of the ATTR 12 view options
    static final long ENGINE_WINDOW_MS = 600L;
    static final long ENGINE_WINDOW_MAX_MS = 1500L;
    static final int ENGINE_ON_RPM = 400;           // idle is about 700; cranking about 200-300
    static final int ENGINE_OFF_RPM = 100;
    static final int ENGINE_MISSES = 3;
    static final int ENGINE_STATS_EVERY = 100;      // a statistics line every 100 windows
    /* set by HaCarUi.loadConfig from hmi.conf ("engine", "engine_period") */
    static volatile long enginePeriodMs = HamibFiles.ENGINE_PERIOD_DEFAULT_S * 1000L;

    static String extraPath = HamibFiles.EXTRA;

    /* ---- written by the DSI threads (on*), read by the worker; guarded by VAL ---- */
    private static final Object VAL = new Object();
    private static final int[] SEQ = new int[GROUPS];
    private static final int[] VALID = new int[GROUPS];
    private static final int[][] VIEW = new int[][] {new int[4], null, new int[42], new int[38], new int[22], null,
        new int[8], null, new int[28], new int[10]};
    /* data groups: SCR range, rangeUnit, level, volumeUnit, status; BCmE value, max, unit; start/stop
     * state; aux heater timer mode */
    static final int N_SCR_RANGE = 0, N_SCR_RANGE_UNIT = 1, N_SCR_LEVEL = 2, N_SCR_VOL_UNIT = 3, N_SCR_STATUS = 4,
            N_BCME = 5, N_BCME_MAX = 6, N_BCME_UNIT = 7, N_SS = 8, N_AUX_TIMER = 9, NUMS = 10;
    private static final int[] NUM = new int[NUMS];
    /* SCR refillLevelMin, refillLevelMax, tankVolume */
    private static final float[] FLO = new float[3];
    private static final int[] ASYNC_N = new int[SERVICES];
    private static final int[] ASYNC_CODE = new int[SERVICES];
    /* 0.9: the last DynamicVehicleInfoHighFrequent (ATTR 14): engineSpeed, validity, count */
    private static int engRpm = -1, engValid, engSeq;

    /* ---- the tracked services (tracker callbacks write, the worker reads); guarded by SVC ---- */
    private static final Object SVC = new Object();
    private static final DSIBase[] svc = new DSIBase[SERVICES];
    private static final int[] svcLost = new int[SERVICES];
    private static BundleContext ctx;

    /* ---- worker only ---- */
    private static final ServiceTracker[] trackers = new ServiceTracker[SERVICES];
    private static final DSIListener[] listeners = new DSIListener[SERVICES];
    static final boolean[] subscribed = new boolean[SERVICES];
    private static final long[] retryAt = new long[] {Long.MIN_VALUE, Long.MIN_VALUE, Long.MIN_VALUE, Long.MIN_VALUE};
    private static final long[] openedAt = new long[SERVICES];
    private static final int[] asyncSeen = new int[SERVICES];
    private static final int[] asyncStreak = new int[SERVICES];
    private static final boolean[] gaveUp = new boolean[SERVICES];
    private static final boolean[] missingLogged = new boolean[SERVICES];
    private static final int[] seenLost = new int[SERVICES];
    private static final String[] svcState = new String[] {"off", "off", "off", "off"};
    private static boolean cycleOn;
    private static final int[] seenSeq = new int[GROUPS];
    private static final String[] gText = new String[GROUPS];     // values of each group (no counter)
    private static final int[] gCount = new int[GROUPS];
    private static final String[] gLogged = new String[GROUPS];   // last logged text of a view group
    private static int viewLogs;
    private static String state = "starting";
    private static String why = "";
    private static String writtenCmp;
    private static long lastWrite = Long.MIN_VALUE;
    static int subscribes, releases, writes, writeFails, errors;   // test / log counters

    /* ---- 0.9 engine sampler, worker only ---- */
    static boolean engSubscribed;                  // ATTR 14 subscribed: a window is open
    private static long engOpenedAt;
    private static long engNextAt = Long.MIN_VALUE;
    private static int engSeqAtOpen;
    /* -2 no window yet in this ignition cycle (key left out), -1 unknown, 0 stopped, 1 running */
    static int engRunning = -2;
    private static int engWritten = -2;            // engRunning of the last file written
    private static int engMisses;
    private static String engViewLogged = "";      // the view state last logged ("" = none)
    static int engWindows, engSamples, engUpdates; // windows opened, with a valid value, updates seen
    private static int engStatN, engStatSum, engStatMax;
    /* ms until the worker should look again for the sampler (0 = no need), read by HaCarUi.sideWork */
    static long engineWait;

    private final int idx;

    private HaExtra(int idx) {
        this.idx = idx;
    }

    // ------------------------------------------------------------------ DSI threads

    /** One CarViewOption into a[2i], a[2i + 1] (-1, -1 when missing). Calls nothing. */
    private static void cv(int[] a, int i, CarViewOption c) {
        if (c == null) {
            a[2 * i] = -1;
            a[2 * i + 1] = -1;
        } else {
            a[2 * i] = c.state;
            a[2 * i + 1] = c.reason;
        }
    }

    /** No value object: every pair -1. Calls nothing. */
    private static void none(int[] a) {
        for (int i = 0; i < a.length; i++) {
            a[i] = -1;
        }
    }

    /** DSICarVehicleStates ATTR 11. */
    static void onInfoView(VehicleInfoViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_VINFO];
                if (o == null) {
                    none(a);
                } else {
                    cv(a, 0, o.drvSchoolSystem);
                    cv(a, 1, o.scrInfo);
                }
                VALID[G_VINFO] = valid;
                SEQ[G_VINFO]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarVehicleStates ATTR 18 (AdBlue). */
    static void onScr(DynamicVehicleInfoSCR o, int valid) {
        try {
            synchronized (VAL) {
                if (o == null) {
                    NUM[N_SCR_RANGE] = -1;
                    NUM[N_SCR_RANGE_UNIT] = -1;
                    NUM[N_SCR_LEVEL] = -1;
                    NUM[N_SCR_VOL_UNIT] = -1;
                    NUM[N_SCR_STATUS] = -1;
                    FLO[0] = -1.0f;
                    FLO[1] = -1.0f;
                    FLO[2] = -1.0f;
                } else {
                    NUM[N_SCR_RANGE] = o.range;
                    NUM[N_SCR_RANGE_UNIT] = o.rangeUnit;
                    NUM[N_SCR_LEVEL] = o.level & 0xff;
                    NUM[N_SCR_VOL_UNIT] = o.volumeUnit;
                    NUM[N_SCR_STATUS] = o.status;
                    FLO[0] = o.refillLevelMin;
                    FLO[1] = o.refillLevelMax;
                    FLO[2] = o.tankVolume;
                }
                VALID[G_SCR] = valid;
                SEQ[G_SCR]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarVehicleStates ATTR 13. */
    static void onMidView(DynamicVehicleInfoMidFrequentViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_MIDVIEW];
                if (o == null) {
                    none(a);
                } else {
                    cv(a, 0, o.currentGear);
                    cv(a, 1, o.recommendedGear);
                    cv(a, 2, o.clutch);
                    cv(a, 3, o.acceleratorKickDown);
                    cv(a, 4, o.driverIsBraking);
                    cv(a, 5, o.coastingIsActive);
                    cv(a, 6, o.gearboxOilTemperature);
                    cv(a, 7, o.blinkingState);
                    cv(a, 8, o.aCCIsActive);
                    cv(a, 9, o.automaticGearShiftTransMode);
                    cv(a, 10, o.recuperationLevel);
                    cv(a, 11, o.hdcColor);
                    cv(a, 12, o.hdcSpeed);
                    cv(a, 13, o.edsDisplay);
                    cv(a, 14, o.valetParkingState);
                    cv(a, 15, o.batteryVoltage);
                    cv(a, 16, o.lowBeamHeadlightIsActive);
                    cv(a, 17, o.highBeamHeadlightIsActive);
                    cv(a, 18, o.fogLightFrontIsActive);
                    cv(a, 19, o.fogLightRearIsActive);
                    cv(a, 20, o.daytimeRunningLightIsActive);
                }
                VALID[G_MIDVIEW] = valid;
                SEQ[G_MIDVIEW]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarVehicleStates ATTR 12 (only the view options, never ATTR 14). */
    static void onHighView(DynamicVehicleInfoHighFrequentViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_HIGHVIEW];
                if (o == null) {
                    none(a);
                } else {
                    cv(a, 0, o.longitudinalAcceleration);
                    cv(a, 1, o.engineSpeed);
                    cv(a, 2, o.powermeter);
                    cv(a, 3, o.lateralAcceleration);
                    cv(a, 4, o.relChargingAirPressure);
                    cv(a, 5, o.absChargingAirPressure);
                    cv(a, 6, o.currentOutputPower);
                    cv(a, 7, o.currentTorque);
                    cv(a, 8, o.yawRate);
                    cv(a, 9, o.brakePressure);
                    cv(a, 10, o.wheelAngle);
                    cv(a, 11, o.acceleratorPosition);
                    cv(a, 12, o.vehicleSpeed);
                    cv(a, 13, o.systemCycleDistance);
                    cv(a, 14, o.torqueDistributionFrontLeft);
                    cv(a, 15, o.torqueDistributionFrontRight);
                    cv(a, 16, o.torqueDistributionRearLeft);
                    cv(a, 17, o.torqueDistributionRearRight);
                    cv(a, 18, o.realVehicleSpeed);
                }
                VALID[G_HIGHVIEW] = valid;
                SEQ[G_HIGHVIEW]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarVehicleStates ATTR 14 (0.9, only during an engine window): engineSpeed only. */
    static void onHigh(DynamicVehicleInfoHighFrequent o, int valid) {
        try {
            synchronized (VAL) {
                if (o == null) {
                    engRpm = -1;
                    engValid = 0;
                } else {
                    engRpm = o.engineSpeed;
                    engValid = valid;
                }
                engSeq++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarEco ATTR 1. */
    static void onBcmeView(BCmEViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_BCMEVIEW];
                if (o == null) {
                    none(a);
                } else {
                    cv(a, 0, o.consumerList);
                    cv(a, 1, o.consumption);
                    cv(a, 2, o.liveTip);
                    cv(a, 3, o.energyFlowComfort);
                    cv(a, 4, o.rangeGainTotal);
                    cv(a, 5, o.consumerListConsumption);
                    cv(a, 6, o.consumerListRange);
                    cv(a, 7, o.currentRange);
                    cv(a, 8, o.bcmeSetFactoryDefault);
                    cv(a, 9, o.currentRangeSOC);
                    cv(a, 10, o.catalogueRange);
                }
                VALID[G_BCMEVIEW] = valid;
                SEQ[G_BCMEVIEW]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarEco ATTR 3: (consumptionValue, maxConsumptionValue, consumptionUnit, validFlag). */
    static void onBcme(int value, int max, int unit, int valid) {
        try {
            synchronized (VAL) {
                NUM[N_BCME] = value;
                NUM[N_BCME_MAX] = max;
                NUM[N_BCME_UNIT] = unit;
                VALID[G_BCME] = valid;
                SEQ[G_BCME]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarEco ATTR 12. */
    static void onSsView(StartStopViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_SSVIEW];
                if (o == null) {
                    none(a);
                } else {
                    cv(a, 0, o.state);
                    cv(a, 1, o.startStopProhibitReasonList);
                    cv(a, 2, o.startStopRestartReasonList);
                    cv(a, 3, o.startStopRestartProhibitReasonList);
                }
                VALID[G_SSVIEW] = valid;
                SEQ[G_SSVIEW]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarEco ATTR 8: (state, validFlag), STARTSTOPSTATE_*. */
    static void onSs(int st, int valid) {
        try {
            synchronized (VAL) {
                NUM[N_SS] = st;
                VALID[G_SS] = valid;
                SEQ[G_SS]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarAuxHeaterCooler ATTR 1. */
    static void onAuxView(AuxHeaterCoolerViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_AUXVIEW];
                if (o == null) {
                    none(a);
                    NUM[N_AUX_TIMER] = -1;
                } else {
                    cv(a, 0, o.auxHeaterCoolerState);
                    cv(a, 1, o.auxHeaterCoolerOnOff);
                    cv(a, 2, o.auxHeaterCoolerRemainingTime);
                    cv(a, 3, o.auxHeaterCoolerRunningTime);
                    cv(a, 4, o.auxHeaterCoolerMode);
                    cv(a, 5, o.auxHeaterCoolerDefaultStartMode);
                    cv(a, 6, o.auxHeaterCoolerEngineHeater);
                    cv(a, 7, o.auxHeaterCoolerTimerStatus);
                    cv(a, 8, o.auxHeaterCoolerTimer1);
                    cv(a, 9, o.auxHeaterCoolerTimer2);
                    cv(a, 10, o.auxHeaterCoolerTimer3);
                    cv(a, 11, o.auxHeaterSetFactoryDefault);
                    cv(a, 12, o.auxHeaterCoolerErrorReason);
                    cv(a, 13, o.auxHeaterCoolerCurrentHeaterState);
                    NUM[N_AUX_TIMER] = o.auxHeaterCoolerTimerMode;
                }
                VALID[G_AUXVIEW] = valid;
                SEQ[G_AUXVIEW]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** DSICarKombi ATTR 4: only the five fields of VIEW_IDX[G_BCVIEW]. */
    static void onBcView(BCViewOptions o, int valid) {
        try {
            synchronized (VAL) {
                int[] a = VIEW[G_BCVIEW];
                if (o == null) {
                    none(a);
                } else {
                    cv(a, 0, o.currentConsumption1);
                    cv(a, 1, o.oilTemperature);
                    cv(a, 2, o.outsideTemperature);
                    cv(a, 3, o.oilTemperatureValue);
                    cv(a, 4, o.coolantTemperature);
                }
                VALID[G_BCVIEW] = valid;
                SEQ[G_BCVIEW]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** asyncException of service s: counted; the worker logs it and releases that service. */
    static void onAsync(int s, int code, String msg) {
        try {
            synchronized (VAL) {
                ASYNC_CODE[s] = code;
                ASYNC_N[s]++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    // ------------------------------------------------------------------ OSGi tracker callbacks

    private static boolean isService(int i, Object o) {
        switch (i) {
            case S_VS:
                return o instanceof DSICarVehicleStates;
            case S_ECO:
                return o instanceof DSICarEco;
            case S_AUX:
                return o instanceof DSICarAuxHeaterCooler;
            case S_KOMBI:
                return o instanceof DSICarKombi;
            default:
                return false;
        }
    }

    public Object addingService(ServiceReference ref) {
        try {
            Object inst = ref.getProperty(DEVICE_INSTANCE);
            if (inst instanceof Integer && ((Integer) inst).intValue() != 0) {
                return null;                // other instances: not ours
            }
            BundleContext bc = ctx;
            Object o = bc.getService(ref);
            if (!isService(idx, o)) {
                if (o != null) {
                    bc.ungetService(ref);
                }
                return null;
            }
            synchronized (SVC) {
                if (svc[idx] != null) {
                    bc.ungetService(ref);
                    return null;
                }
                svc[idx] = (DSIBase) o;
            }
            HaCarUi.kick();
            return o;
        } catch (Throwable t) {
            return null;
        }
    }

    public void modifiedService(ServiceReference ref, Object service) {
    }

    public void removedService(ServiceReference ref, Object service) {
        try {
            synchronized (SVC) {
                if (service == svc[idx]) {
                    svc[idx] = null;
                    svcLost[idx]++;
                }
            }
            BundleContext bc = ctx;
            if (bc != null) {
                bc.ungetService(ref);
            }
        } catch (Throwable ignored) {
            // the framework's thread
        }
    }

    // ------------------------------------------------------------------ worker thread

    private static DSIListener newListener(int i) {
        switch (i) {
            case S_VS:
                return new HaVsListener();
            case S_ECO:
                return new HaEcoListener();
            case S_AUX:
                return new HaAuxListener();
            default:
                return new HaKombiListener();
        }
    }

    /**
     * One round (worker thread). want = subscribe now (extra on, daemon enabled, ignition on);
     * why = the reason when not ("ignition off", "ignition unknown", "daemon disabled", "daemon
     * status missing"). Then the values into /tmp/hamib_extra (at most every 5 s, only on change).
     */
    static void step(boolean want, String reason, long now, IFrameworkAccess fw) {
        try {
            asyncs(now);
            for (int i = 0; i < SERVICES; i++) {
                int lost;
                synchronized (SVC) {
                    lost = svcLost[i];
                }
                if (lost != seenLost[i]) {
                    seenLost[i] = lost;
                    if (i == S_VS) {
                        engSubscribed = false;  // the engine window went with the service
                    }
                    if (subscribed[i]) {
                        subscribed[i] = false;  // the service went away, with its subscriptions
                        HaLog.w(new StringBuffer(80).append("extra: ").append(SHORT[i])
                                .append(" service removed, waiting for it again").toString());
                    }
                }
            }
            engineWait = 0L;
            if (!want) {
                if (cycleOn || anyTracker()) {
                    releaseAll(reason);
                }
                cycleOn = false;
                engRunning = -2;            // not sampled while paused: the key is left out
                state = "paused";
                why = reason;
                consume(now);
                return;
            }
            if (!cycleOn) {
                cycleOn = true;             // a new ignition cycle: errors counted again
                for (int i = 0; i < SERVICES; i++) {
                    asyncStreak[i] = 0;
                    gaveUp[i] = false;
                    retryAt[i] = Long.MIN_VALUE;
                }
                engRunning = -2;            // the engine: first window of this cycle at once
                engMisses = 0;
                engNextAt = Long.MIN_VALUE;
                engViewLogged = "";
            }
            state = "on";
            why = "";
            BundleContext bc = fw == null ? null : fw.getBundleCxt();
            if (bc == null) {
                if (errors++ == 0) {
                    HaLog.w("extra: no bundle context");
                }
            } else {
                ctx = bc;
                for (int i = 0; i < SERVICES; i++) {
                    service(i, now, bc);
                }
                if (HaCarUi.engineOn) {
                    engine(now);
                }
            }
            consume(now);
        } catch (Throwable t) {
            if (errors++ % 60 == 0) {
                HaLog.w("extra: error: ", t);
            }
        }
    }

    /** Worker: one service: open its tracker, subscribe when it is there. Never throws. */
    private static void service(int i, long now, BundleContext bc) {
        try {
            if (gaveUp[i]) {
                svcState[i] = "gave_up";
                return;
            }
            if (retryAt[i] != Long.MIN_VALUE && now < retryAt[i]) {
                svcState[i] = "retry";
                return;
            }
            retryAt[i] = Long.MIN_VALUE;
            if (trackers[i] == null) {
                if (listeners[i] == null) {
                    listeners[i] = newListener(i);
                }
                openedAt[i] = now;
                trackers[i] = new ServiceTracker(bc, DSI_NAMES[i], new HaExtra(i));
                trackers[i].open();         // addingService runs here for a registered service
                HaLog.w(new StringBuffer(80).append("extra: tracker open, ").append(SHORT[i]).append(" (main instance)")
                        .toString());
            }
            DSIBase s;
            synchronized (SVC) {
                s = svc[i];
            }
            if (s == null) {
                boolean late = now - openedAt[i] >= MISSING_MS;
                svcState[i] = late ? "not_registered" : "waiting";
                if (late && !missingLogged[i]) {
                    missingLogged[i] = true;
                    HaLog.w(new StringBuffer(120).append("extra: ").append(SHORT[i])
                            .append(" not registered after 30 s (not started by us), waiting").toString());
                }
            } else if (!subscribed[i]) {
                s.setNotification(ATTRS[i], listeners[i]);
                subscribed[i] = true;
                subscribes++;
                svcState[i] = "subscribed";
                HaLog.w(new StringBuffer(80).append("extra subscribed: ").append(SHORT[i]).append(' ')
                        .append(ATTR_TEXT[i]).append(", main instance").toString());
            } else {
                svcState[i] = "subscribed";
            }
        } catch (Throwable t) {
            HaLog.w(new StringBuffer(80).append("extra: ").append(SHORT[i]).append(" error, releasing it (retry in 60 s): ")
                    .toString(), t);
            release(i);
            retryAt[i] = now + RETRY_MS;
            svcState[i] = "retry";
        }
    }

    /**
     * Worker, 0.9 engine sampler, one round (extra subscriptions on, HaCarUi.engineOn): close a
     * window that is due and evaluate it, or open the next one when the period has passed. Sets
     * engineWait (when to look again). Never throws.
     */
    private static void engine(long now) {
        try {
            DSIBase s;
            synchronized (SVC) {
                s = svc[S_VS];
            }
            if (s == null || !subscribed[S_VS] || listeners[S_VS] == null) {
                engSubscribed = false;      // no service: no window (it went with the service)
                return;
            }
            int seq, rpm, valid, viewSeq, view;
            synchronized (VAL) {
                seq = engSeq;
                rpm = engRpm;
                valid = engValid;
                viewSeq = SEQ[G_HIGHVIEW];
                view = VIEW[G_HIGHVIEW][2 * ENGINE_VIEW_PAIR];
            }
            if (engSubscribed) {
                int n = seq - engSeqAtOpen;
                long open = now - engOpenedAt;
                if (open >= 0L && open < ENGINE_WINDOW_MAX_MS && (n <= 0 || open < ENGINE_WINDOW_MS)) {
                    engineWait = (n <= 0 ? ENGINE_WINDOW_MAX_MS : ENGINE_WINDOW_MS) - open;
                    return;                 // the window stays open a little longer
                }
                engClose(s);
                engEvaluate(n, rpm, valid, open);
                engNextAt = engOpenedAt + enginePeriodMs;
                engineWait = engNextAt - now;
                return;
            }
            // closed: the view option decides whether there is anything to sample
            String vs = viewSeq == 0 ? "" : view == 2 ? "2" : String.valueOf(view);
            if (!vs.equals(engViewLogged)) {
                engViewLogged = vs;
                if (vs.length() > 0 && view != 2) {
                    HaLog.w(new StringBuffer(96).append("engine: view option engineSpeed ").append(view)
                            .append(view == 0 ? " (not existing)" : " (not accessible)").append(", not sampled")
                            .toString());
                }
            }
            if (viewSeq == 0) {
                return;                     // ATTR 12 not here yet (it comes with the subscription)
            }
            if (view != 2) {
                engRunning = view == 0 ? -1 : engRunning == -2 ? -2 : -1;
                return;
            }
            if (engNextAt != Long.MIN_VALUE && now < engNextAt) {
                engineWait = engNextAt - now;
                return;
            }
            s.setNotification(ENGINE_ATTRS, listeners[S_VS]);
            engSubscribed = true;
            engOpenedAt = now;
            engSeqAtOpen = seq;
            engWindows++;
            engineWait = ENGINE_WINDOW_MS;
        } catch (Throwable t) {
            if (errors++ % 60 == 0) {
                HaLog.w("engine: error: ", t);
            }
            engSubscribed = false;
            engNextAt = now + enginePeriodMs;
        }
    }

    /** Worker: clearNotification of the engine window (ATTR 14 only). Never throws. */
    private static void engClose(DSIBase s) {
        engSubscribed = false;
        try {
            if (s != null && listeners[S_VS] != null) {
                s.clearNotification(ENGINE_ATTRS, listeners[S_VS]);
            }
        } catch (Throwable ignored) {
            // the service may be gone; the window is closed for us anyway
        }
    }

    /** Worker: the result of one window: n updates, the last engineSpeed and validity. */
    private static void engEvaluate(int n, int rpm, int valid, long open) {
        if (n > 0) {
            engUpdates += n;
            engStatN++;
            engStatSum += n;
            if (n > engStatMax) {
                engStatMax = n;
            }
        }
        if (engWindows == 1 || engStatN >= ENGINE_STATS_EVERY) {
            HaLog.w(new StringBuffer(128).append("engine: window ").append(engWindows).append(": ").append(n)
                    .append(" updates in ").append(open).append(" ms, engineSpeed ").append(rpm).append(", valid ")
                    .append(valid).append("; last ").append(engStatN).append(" windows: ").append(engStatSum)
                    .append(" updates, max ").append(engStatMax).toString());
            engStatN = 0;
            engStatSum = 0;
            engStatMax = 0;
        }
        int prev = engRunning;
        int next;
        if (n > 0 && valid == 1 && rpm >= 0) {
            engMisses = 0;
            engSamples++;
            next = rpm >= ENGINE_ON_RPM ? 1 : rpm <= ENGINE_OFF_RPM ? 0 : prev == 1 ? 1 : 0;
        } else {
            engMisses++;
            next = engMisses >= ENGINE_MISSES ? -1 : prev;
        }
        engRunning = next;
        if (next != prev && next != -2) {
            HaLog.w(new StringBuffer(96).append("engine: ").append(next == 1 ? "running" : next == 0 ? "stopped"
                    : "unknown").append(" (engineSpeed ").append(rpm).append(", valid ").append(valid).append(", ")
                    .append(n).append(" updates in ").append(open).append(" ms)").toString());
        }
    }

    /** Worker: an asyncException of a service releases it; the 3rd in a cycle stops it until the next. */
    private static void asyncs(long now) {
        for (int i = 0; i < SERVICES; i++) {
            int n, code;
            synchronized (VAL) {
                n = ASYNC_N[i];
                code = ASYNC_CODE[i];
            }
            if (n == asyncSeen[i]) {
                continue;
            }
            asyncSeen[i] = n;
            if (trackers[i] == null) {
                continue;
            }
            release(i);
            asyncStreak[i]++;
            boolean stop = asyncStreak[i] >= ASYNC_MAX;
            gaveUp[i] = stop;
            retryAt[i] = stop ? Long.MIN_VALUE : now + RETRY_MS;
            svcState[i] = stop ? "gave_up" : "retry";
            HaLog.w(new StringBuffer(120).append("extra: ").append(SHORT[i]).append(" DSI asyncException code ").append(code)
                    .append(stop ? ", released, no retry until the next ignition cycle" : ", released (retry in 60 s)")
                    .toString());
        }
    }

    private static boolean anyTracker() {
        for (int i = 0; i < SERVICES; i++) {
            if (trackers[i] != null) {
                return true;
            }
        }
        return false;
    }

    /** Worker: clearNotification + close (-> removedService -> ungetService). Never throws. */
    private static boolean release(int i) {
        DSIBase s;
        synchronized (SVC) {
            s = svc[i];
        }
        boolean was = subscribed[i];
        if (i == S_VS && engSubscribed) {
            engClose(s);                    // an open engine window first (its own attribute)
        }
        try {
            if (was && s != null && listeners[i] != null) {
                s.clearNotification(ATTRS[i], listeners[i]);
            }
        } catch (Throwable ignored) {
            // released anyway below
        }
        subscribed[i] = false;
        try {
            if (trackers[i] != null) {
                trackers[i].close();
            }
        } catch (Throwable ignored) {
            // nothing more to do
        }
        trackers[i] = null;
        synchronized (SVC) {
            svc[i] = null;
        }
        return was;
    }

    /** Worker: every service released, one log line with what was done and the update counts. */
    static void releaseAll(String reason) {
        StringBuffer sb = new StringBuffer(256).append("extra released (").append(reason).append("): ");
        for (int i = 0; i < SERVICES; i++) {
            boolean had = trackers[i] != null;
            boolean was = release(i);
            svcState[i] = "released";
            sb.append(i == 0 ? "" : ", ").append(SHORT[i]).append(was ? " clearNotification + ungetService"
                    : had ? " tracker closed" : " -");
        }
        releases++;
        sb.append("; updates");
        synchronized (VAL) {
            for (int g = 0; g < GROUPS; g++) {
                sb.append(' ').append(GNAME[g]).append(' ').append(SEQ[g]);
            }
        }
        if (HaCarUi.engineOn) {
            sb.append("; engine windows ").append(engWindows).append(", with a value ").append(engSamples);
        }
        HaLog.w(sb.toString());
    }

    /**
     * Worker: the newest values into the group texts (first value and view changes logged), the
     * file at most every WRITE_MS when anything but ts and the counters changed.
     */
    private static void consume(long now) {
        int[] seq = new int[GROUPS];
        int[] valid = new int[GROUPS];
        int[][] view = new int[GROUPS][];
        int[] num = new int[NUMS];
        float[] flo = new float[3];
        synchronized (VAL) {
            System.arraycopy(SEQ, 0, seq, 0, GROUPS);
            System.arraycopy(VALID, 0, valid, 0, GROUPS);
            for (int g = 0; g < GROUPS; g++) {
                if (VIEW[g] != null) {
                    view[g] = new int[VIEW[g].length];
                    System.arraycopy(VIEW[g], 0, view[g], 0, VIEW[g].length);
                }
            }
            System.arraycopy(NUM, 0, num, 0, NUMS);
            System.arraycopy(FLO, 0, flo, 0, 3);
        }
        for (int g = 0; g < GROUPS; g++) {
            if (seq[g] == seenSeq[g]) {
                continue;
            }
            seenSeq[g] = seq[g];
            gCount[g] = seq[g];
            String text = groupText(g, valid[g], view[g], num, flo);
            gText[g] = text;
            logGroup(g, text, seq[g]);
        }
        String cmp = body(false);
        if (cmp.equals(writtenCmp)) {
            return;
        }
        // 0.9: a change of engine_running is written at once (automations), the rest at most every 5 s
        if (lastWrite != Long.MIN_VALUE && now >= lastWrite && now - lastWrite < WRITE_MS && engRunning == engWritten) {
            return;
        }
        int engNow = engRunning;
        StringBuffer file = new StringBuffer(cmp.length() + 256).append("ts=").append(HaCarUi.uptimeMs(now)).append('\n')
                .append(body(true));
        boolean ok = HamibFiles.writeAtomic(extraPath, file.toString());
        lastWrite = now;
        if (ok) {
            writtenCmp = cmp;
            engWritten = engNow;
            writes++;
            if (writes == 1 || writes % 60 == 0) {
                HaLog.w(new StringBuffer(96).append("extra: written (").append(writes).append("), ").append(file.length())
                        .append(" bytes, state ").append(state).toString());
            }
        } else {
            writeFails++;
            if (writeFails == 1 || writeFails % 60 == 0) {
                HaLog.w("extra: NOT written: ", extraPath);
            }
        }
    }

    /** First value of each group, and every change of a view group (at most VIEW_LOG_MAX lines). */
    private static void logGroup(int g, String text, int n) {
        String one = text.replace('\n', ' ').trim();
        if (gLogged[g] == null) {
            gLogged[g] = text;
            HaLog.w(new StringBuffer(one.length() + 48).append("extra first ").append(GNAME[g]).append(" (update ").append(n)
                    .append("): ").append(one).toString());
            return;
        }
        if (GVIEWS[g] == 0 || text.equals(gLogged[g])) {
            return;
        }
        gLogged[g] = text;
        viewLogs++;
        if (viewLogs < VIEW_LOG_MAX) {
            HaLog.w(new StringBuffer(one.length() + 48).append("extra view changed ").append(GNAME[g]).append(" (update ")
                    .append(n).append("): ").append(one).toString());
        } else if (viewLogs == VIEW_LOG_MAX) {
            HaLog.w("extra: more view changes, not logged any more");
        }
    }

    /** The values of one group, one key=value per line (no counter). Worker only. */
    static String groupText(int g, int valid, int[] view, int[] num, float[] flo) {
        StringBuffer sb = new StringBuffer(256).append(GNAME[g]).append("_valid=").append(valid).append('\n');
        if (GVIEWS[g] > 0) {
            String[] keys = VIEW_KEYS[g];
            int[] at = VIEW_IDX[g];
            for (int k = 0; k < keys.length; k++) {
                sb.append(keys[k]).append('=').append(view[2 * at[k]]).append('\n').append(keys[k]).append("_reason=")
                        .append(view[2 * at[k] + 1]).append('\n');
            }
            if (g == G_AUXVIEW) {
                sb.append("aux_timer_mode=").append(num[N_AUX_TIMER]).append('\n');
            }
            sb.append(GNAME[g]).append("_all=").append(HamibFiles.viewPairs(view)).append('\n');
        } else if (g == G_SCR) {
            sb.append("scr_range=").append(num[N_SCR_RANGE]).append("\nscr_range_unit=").append(num[N_SCR_RANGE_UNIT])
                    .append("\nscr_level=").append(num[N_SCR_LEVEL]).append("\nscr_refill_min=")
                    .append(HamibFiles.floatText(flo[0])).append("\nscr_refill_max=").append(HamibFiles.floatText(flo[1]))
                    .append("\nscr_tank_volume=").append(HamibFiles.floatText(flo[2])).append("\nscr_volume_unit=")
                    .append(num[N_SCR_VOL_UNIT]).append("\nscr_status=").append(num[N_SCR_STATUS]).append('\n');
        } else if (g == G_BCME) {
            sb.append("bcme_consumption=").append(num[N_BCME]).append("\nbcme_consumption_max=").append(num[N_BCME_MAX])
                    .append("\nbcme_consumption_unit=").append(num[N_BCME_UNIT]).append('\n');
        } else if (g == G_SS) {
            sb.append("startstop_state=").append(num[N_SS]).append('\n');
        }
        return sb.toString();
    }

    /** The file without ts: state, services, groups; withCounts adds "<group>_n=" (not compared). */
    private static String body(boolean withCounts) {
        StringBuffer sb = new StringBuffer(2048).append("extra_state=").append(state).append('\n');
        if (why.length() > 0) {
            sb.append("extra_why=").append(why.replace(' ', '_')).append('\n');
        }
        int[] async = new int[SERVICES];
        synchronized (VAL) {
            System.arraycopy(ASYNC_N, 0, async, 0, SERVICES);
        }
        for (int i = 0; i < SERVICES; i++) {
            sb.append("svc_").append(SVC_KEY[i]).append('=').append(svcState[i]).append('\n');
            sb.append("svc_").append(SVC_KEY[i]).append("_async=").append(async[i]).append('\n');
        }
        for (int g = 0; g < GROUPS; g++) {
            if (withCounts) {
                sb.append(GNAME[g]).append("_n=").append(gCount[g]).append('\n');
            }
            if (gText[g] != null) {
                sb.append(gText[g]);
            }
        }
        if (HaCarUi.engineOn) {
            // 0.9: windows opened, windows with a valid value, ATTR 14 updates (counters, not compared)
            if (withCounts) {
                sb.append("engine_windows=").append(engWindows).append("\nengine_n=").append(engSamples)
                        .append("\nengine_updates=").append(engUpdates).append('\n');
            }
            if (engRunning != -2) {
                sb.append("engine_running=").append(engRunning).append('\n');
            }
        }
        return sb.toString();
    }

    /** Test hook: the internal state of the last round. */
    static String state() {
        return state;
    }

    /** Test hook: the state of service i ("subscribed", "waiting", ...). */
    static String serviceState(int i) {
        return svcState[i];
    }
}
