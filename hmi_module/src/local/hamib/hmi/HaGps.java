/*
 * hamib HMI module (0.6): the car position for Home Assistant, without the Navi map.
 *
 * Subscription (stock pattern, javap -c of the K3346 lsd.jxe):
 *   - de.audi.app.settings.AbstractSettingsActivator tracks "org.dsi.ifc.navigation.DSINavigation"
 *     with org.osgi.util.tracker.ServiceTracker, and in addingService calls
 *     DSINavigation.setNotification(97, listener) (DSIBase.setNotification(int, DSIListener));
 *     in removedService clearNotification(97, listener). Its listener
 *     (de.audi.app.settings.timeunitslang.dsi.NavigationListener) implements all of
 *     DSINavigationListener.
 *   - Here: ServiceTracker(BundleContext, "org.dsi.ifc.navigation.DSINavigation", this), the
 *     main instance only (DEVICE_INSTANCE Integer 0 or no property; the Navi activator's
 *     DEV_INST_DSINAV_MAIN is new Integer(0)), setNotification(28 = ATTR_SOPOSPOSITION,
 *     HaNavListener) from OUR worker thread, never from the tracker callbacks.
 *   - Release: clearNotification(28, listener), then ServiceTracker.close(), whose removedService
 *     calls BundleContext.ungetService. Done when the ignition goes off, when send_location or the
 *     daemon is turned off, on DSI asyncException and on any Throwable (then 60 s pause).
 *   - Never: startDSIService / stopDSIService, IPowerManager, setCarMenuState, any request to
 *     the navigation (we only listen).
 *
 * Threads:
 *   DSI dispatcher  HaNavListener.updateSoPosPosition -> onPosition: copies 9 numbers under a
 *                   small lock and counts; asyncException -> onAsyncException: counts. No I/O,
 *                   no log, no allocation, never throws.
 *   OSGi            addingService / removedService: keep or drop the service object (+ unget).
 *   worker          step(): subscribe / release, the 5 s writer of /tmp/hamib_location, the log.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import org.dsi.ifc.navigation.DSINavigation;
import org.dsi.ifc.navigation.PosPosition;
import org.osgi.framework.BundleContext;
import org.osgi.framework.ServiceReference;
import org.osgi.util.tracker.ServiceTracker;
import org.osgi.util.tracker.ServiceTrackerCustomizer;

import de.audi.atip.base.IFrameworkAccess;

final class HaGps implements ServiceTrackerCustomizer {
    static final String DSI_NAVIGATION = "org.dsi.ifc.navigation.DSINavigation";
    static final String DEVICE_INSTANCE = "DEVICE_INSTANCE";     // DSIBase.DEVICE_INSTANCE
    static final int ATTR_SOPOSPOSITION = 28;                    // DSINavigation.ATTR_SOPOSPOSITION
    static final long WRITE_MS = 5000L;
    static final long RETRY_MS = 60000L;

    static String locationPath = HamibFiles.LOCATION;

    /* Latest position, written by the DSI thread (onPosition), read by the worker. */
    private static final Object POS = new Object();
    private static int pLat, pLon, pHeight, pSpeed, pDir, pState, pRel, pValid;
    private static long pHdop10;
    private static int pSeq;
    static volatile int asyncCount;
    static volatile int asyncLastCode;

    /* The tracked service (tracker callbacks write, the worker reads). */
    private static final Object SVC = new Object();
    private static DSINavigation svc;
    private static ServiceReference svcRef;
    private static int svcLost;
    private static BundleContext ctx;

    /* Worker only. */
    private static ServiceTracker tracker;
    private static HaNavListener listener;
    static boolean subscribed;
    private static long retryAt = Long.MIN_VALUE;
    private static boolean waitLogged;
    private static int seenSeq, seenAsync, seenLost;
    private static long lastUpdate = Long.MIN_VALUE;
    private static boolean lastFix;
    private static String latestBody;
    private static String writtenBody;
    private static long lastWrite = Long.MIN_VALUE;
    private static boolean cleared;
    private static String state = "starting";
    private static String pauseWhy = "";
    static int subscribes, releases, writes, writeFails, removes;     // test / log counters

    private HaGps() {
    }

    // ------------------------------------------------------------------ DSI thread

    /** HaNavListener.updateSoPosPosition: copy the values, nothing else. */
    static void onPosition(PosPosition p, int validFlag) {
        try {
            synchronized (POS) {
                if (p == null) {
                    pValid = 0;
                } else {
                    pLat = p.latitude;
                    pLon = p.longitude;
                    pHeight = p.height;
                    pSpeed = p.speed;
                    pDir = p.directionAngle;
                    pState = p.state;
                    pRel = p.reliability;
                    double h = p.hdop;
                    pHdop10 = h >= 0.0d && h < 1000.0d ? (long) (h * 10.0d + 0.5d) : -1L;
                    pValid = validFlag;
                }
                pSeq++;
            }
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    /** HaNavListener.asyncException: counted; the worker logs it and releases. */
    static void onAsyncException(int code, String msg, int request) {
        try {
            asyncLastCode = code;
            asyncCount = asyncCount + 1;
        } catch (Throwable ignored) {
            // never into the DSI dispatcher
        }
    }

    // ------------------------------------------------------------------ OSGi tracker callbacks

    public Object addingService(ServiceReference ref) {
        try {
            Object inst = ref.getProperty(DEVICE_INSTANCE);
            if (inst instanceof Integer && ((Integer) inst).intValue() != 0) {
                return null;                // remote instances: not ours
            }
            BundleContext bc = ctx;
            Object o = bc.getService(ref);
            if (!(o instanceof DSINavigation)) {
                if (o != null) {
                    bc.ungetService(ref);
                }
                return null;
            }
            synchronized (SVC) {
                if (svc != null) {
                    bc.ungetService(ref);
                    return null;
                }
                svc = (DSINavigation) o;
                svcRef = ref;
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
                if (service == svc) {
                    svc = null;
                    svcRef = null;
                    svcLost++;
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

    /**
     * One round. want = subscribe now (ignition on, send_location on, daemon enabled); why = the
     * reason when not; sendLocation false also removes /tmp/hamib_location (once).
     */
    static void step(boolean want, String why, boolean sendLocation, long now, IFrameworkAccess fw) {
        try {
            int a = asyncCount;
            if (a != seenAsync) {
                seenAsync = a;
                if (tracker != null) {
                    HaLog.w(new StringBuffer(64).append("gps: DSI asyncException code ").append(asyncLastCode)
                            .append(", releasing").toString());
                    release("asyncException");
                    retryAt = now + RETRY_MS;
                }
            }
            int lost;
            synchronized (SVC) {
                lost = svcLost;
            }
            if (lost != seenLost) {
                seenLost = lost;
                if (subscribed) {
                    subscribed = false;     // the service went away, with its subscriptions
                    HaLog.w("gps: DSINavigation service removed, waiting for it again");
                }
            }
            if (!want) {
                if (tracker != null) {
                    release(why);
                }
                state = sendLocation ? "paused" : "off";
                pauseWhy = why;
                if (!sendLocation && !cleared) {
                    cleared = true;
                    writtenBody = null;
                    boolean ok = HamibFiles.removeOrEmpty(locationPath);
                    removes++;
                    HaLog.w(ok ? "gps: send_location=0, location file removed" : "gps: send_location=0, location file NOT removed");
                }
                return;
            }
            if (retryAt != Long.MIN_VALUE && now < retryAt) {
                state = "retry";
                return;
            }
            retryAt = Long.MIN_VALUE;
            if (tracker == null) {
                BundleContext bc = fw == null ? null : fw.getBundleCxt();
                if (bc == null) {
                    HaLog.w("gps: no bundle context, retry in 60 s");
                    retryAt = now + RETRY_MS;
                    state = "retry";
                    return;
                }
                ctx = bc;
                listener = new HaNavListener();
                waitLogged = false;
                tracker = new ServiceTracker(bc, DSI_NAVIGATION, new HaGps());
                tracker.open();             // addingService runs here for a registered service
            }
            DSINavigation s;
            synchronized (SVC) {
                s = svc;
            }
            if (s == null) {
                state = "waiting";
                if (!waitLogged) {
                    waitLogged = true;
                    HaLog.w("gps: tracker open, waiting for the DSINavigation service (instance 0)");
                }
            } else if (!subscribed) {
                s.setNotification(ATTR_SOPOSPOSITION, listener);
                subscribed = true;
                subscribes++;
                state = "subscribed";
                HaLog.w("gps subscribed: DSINavigation ATTR 28 (SoPosPosition), main instance");
            }
            consume(now);
        } catch (Throwable t) {
            HaLog.w("gps: error, releasing (retry in 60 s): ", t);
            release("error");
            retryAt = now + RETRY_MS;
            state = "retry";
        }
    }

    /** Worker: the newest position into latestBody; the file at most every WRITE_MS when changed. */
    private static void consume(long now) {
        int seq, lat, lon, height, speed, dir, st, rel, valid;
        long hdop;
        synchronized (POS) {
            seq = pSeq;
            lat = pLat;
            lon = pLon;
            height = pHeight;
            speed = pSpeed;
            dir = pDir;
            st = pState;
            rel = pRel;
            valid = pValid;
            hdop = pHdop10;
        }
        if (seq != seenSeq) {
            seenSeq = seq;
            lastUpdate = now;
            lastFix = HamibFiles.hasFix(lat, lon, valid);
            if (lastFix) {
                latestBody = HamibFiles.locationBody(lat, lon, height, speed, dir, st, rel, hdop);
            }
        }
        String body = latestBody;
        if (body == null || body.equals(writtenBody)) {
            return;
        }
        if (lastWrite != Long.MIN_VALUE && now >= lastWrite && now - lastWrite < WRITE_MS) {
            return;
        }
        String line = HamibFiles.locationLine(body, HaCarUi.uptimeMs(now));
        boolean ok = HamibFiles.writeAtomic(locationPath, line);
        lastWrite = now;
        if (ok) {
            writtenBody = body;
            cleared = false;
            writes++;
            if (writes == 1 || writes % 60 == 0) {
                HaLog.w(new StringBuffer(200).append("gps: location written (").append(writes).append("): ")
                        .append(line.trim()).toString());
            }
        } else {
            writeFails++;
            if (writeFails == 1 || writeFails % 60 == 0) {
                HaLog.w("gps: location NOT written: ", locationPath);
            }
        }
    }

    /** Worker: clearNotification + close (-> removedService -> ungetService). Never throws. */
    static void release(String reason) {
        DSINavigation s;
        synchronized (SVC) {
            s = svc;
        }
        boolean was = subscribed;
        try {
            if (subscribed && s != null && listener != null) {
                s.clearNotification(ATTR_SOPOSPOSITION, listener);
            }
        } catch (Throwable ignored) {
            // released anyway below
        }
        subscribed = false;
        try {
            if (tracker != null) {
                tracker.close();
            }
        } catch (Throwable ignored) {
            // nothing more to do
        }
        tracker = null;
        synchronized (SVC) {
            svc = null;
            svcRef = null;
        }
        releases++;
        HaLog.w(new StringBuffer(64).append("gps released (").append(reason).append(')')
                .append(was ? ": clearNotification, ungetService, tracker closed" : ": tracker closed").toString());
    }

    /** The page's position row: "Posizione: fix, 3 s fa" ... (worker thread). */
    static String statusRow(boolean en, long now) {
        StringBuffer sb = new StringBuffer(64).append(en ? "Location: " : "Posizione: ");
        if ("off".equals(state)) {
            return sb.append(en ? "not sent (option off)" : "non inviata (opzione spenta)").toString();
        }
        if ("paused".equals(state)) {
            String w = pauseWhy;
            if ("daemon disabled".equals(w)) {
                sb.append(en ? "paused (daemon disabled)" : "in pausa (demone disattivato)");
            } else if ("daemon status missing".equals(w)) {
                sb.append(en ? "paused (daemon not running)" : "in pausa (demone non in esecuzione)");
            } else if ("ignition unknown".equals(w)) {
                sb.append(en ? "paused (ignition not known)" : "in pausa (quadro non noto)");
            } else {
                sb.append(en ? "paused (ignition off)" : "in pausa (quadro spento)");
            }
        } else if ("retry".equals(state)) {
            sb.append(en ? "error, retrying" : "errore, nuovo tentativo");
        } else if ("waiting".equals(state)) {
            sb.append(en ? "waiting for navigation" : "in attesa della navigazione");
        } else if (lastUpdate == Long.MIN_VALUE || !subscribed) {
            sb.append(en ? "no data yet" : "nessun dato ancora");
        } else {
            sb.append(lastFix ? "fix" : (en ? "no fix" : "nessun fix"));
        }
        if (lastUpdate != Long.MIN_VALUE && now >= lastUpdate) {
            sb.append(en ? ", update " : ", agg. ").append(HamibFiles.age((now - lastUpdate) / 1000L))
                    .append(en ? " ago" : " fa");
        }
        return sb.toString();
    }

    /** Test hook: the internal state of the last round. */
    static String state() {
        return state;
    }
}
