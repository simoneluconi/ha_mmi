/*
 * hamib HMI module: the files shared with the hamib daemon.
 *
 *   settings.conf  /mnt/ota/app/hamib/settings.conf  key=value, re-read by the daemon within ~1 s
 *                  when its mtime/size/inode change; this class changes only the boolean keys
 *                  FLAG_KEYS (enabled, send_location, show_popups, tunnel_allowed) and keeps
 *                  every other line as it is; written atomically (temp file in the SAME directory,
 *                  then rename), as "hamib enable|disable" does (ha_mmi/daemon README, "Settings,
 *                  status, messages"; src/conf.c settings_write_key). The daemon reads the values
 *                  with atoi(v) != 0, default 1, and so does enabledValue() here.
 *   status         /tmp/hamib_status                 key=value per line, rewritten by the daemon
 *                  (state, last_push_ok, uptime, tunnel, ignition, last_error, version...).
 *   messages.log   /mnt/ota/app/hamib/messages.log   "<uptime_s> <id> <text>" per HA message,
 *                  newest last, UTF-8; only its last 8 KB are read (readTail).
 *   hmi.conf       /mnt/ota/app/hamib/hmi.conf       this module's own switches (mode, target,
 *                  row_style; 0.6: popups=off, gps=off; 0.7: cursor=off; 0.8: extra=off;
 *                  0.9: engine=off, engine_period; 1.0: host).
 *   location       /tmp/hamib_location               0.6: the car position for the daemon, one
 *                  line (locationLine), written by HaGps on our worker thread.
 *   extra          /tmp/hamib_extra                  0.8: values of the extra DSI subscriptions,
 *                  key=value per line, written by HaExtra on our worker thread.
 *
 * On the unit /tmp is /dev/shmem, where rename() fails: nothing here renames in /tmp, and a
 * temp file is always created next to its target.
 *
 * Pure Java at the unit's level (J9 Foundation 1.1, about J2SE 1.4): no generics, no autoboxing,
 * no StringBuilder, no String.format, no enhanced for. Runs on any desktop JDK for the offline
 * tests (test/HamibFilesTest.java). No stock HMI class is used here.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.Hashtable;
import java.util.Vector;

public final class HamibFiles {
    public static final String SETTINGS = "/mnt/ota/app/hamib/settings.conf";
    public static final String STATUS = "/tmp/hamib_status";
    public static final String HMI_CONF = "/mnt/ota/app/hamib/hmi.conf";
    /**
     * Any of these files present: the module does nothing (stock Car HMI). The SD/USB mount
     * points are the unit's own (lsd.sh screenshot.dirs, the pack's flags search list).
     */
    public static final String[] OFF_FILES = new String[] {
        "/mnt/ota/app/hamib/hmi_off", "/fs/sda0/hamib_hmi_off", "/fs/sda1/hamib_hmi_off",
        "/fs/sdb0/hamib_hmi_off", "/fs/sdb1/hamib_hmi_off", "/fs/usb0/hamib_hmi_off",
        "/fs/usb1/hamib_hmi_off"
    };
    /*
     * Firmware guard: this jar was built and audited against the K3346 lsd.jxe only
     * (MHI2_ER_AUG22 K3346, /ifs/lsd.jxe of 58131096 bytes, the size lsd.sh's normal path
     * loads). Any other size, or no file, = stock Car HMI. A new firmware needs a new build
     * and a new linkage audit (hmi_module/tools/linkage_audit.py).
     */
    public static final String LSD_JXE = "/ifs/lsd.jxe";
    public static final long LSD_JXE_SIZE = 58131096L;

    public static final int MODE_OFF = 0, MODE_PROBE = 1, MODE_ON = 2;
    /*
     * Default target of mode=on: the Car menu list "Servizio e controllo" / "Service & checking"
     * (screen 600003, CARSERVICEMAIN; probe log of 2026-12-22). Its stock rows are MER entries
     * (internal id = CarEvoMenuEntryIDsGenerated.CAR_SERVICE_MAIN_*) hidden through screen
     * conditions; our row has no MER id and no condition, so that logic does not reach it.
     */
    public static final int DEFAULT_TARGET_SCREEN = 600003;
    private static final int MAX_FILE = 16384;

    /* hmi.conf row_style: how the "Home Assistant" row of mode=on looks. */
    public static final int ROW_CHECKBOX = 0, ROW_SUBMENU = 1;

    /* messages.log of the daemon: "<uptime_s> <id> <text>" per line, newest last, UTF-8, up to
     * 50 lines of up to ~2 KB (ha_mmi/daemon/src/car.c messages_append). Only its tail is read. */
    public static final String MESSAGES = "/mnt/ota/app/hamib/messages.log";
    public static final int MESSAGES_TAIL = 8192;

    /*
     * 0.6: the car position for the daemon, one line (locationLine), written by the HMI module
     * at most every 5 s and only when it changed; deleted when send_location=0. /tmp is
     * /dev/shmem on the unit: the temp file + rename of writeAtomic falls back to an in-place
     * rewrite there, so the daemon must ignore an empty or incomplete line (no final '\n').
     */
    public static final String LOCATION = "/tmp/hamib_location";
    /*
     * 0.8: the values of the extra DSI subscriptions (HaExtra), one key=value per line, for the
     * daemon; written like LOCATION (at most every 5 s, only on change, atomic where rename works,
     * in place on /dev/shmem): the daemon must ignore a file without a final '\n'.
     */
    public static final String EXTRA = "/tmp/hamib_extra";
    /* PosPosition.latitude/longitude unit: 2^32 per 360 degrees (NavigationUtilities.wgs84ToDegree) */
    public static final long WGS84_FULL_CIRCLE = 4294967296L;

    /*
     * The boolean keys of settings.conf the daemon reads (ha_mmi/daemon/src/conf.c
     * settings_parse: atoi(v) != 0, default 1 for all four; interval_s is a number, not shown).
     * Index 0 is "enabled", the 0.3 checkbox.
     */
    public static final String[] FLAG_KEYS = new String[] {"enabled", "send_location", "show_popups", "tunnel_allowed"};

    private HamibFiles() {
    }

    /** True when an off file exists (unit or SD/USB at boot). Never throws. */
    public static boolean offSwitch(String[] files) {
        return firstExisting(files) != null;
    }

    /** The first of files that exists, or null. Never throws. */
    public static String firstExisting(String[] files) {
        for (int i = 0; files != null && i < files.length; i++) {
            try {
                if (new File(files[i]).exists()) {
                    return files[i];
                }
            } catch (Throwable ignored) {
                // a missing mount must not count as "off" nor stop the HMI
            }
        }
        return null;
    }

    /** Size in bytes of a regular file, or -1 (missing, not a file, unreadable). Never throws. */
    public static long fileSize(String path) {
        try {
            File f = new File(path);
            return f.isFile() ? f.length() : -1L;
        } catch (Throwable t) {
            return -1L;
        }
    }

    /**
     * The mode of the HMI hook, decided in this order (the first that applies wins):
     *   1. firmware guard: jxe is not exactly jxeSize bytes (or missing)  -> MODE_OFF
     *   2. an off file exists (hmi_off on the unit, hamib_hmi_off on SD/USB) -> MODE_OFF
     *   3. "mode=off" in the hmi.conf text                                -> MODE_OFF
     *   4. "mode=on"                                                      -> MODE_ON
     *   5. anything else (no file, no key, "probe", a typo)               -> MODE_PROBE
     * The reason, for the log, is appended to why (may be null). Never throws: any error = off.
     */
    public static int decideMode(String jxe, long jxeSize, String[] offFiles, String confText, StringBuffer why) {
        StringBuffer w = why != null ? why : new StringBuffer();
        try {
            long size = fileSize(jxe);
            if (size != jxeSize) {
                w.append("off (firmware guard: ").append(jxe).append(' ').append(size)
                        .append(" bytes, built for ").append(jxeSize).append(')');
                return MODE_OFF;
            }
            String off = firstExisting(offFiles);
            if (off != null) {
                w.append("off (off file ").append(off).append(')');
                return MODE_OFF;
            }
            String m = (String) parse(confText).get("mode");
            if ("off".equals(m)) {
                w.append("off (hmi.conf)");
                return MODE_OFF;
            }
            if ("on".equals(m)) {
                w.append("on (hmi.conf)");
                return MODE_ON;
            }
            if ("probe".equals(m)) {
                w.append("probe (hmi.conf)");
            } else {
                w.append("probe (default, hmi.conf mode=").append(m == null ? "none" : m).append(')');
            }
            return MODE_PROBE;
        } catch (Throwable t) {
            w.append("off (error deciding the mode)");
            return MODE_OFF;
        }
    }

    /** The whole file as text, or null (missing, unreadable, larger than 16 KB). */
    public static String readText(String path) {
        InputStream in = null;
        try {
            File f = new File(path);
            if (!f.isFile() || f.length() > MAX_FILE) {
                return null;
            }
            in = new FileInputStream(f);
            byte[] buf = new byte[(int) f.length()];
            int off = 0;
            while (off < buf.length) {
                int n = in.read(buf, off, buf.length - off);
                if (n < 0) {
                    break;
                }
                off += n;
            }
            return new String(buf, 0, off, "ISO-8859-1");
        } catch (Throwable t) {
            return null;
        } finally {
            close(in);
        }
    }

    /** key=value lines into a table; "#" comments and blank lines skipped; null text = empty. */
    public static Hashtable parse(String text) {
        Hashtable kv = new Hashtable();
        if (text == null) {
            return kv;
        }
        Vector lines = lines(text);
        for (int i = 0; i < lines.size(); i++) {
            String l = ((String) lines.elementAt(i)).trim();
            if (l.length() == 0 || l.charAt(0) == '#') {
                continue;
            }
            int eq = l.indexOf('=');
            if (eq <= 0) {
                continue;
            }
            kv.put(l.substring(0, eq).trim(), l.substring(eq + 1).trim());
        }
        return kv;
    }

    /**
     * Targets of mode=on from the hmi.conf text: {screen id, drawer id}, -1 = none.
     *   no target key            -> {600003, -1}   (DEFAULT_TARGET_SCREEN)
     *   only target_drawer=<id>  -> {-1, id}       (the options-drawer fallback)
     *   target_screen=<id>       -> {id, target_drawer or -1}; "-1" or not a number = no screen
     */
    public static int[] targets(String confText) {
        Hashtable kv = parse(confText);
        String s = (String) kv.get("target_screen");
        int drawer = (int) toLong((String) kv.get("target_drawer"), -1);
        if (drawer < 0) {
            drawer = -1;
        }
        int screen;
        if (s == null) {
            screen = drawer >= 0 ? -1 : DEFAULT_TARGET_SCREEN;
        } else {
            screen = (int) toLong(s, -1);
            if (screen < 0) {
                screen = -1;
            }
        }
        return new int[] {screen, drawer};
    }

    /**
     * hmi.conf "row_style": "checkbox" = the 0.3 checkbox row with the status as its Infoline;
     * anything else (no key, "submenu", a typo) = the submenu row (ROW_SUBMENU).
     */
    public static int rowStyle(String confText) {
        return "checkbox".equals(parse(confText).get("row_style")) ? ROW_CHECKBOX : ROW_SUBMENU;
    }

    /*
     * 1.0: hmi.conf "host", the stock screen that hosts the "Home Assistant" page of
     * row_style=submenu (HaCarUi: event, state and screen of each host):
     *   auxheat  the parking-heater timer 2 page (screen 600140); the default, also for "auto",
     *            no key or an unknown value
     *   adblue   the AdBlue page (screen 600068), the host of 0.4 .. 0.9
     */
    public static final int HOST_AUXHEAT = 0, HOST_ADBLUE = 1;
    public static final String[] HOST_NAMES = new String[] {"auxheat", "adblue"};

    public static int host(String confText) {
        return "adblue".equals(parse(confText).get("host")) ? HOST_ADBLUE : HOST_AUXHEAT;
    }

    /**
     * Why host(confText) chose its host, for the start line: "auto" (no key, "auto"), "hmi.conf"
     * ("auxheat", "adblue") or "auto, hmi.conf host=<value> unknown".
     */
    public static String hostWhy(String confText) {
        String v = (String) parse(confText).get("host");
        if (v == null || "auto".equals(v)) {
            return "auto";
        }
        for (int i = 0; i < HOST_NAMES.length; i++) {
            if (HOST_NAMES[i].equals(v)) {
                return "hmi.conf";
            }
        }
        return new StringBuffer(64).append("auto, hmi.conf host=").append(v.length() > 24 ? v.substring(0, 24) : v)
                .append(" unknown").toString();
    }

    /**
     * Feature switches of hmi.conf: "popups=off" / "gps=off" (0.6), "cursor=off" (0.7), "extra=off" (0.8) (nothing
     * of it runs, no file of it is touched); anything else (no key, "on", a typo) = on.
     */
    public static boolean featureOn(String confText, String key) {
        return !"off".equals(parse(confText).get(key));
    }

    /* 0.9 engine sampler: hmi.conf "engine_period" in seconds */
    public static final int ENGINE_PERIOD_DEFAULT_S = 4;
    public static final int ENGINE_PERIOD_MIN_S = 2;
    public static final int ENGINE_PERIOD_MAX_S = 60;

    /**
     * hmi.conf "engine_period=<s>" (0.9): seconds between two engine windows, 2..60; no key, not a
     * whole number or out of range = ENGINE_PERIOD_DEFAULT_S.
     */
    public static int enginePeriodS(String confText) {
        long s = toLong((String) parse(confText).get("engine_period"), -1);
        return s >= ENGINE_PERIOD_MIN_S && s <= ENGINE_PERIOD_MAX_S ? (int) s : ENGINE_PERIOD_DEFAULT_S;
    }

    /**
     * A 0/1 key of /tmp/hamib_status as the daemon writes it ("%d"): 1, 0, or dflt when the key
     * is missing or not a number.
     */
    public static int statusFlag(Hashtable st, String key, int dflt) {
        String v = st == null ? null : (String) st.get(key);
        if (v == null) {
            return dflt;
        }
        long n = toLong(v, -1);
        return n < 0 ? dflt : n != 0 ? 1 : 0;
    }

    /** settings.conf "enabled": missing file or key = 1 (the daemon's default). */
    public static boolean readEnabled(String settingsPath) {
        return enabledValue((String) parse(readText(settingsPath)).get("enabled"));
    }

    /**
     * The FLAG_KEYS of settings.conf as the daemon reads them (missing file or key = 1), or null
     * when the file exists but cannot be read (then nothing is synced).
     */
    public static boolean[] readFlags(String settingsPath) {
        String text = readText(settingsPath);
        if (text == null && new File(settingsPath).exists()) {
            return null;
        }
        Hashtable kv = parse(text);
        boolean[] out = new boolean[FLAG_KEYS.length];
        for (int i = 0; i < FLAG_KEYS.length; i++) {
            out[i] = enabledValue((String) kv.get(FLAG_KEYS[i]));
        }
        return out;
    }

    /**
     * Sets key=0|1 for every keys[i] with values[i] >= 0, in ONE atomic write, keeping the other
     * lines and their order (withKey). Returns false on any error (the old file is unchanged).
     */
    public static boolean writeKeys(String settingsPath, String[] keys, int[] values) {
        String text = readText(settingsPath);
        if (text == null && new File(settingsPath).exists()) {
            return false;               // unreadable or too large: never replace it blindly
        }
        boolean any = false;
        for (int i = 0; i < keys.length; i++) {
            if (values[i] >= 0) {
                text = withKey(text, keys[i], values[i] != 0 ? "1" : "0");
                any = true;
            }
        }
        return any && writeAtomic(settingsPath, text);
    }

    /** The daemon's reading of "enabled=<v>": null (no key) = on, else atoi(v) != 0. */
    public static boolean enabledValue(String v) {
        if (v == null) {
            return true;
        }
        String t = v.trim();
        int i = 0;
        if (i < t.length() && (t.charAt(i) == '+' || t.charAt(i) == '-')) {
            i++;
        }
        for (; i < t.length(); i++) {
            char c = t.charAt(i);
            if (c < '0' || c > '9') {
                break;
            }
            if (c != '0') {
                return true;
            }
        }
        return false;
    }

    /** The temp file used for an atomic write of path: same directory, never /tmp. */
    public static String tempPath(String path) {
        return new StringBuffer(path).append(".hmi.tmp").toString();
    }

    /**
     * Sets "enabled=0|1" in settings.conf, keeping the other lines and their order. Adds the line
     * if missing; creates the file if missing. Atomic: <path>.hmi.tmp in the same directory, then
     * rename. Returns false on any error (the old file is then unchanged).
     */
    public static boolean writeEnabled(String settingsPath, boolean on) {
        return writeKeys(settingsPath, new String[] {"enabled"}, new int[] {on ? 1 : 0});
    }

    /** text with key=value set (first matching line replaced, the rest kept); pure, for tests. */
    public static String withKey(String text, String key, String value) {
        StringBuffer out = new StringBuffer(256);
        boolean done = false;
        if (text != null) {
            Vector lines = lines(text);
            for (int i = 0; i < lines.size(); i++) {
                String l = (String) lines.elementAt(i);
                String t = l.trim();
                int eq = t.indexOf('=');
                if (!done && eq > 0 && t.charAt(0) != '#' && t.substring(0, eq).trim().equals(key)) {
                    out.append(key).append('=').append(value).append('\n');
                    done = true;
                } else {
                    out.append(l).append('\n');
                }
            }
        }
        if (!done) {
            out.append(key).append('=').append(value).append('\n');
        }
        return out.toString();
    }

    public static boolean writeAtomic(String path, String text) {
        File dst = new File(path);
        File tmp = new File(tempPath(path));
        try {
            File dir = dst.getParentFile();
            if (dir == null || !dir.isDirectory() || dst.isDirectory()) {
                return false;
            }
            byte[] data = text.getBytes("ISO-8859-1");
            if (!writeFile(tmp, data)) {
                tmp.delete();
                return false;
            }
            if (tmp.renameTo(dst)) {
                return true;            // POSIX rename on the same file system: atomic replace
            }
            // rename refused (a file system without rename(), like /dev/shmem): write the target in
            // place, as the daemon does. The old file is never deleted first.
            boolean ok = writeFile(dst, data);
            tmp.delete();
            return ok;
        } catch (Throwable t) {
            tmp.delete();
            return false;
        }
    }

    private static boolean writeFile(File f, byte[] data) {
        FileOutputStream out = null;
        try {
            out = new FileOutputStream(f);
            out.write(data);
            out.flush();
            try {
                out.getFD().sync();
            } catch (Throwable ignored) {
                // sync is best effort
            }
            out.close();
            out = null;
            return true;
        } catch (Throwable t) {
            close(out);
            return false;
        }
    }

    /** Seconds since path was last written, or 0 when unknown or not plausible (clock set later). */
    public static long ageSeconds(String path) {
        try {
            long m = new File(path).lastModified();
            long now = System.currentTimeMillis();
            if (m <= 0L || now < m) {
                return 0L;
            }
            long s = (now - m) / 1000L;
            return s > 86400L ? 0L : s;
        } catch (Throwable t) {
            return 0L;
        }
    }

    /** True for the HMI language indexes of English (I18NTarget.LANGUAGE_INDEX_ENGLISH_*). */
    public static boolean isEnglishLanguage(int index) {
        return index == 1 || index == 8 || index == 9 || index == 13 || index == 15 || index == 17
                || index == 25;
    }

    /**
     * One short status line for the HMI from /tmp/hamib_status, Italian or English, e.g.
     * "Online, ultimo invio 45 s fa" / "Online, last push 45 s ago" / "Disattivato".
     * sinceWrite = seconds since the daemon wrote the file (ageSeconds): the daemon rewrites it
     * only when something changes, so its "uptime" is the time of the write, not of the read.
     */
    public static String statusLine(Hashtable st, boolean statusFileFound, boolean en, long sinceWrite) {
        if (!statusFileFound) {
            return en ? "Daemon not running" : "Daemon non in esecuzione";
        }
        String state = (String) st.get("state");
        if (state == null) {
            state = "?";
        }
        String text;
        if (state.equals("ok")) {
            text = "Online";
        } else if (state.equals("offline")) {
            text = en ? "Offline (network)" : "Offline (rete)";
        } else if (state.equals("disabled")) {
            return en ? "Disabled" : "Disattivato";
        } else if (state.equals("auth_error")) {
            text = en ? "Access error (token)" : "Errore di accesso (token)";
        } else if (state.equals("error")) {
            text = en ? "Error" : "Errore";
        } else {
            text = state;
        }
        StringBuffer sb = new StringBuffer(64).append(text);
        long last = toLong((String) st.get("last_push_ok"), -1);
        long now = toLong((String) st.get("uptime"), -1);
        if (last > 0 && now >= last) {
            long a = now - last + (sinceWrite > 0 ? sinceWrite : 0);
            if (en) {
                sb.append(", last push ").append(age(a)).append(" ago");
            } else {
                sb.append(", ultimo invio ").append(age(a)).append(" fa");
            }
        } else if (last == 0) {
            sb.append(en ? ", no push yet" : ", nessun invio");
        }
        if ("0".equals(st.get("ignition"))) {
            sb.append(en ? ", ignition off" : ", quadro spento");
        }
        String tunnel = (String) st.get("tunnel");
        if ("up".equals(tunnel)) {
            sb.append(en ? ", SSH tunnel open" : ", tunnel SSH aperto");
        } else if ("connecting".equals(tunnel)) {
            sb.append(en ? ", SSH tunnel opening" : ", tunnel SSH in apertura");
        }
        String err = (String) st.get("last_error");
        if (!state.equals("ok") && err != null && err.length() > 0) {
            sb.append(": ").append(err.length() > 60 ? err.substring(0, 60) : err);
        }
        return sb.toString();
    }

    /** Number of status rows of the submenu (statusRows). */
    public static final int STATUS_ROWS = 6;

    /**
     * The read-only status rows of the submenu, from /tmp/hamib_status (keys of the daemon's
     * status_write, ha_mmi/daemon/src/main.c): state (+ error text), last push age, connection,
     * ignition, SSH tunnel, versions. sinceWrite as in statusLine. menuVersion = this jar's.
     */
    public static String[] statusRows(Hashtable st, boolean statusFileFound, boolean en, long sinceWrite,
            String menuVersion) {
        String[] r = new String[STATUS_ROWS];
        StringBuffer sb = new StringBuffer(64).append(en ? "State: " : "Stato: ");
        if (!statusFileFound) {
            r[0] = sb.append(en ? "daemon not running" : "demone non in esecuzione").toString();
            r[1] = en ? "Last push: -" : "Ultimo invio: -";
            r[2] = en ? "Connection: -" : "Connessione: -";
            r[3] = en ? "Ignition: -" : "Quadro: -";
            r[4] = en ? "SSH tunnel: -" : "Tunnel SSH: -";
            r[5] = new StringBuffer(48).append(en ? "Version: daemon -, menu " : "Versione: demone -, menu ")
                    .append(menuVersion).toString();
            return r;
        }
        String state = (String) st.get("state");
        if (state == null) {
            state = "?";
        }
        if (state.equals("ok")) {
            sb.append("Online");
        } else if (state.equals("offline")) {
            sb.append(en ? "offline (network)" : "offline (rete)");
        } else if (state.equals("disabled")) {
            sb.append(en ? "disabled" : "disattivato");
        } else if (state.equals("auth_error")) {
            sb.append(en ? "access error (token)" : "errore di accesso (token)");
        } else if (state.equals("error")) {
            sb.append(en ? "error" : "errore");
        } else {
            sb.append(state);
        }
        String err = (String) st.get("last_error");
        if (!state.equals("ok") && !state.equals("disabled") && err != null && err.length() > 0) {
            sb.append(": ").append(err.length() > 60 ? err.substring(0, 60) : err);
        }
        r[0] = sb.toString();

        sb = new StringBuffer(48).append(en ? "Last push: " : "Ultimo invio: ");
        long last = toLong((String) st.get("last_push_ok"), -1);
        long now = toLong((String) st.get("uptime"), -1);
        if (last > 0 && now >= last) {
            long a = now - last + (sinceWrite > 0 ? sinceWrite : 0);
            sb.append(age(a)).append(en ? " ago" : " fa");
        } else if (last == 0) {
            sb.append(en ? "none yet" : "nessuno");
        } else {
            sb.append('-');
        }
        r[1] = sb.toString();

        sb = new StringBuffer(64).append(en ? "Connection: " : "Connessione: ");
        String conn = (String) st.get("connection");
        String dsi = (String) st.get("dsi_connected");
        if (conn == null && dsi == null) {
            sb.append('-');
        } else {
            sb.append("HA ").append("kept".equals(conn) ? (en ? "open" : "aperta") : (en ? "closed" : "chiusa"));
            sb.append(en ? ", car data " : ", dati auto ");
            sb.append("1".equals(dsi) ? (en ? "connected" : "collegati") : (en ? "not connected" : "non collegati"));
            if ("1".equals(st.get("parked"))) {
                sb.append(en ? ", parked" : ", in pausa");
            }
        }
        r[2] = sb.toString();

        sb = new StringBuffer(40).append(en ? "Ignition: " : "Quadro: ");
        String ign = (String) st.get("ignition");
        if (ign == null) {
            sb.append('-');
        } else if ("0".equals(st.get("ignition_known"))) {
            sb.append(en ? "not known yet" : "non ancora noto");
        } else {
            sb.append("1".equals(ign) ? (en ? "on" : "acceso") : (en ? "off" : "spento"));
        }
        r[3] = sb.toString();

        sb = new StringBuffer(48).append(en ? "SSH tunnel: " : "Tunnel SSH: ");
        String tunnel = (String) st.get("tunnel");
        if (tunnel == null) {
            sb.append('-');
        } else if (tunnel.equals("up")) {
            sb.append(en ? "open" : "aperto");
        } else if (tunnel.equals("connecting")) {
            sb.append(en ? "opening" : "in apertura");
        } else {
            sb.append(en ? "closed" : "chiuso");
        }
        if ("0".equals(st.get("tunnel_allowed"))) {
            sb.append(en ? " (not allowed)" : " (non consentito)");
        }
        r[4] = sb.toString();

        String ver = (String) st.get("version");
        r[5] = new StringBuffer(48).append(en ? "Version: daemon " : "Versione: demone ")
                .append(ver == null || ver.length() == 0 ? "-" : ver).append(", menu ").append(menuVersion).toString();
        return r;
    }

    /**
     * The newest max messages of the daemon's messages.log, newest first, one string per row:
     * "Messaggio, 5 min fa: <text>" (age only when the status file's uptime says the message is
     * from this boot), "" for an empty row (the page hides it), "Messaggi: nessuno" when there
     * are none.
     * text = the file's tail decoded as UTF-8; partialFirst = the tail starts inside a line (that
     * line is dropped). nowUptime < 0 = unknown.
     */
    public static String[] messageRows(String text, boolean partialFirst, long nowUptime, boolean en, int max) {
        String[] out = new String[max];
        int n = 0;
        if (text != null) {
            Vector lines = lines(text);
            int first = partialFirst ? 1 : 0;
            for (int i = lines.size() - 1; i >= first && n < max; i--) {
                String l = ((String) lines.elementAt(i)).trim();
                if (l.length() == 0) {
                    continue;
                }
                out[n++] = messageRow(l, nowUptime, en);
            }
        }
        if (n == 0) {
            out[n++] = en ? "Messages: none" : "Messaggi: nessuno";
        }
        for (; n < max; n++) {
            out[n] = "";
        }
        return out;
    }

    /** One messages.log line "<uptime_s> <id> <text>" as a row; a malformed line is shown whole. */
    static String messageRow(String line, long nowUptime, boolean en) {
        long up = -1;
        String text = line;
        int s1 = line.indexOf(' ');
        int s2 = s1 > 0 ? line.indexOf(' ', s1 + 1) : -1;
        if (s1 > 0 && s2 > s1) {
            long u = toLong(line.substring(0, s1), -1);
            if (u >= 0) {
                up = u;
                text = line.substring(s2 + 1).trim();
            }
        }
        StringBuffer sb = new StringBuffer(text.length() + 32).append(en ? "Message" : "Messaggio");
        if (up >= 0 && nowUptime >= up) {
            sb.append(", ").append(age(nowUptime - up)).append(en ? " ago" : " fa");
        }
        return sb.append(": ").append(clean(text, 160)).toString();
    }

    /** text with control characters as spaces, cut at max chars + "..." (never half an emoji). */
    static String clean(String text, int max) {
        StringBuffer t = new StringBuffer(text.length() < max ? text.length() : max + 3);
        for (int i = 0; i < text.length() && t.length() < max; i++) {
            char c = text.charAt(i);
            t.append(c < ' ' ? ' ' : c);
        }
        if (text.length() > max) {
            char last = t.charAt(t.length() - 1);
            if (last >= '\uD800' && last <= '\uDBFF') {
                t.setLength(t.length() - 1);        // no half of an emoji
            }
            t.append("...");
        }
        return t.toString();
    }

    /** The id of a messages.log line "<uptime_s> <id> <text>"; a malformed line is its own id. */
    public static String messageId(String line) {
        String l = line.trim();
        int s1 = l.indexOf(' ');
        int s2 = s1 > 0 ? l.indexOf(' ', s1 + 1) : -1;
        if (s1 > 0 && s2 > s1 && toLong(l.substring(0, s1), -1) >= 0) {
            return l.substring(s1 + 1, s2);
        }
        return l;
    }

    /** Popup width: one popup shows at most this many characters of a message (plain text). */
    public static final int POPUP_CHARS = 200;

    /**
     * The popup text of a messages.log line: "HA: <text>", plus " (+N)" when N more
     * messages arrived with it (extra > 0). Control characters as spaces, at most POPUP_CHARS
     * characters of the message.
     */
    public static String popupText(String line, int extra) {
        String l = line.trim();
        int s1 = l.indexOf(' ');
        int s2 = s1 > 0 ? l.indexOf(' ', s1 + 1) : -1;
        String text = s1 > 0 && s2 > s1 && toLong(l.substring(0, s1), -1) >= 0 ? l.substring(s2 + 1).trim() : l;
        StringBuffer sb = new StringBuffer(text.length() + 32).append("HA: ").append(clean(text, POPUP_CHARS));
        if (extra > 0) {
            sb.append(" (+").append(extra).append(')');
        }
        return sb.toString();
    }

    /** The non-empty lines of a messages.log tail (the first one dropped when partialFirst). */
    public static Vector messageLines(String text, boolean partialFirst) {
        Vector out = new Vector();
        if (text == null) {
            return out;
        }
        Vector all = lines(text);
        for (int i = partialFirst ? 1 : 0; i < all.size(); i++) {
            String l = ((String) all.elementAt(i)).trim();
            if (l.length() > 0) {
                out.addElement(l);
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ location (0.6)

    /**
     * Micro-degrees of a PosPosition latitude/longitude int, rounded half away from zero.
     * Unit [V, javap -c of the K3346 lsd.jxe]: de.audi.atip.interapp.NavigationUtilities.
     * wgs84ToDegree(int) = d + m/60 + s/3600 with d = v / 11930464, m = (v % 11930464) / 198841,
     * s = (v % 198841) / 3314.0, i.e. 11930464 = 2^32 / 360 per degree; the stock tablet export
     * (NaviASIProvider$NaviTabletServiceListener.updateCarPosition) and the "current position"
     * row (Vehicle.refreshPosPosition -> GeoMetric) feed PosPosition.latitude/longitude to it.
     * Here exactly v * 360 / 2^32 (the stock DMS steps differ by < 0.00001 degrees).
     */
    public static long microDegrees(int raw) {
        long a = raw < 0 ? -(long) raw : (long) raw;
        long u = (a * 360000000L + WGS84_FULL_CIRCLE / 2) / WGS84_FULL_CIRCLE;
        return raw < 0 ? -u : u;
    }

    /** v / 10^decimals as text with exactly that many decimals ("-0.000123", "45.5"). */
    public static String fixed(long v, int decimals) {
        long p = 1;
        for (int i = 0; i < decimals; i++) {
            p *= 10;
        }
        long a = v < 0 ? -v : v;
        StringBuffer sb = new StringBuffer(24);
        if (v < 0) {
            sb.append('-');
        }
        sb.append(a / p);
        if (decimals > 0) {
            String f = String.valueOf(a % p + p);       // leading 1 keeps the zeros
            sb.append('.').append(f.substring(1));
        }
        return sb.toString();
    }

    /** True when a position has a usable fix: valid flag 1 and not 0/0 (stock Vehicle.getVehicleLocation). */
    public static boolean hasFix(int rawLat, int rawLon, int validFlag) {
        return validFlag == 1 && (rawLat != 0 || rawLon != 0);
    }

    /**
     * The /tmp/hamib_location values without ts, so two positions can be compared: the spec part
     *   lat=45.464211 lon=9.190298 alt=122 speed=52.3 heading=270 state=3
     * a TAB, then "fix=1 raw_lat=<int> raw_lon=<int> raw_speed=<int> rel=<int> hdop=<x.x>" for
     * checking the scales in the car (locationLine puts ts= between the two parts).
     * Units [V unless noted, javap -c]: lat/lon degrees (microDegrees);
     * speed km/h from PosPosition.speed in cm/s (NaviTabletServiceListener.convertFromcmsToms:
     * speed / 100 = m/s), one decimal, -1 when the raw value is negative or 65535; heading =
     * directionAngle in degrees, -1 when 65535 (MekkaCompassUpdater treats 65535 as invalid);
     * alt = PosPosition.height in metres [I: Util.formatHeight sets a Distance of height / 1000
     * km]; state = PosPosition.state as received (meaning not decoded; the stock code passes it
     * to the cluster as GPS info state).
     */
    public static String locationBody(int rawLat, int rawLon, int height, int speed, int dir, int state,
            int rel, long hdopTenths) {
        StringBuffer sb = new StringBuffer(160).append("lat=").append(fixed(microDegrees(rawLat), 6))
                .append(" lon=").append(fixed(microDegrees(rawLon), 6)).append(" alt=").append(height).append(" speed=");
        if (speed < 0 || speed == 65535) {
            sb.append("-1");
        } else {
            sb.append(fixed(((long) speed * 36L + 50L) / 100L, 1));     // cm/s * 0.036 = km/h
        }
        sb.append(" heading=").append(dir < 0 || dir == 65535 ? -1 : dir % 360).append(" state=").append(state)
                .append("\tfix=1 raw_lat=").append(rawLat).append(" raw_lon=").append(rawLon).append(" raw_speed=")
                .append(speed).append(" rel=").append(rel).append(" hdop=").append(fixed(hdopTenths, 1));
        return sb.toString();
    }

    /**
     * The file line: "<spec part> ts=<module uptime ms> <check part>\n", i.e.
     *   lat=.. lon=.. alt=.. speed=.. heading=.. state=.. ts=.. fix=1 raw_lat=.. raw_lon=.. raw_speed=.. rel=.. hdop=..
     */
    public static String locationLine(String body, long ts) {
        int tab = body.indexOf('\t');
        String core = tab < 0 ? body : body.substring(0, tab);
        StringBuffer sb = new StringBuffer(body.length() + 24).append(core).append(" ts=").append(ts);
        if (tab >= 0) {
            sb.append(' ').append(body.substring(tab + 1));
        }
        return sb.append('\n').toString();
    }

    /**
     * 0.8: CarViewOption pairs as stored by HaExtra (a[2i] = state, a[2i + 1] = reason) as text
     * "state/reason,state/reason,..." in field order, e.g. "2/0,0/5". Empty for no array.
     */
    public static String viewPairs(int[] a) {
        StringBuffer sb = new StringBuffer(a == null ? 0 : a.length * 3);
        for (int i = 0; a != null && i + 1 < a.length; i += 2) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(a[i]).append('/').append(a[i + 1]);
        }
        return sb.toString();
    }

    /**
     * 0.8: a DSI float with two decimals ("12.00", "-1.50"), rounded half away from zero, without
     * Float.toString (its text differs between class libraries); "nan" for NaN or |f| >= 1e9.
     */
    public static String floatText(float f) {
        if (f != f || f >= 1.0e9f || f <= -1.0e9f) {
            return "nan";
        }
        double d = (double) f * 100.0d;
        long v = (long) (d < 0.0d ? d - 0.5d : d + 0.5d);
        return fixed(v, 2);
    }

    /**
     * Removes path; if it cannot be removed, empties it (rewrites it with 0 bytes). Returns true
     * when the file is gone or empty afterwards. Never throws.
     */
    public static boolean removeOrEmpty(String path) {
        try {
            File f = new File(path);
            if (!f.exists() || f.delete()) {
                return true;
            }
            return writeFile(f, new byte[0]);
        } catch (Throwable t) {
            return false;
        }
    }

    /**
     * The last maxBytes of a file as text (UTF-8), or null when missing / unreadable.
     * partial[0] is set to true when the read started inside the file (first line incomplete).
     * Reads at most maxBytes, whatever the file size.
     */
    public static String readTail(String path, int maxBytes, boolean[] partial) {
        InputStream in = null;
        try {
            File f = new File(path);
            if (!f.isFile()) {
                return null;
            }
            long len = f.length();
            long skip = len > maxBytes ? len - maxBytes : 0L;
            in = new FileInputStream(f);
            long done = 0;
            while (done < skip) {
                long k = in.skip(skip - done);
                if (k <= 0) {
                    return null;
                }
                done += k;
            }
            byte[] buf = new byte[(int) (len - skip)];
            int off = 0;
            while (off < buf.length) {
                int n = in.read(buf, off, buf.length - off);
                if (n < 0) {
                    break;
                }
                off += n;
            }
            if (partial != null && partial.length > 0) {
                partial[0] = skip > 0;
            }
            return utf8(buf, off);
        } catch (Throwable t) {
            return null;
        } finally {
            close(in);
        }
    }

    /** UTF-8 text of buf[0..len); ISO-8859-1 if the unit's library refuses UTF-8. */
    static String utf8(byte[] buf, int len) {
        try {
            return new String(buf, 0, len, "UTF-8");
        } catch (Throwable t) {
            try {
                return new String(buf, 0, len, "ISO-8859-1");
            } catch (Throwable t2) {
                return "";
            }
        }
    }

    /* No "+" on strings anywhere in this module: a modern javac turns it into StringBuilder
     * or invokedynamic, which the unit's class library / J9 do not have. */
    static String age(long s) {
        StringBuffer sb = new StringBuffer(12);
        if (s < 90) {
            return sb.append(s).append(" s").toString();
        }
        if (s < 5400) {
            return sb.append(s / 60).append(" min").toString();
        }
        return sb.append(s / 3600).append(" h").toString();
    }

    static long toLong(String s, long dflt) {
        if (s == null) {
            return dflt;
        }
        try {
            return Long.parseLong(s.trim());
        } catch (NumberFormatException e) {
            return dflt;
        }
    }

    static Vector lines(String text) {
        Vector v = new Vector();
        int start = 0;
        for (int i = 0; i < text.length(); i++) {
            if (text.charAt(i) == '\n') {
                int end = i > start && text.charAt(i - 1) == '\r' ? i - 1 : i;
                v.addElement(text.substring(start, end));
                start = i + 1;
            }
        }
        if (start < text.length()) {
            v.addElement(text.substring(start));
        }
        return v;
    }

    static void close(Object c) {
        try {
            if (c instanceof InputStream) {
                ((InputStream) c).close();
            } else if (c instanceof FileOutputStream) {
                ((FileOutputStream) c).close();
            }
        } catch (IOException ignored) {
            // nothing to do
        }
    }
}
