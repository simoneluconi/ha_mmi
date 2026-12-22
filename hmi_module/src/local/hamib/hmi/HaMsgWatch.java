/*
 * hamib HMI module (0.6): which lines of messages.log are NEW, and when a popup may show.
 * Pure Java, no stock class (tested by test/HamibFilesTest.java); used by HaCarUi's worker thread
 * only, never by the HMI thread. One watch per VM (static state; reset() for the tests).
 *
 *   baseline  the first readable state of the file (or "no file") is the baseline: the lines that
 *             already exist when the module starts NEVER make a popup. If the file exists but
 *             cannot be read, there is no baseline yet and nothing is new (tried again next round).
 *   new       a line is new when it comes after the newest line already seen, found by message id
 *             (the second field, a Home Assistant UUID; the daemon keeps at most 50 lines and
 *             trims the oldest, so the newest seen line stays in the file). If that id is gone
 *             (file replaced, or more than the 8 KB tail arrived in one round) every line of the
 *             tail counts as new; they still make ONE popup (newest + "(+N)").
 *   gate      at most one popup per MIN_GAP_MS (5 s): messages arriving meanwhile wait and are
 *             shown together as the newest one + " (+N)". When popups are not allowed at that
 *             moment (show_popups=0, ignition off) the waiting messages are dropped, not kept
 *             for later.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.util.Vector;

final class HaMsgWatch {
    static final long MIN_GAP_MS = 5000L;

    private static boolean baseline;            // the baseline was taken
    private static String lastId;               // id of the newest line seen (null = none)
    private static int pending;                 // new messages not shown yet
    private static String pendingLine;          // the newest of them
    private static long lastShown = Long.MIN_VALUE;
    /* the last decision, for the log line of the caller */
    static String skippedId;
    static int skippedCount;
    static String takenId;                      // id of the newest message of the last popup text
    static int takenCount;                      // messages in it (1 + N)

    private HaMsgWatch() {
    }

    /** Back to "module just started" (offline tests). */
    static void reset() {
        baseline = false;
        lastId = null;
        pending = 0;
        pendingLine = null;
        lastShown = Long.MIN_VALUE;
        skippedId = null;
        skippedCount = 0;
        takenId = null;
        takenCount = 0;
    }

    static boolean hasBaseline() {
        return baseline;
    }

    static int pending() {
        return pending;
    }

    static String pendingId() {
        return pendingLine == null ? null : HamibFiles.messageId(pendingLine);
    }

    /**
     * Feeds the current tail of messages.log. exists = the file is there; tail = its text or null
     * when it could not be read. Returns how many lines are new (0 for the baseline).
     */
    static int update(boolean exists, String tail, boolean partialFirst) {
        if (exists && tail == null) {
            return 0;                   // unreadable now: no baseline, nothing new
        }
        Vector lines = HamibFiles.messageLines(exists ? tail : null, partialFirst);
        int n = lines.size();
        String newest = n > 0 ? HamibFiles.messageId((String) lines.elementAt(n - 1)) : null;
        if (!baseline) {
            baseline = true;
            lastId = newest;
            return 0;
        }
        int from = 0;
        if (lastId != null) {
            for (int i = n - 1; i >= 0; i--) {
                if (lastId.equals(HamibFiles.messageId((String) lines.elementAt(i)))) {
                    from = i + 1;
                    break;
                }
            }
        }
        int fresh = n - from;
        if (fresh <= 0) {
            if (n == 0) {
                lastId = null;          // file emptied or removed: everything after is new
            }
            return 0;
        }
        pending += fresh;
        pendingLine = (String) lines.elementAt(n - 1);
        lastId = newest;
        return fresh;
    }

    /**
     * The popup text to show now, or null. allowed = popups may show at this moment; when not,
     * the waiting messages are dropped (skippedId / skippedCount say which). Rate limit: null
     * while the last popup is less than MIN_GAP_MS old (the messages keep waiting).
     */
    static String take(long now, boolean allowed) {
        skippedId = null;
        skippedCount = 0;
        if (pending == 0) {
            return null;
        }
        if (!allowed) {
            skippedId = pendingId();
            skippedCount = pending;
            pending = 0;
            pendingLine = null;
            return null;
        }
        if (gateWait(now) > 0L) {
            return null;
        }
        String text = HamibFiles.popupText(pendingLine, pending - 1);
        takenId = pendingId();
        takenCount = pending;
        lastShown = now;
        pending = 0;
        pendingLine = null;
        return text;
    }

    /** Milliseconds until the gate opens again (0 = open; a clock that went back opens it). */
    static long gateWait(long now) {
        if (lastShown == Long.MIN_VALUE || now < lastShown) {
            return 0L;
        }
        long w = MIN_GAP_MS - (now - lastShown);
        return w > 0L ? w : 0L;
    }
}
