/*
 * hamib HMI module: a small log in RAM (/tmp/hamib_hmi.log, at most 64 KB). Never
 * throws: a failing log must not reach the HMI thread. Bytes are ISO-8859-1 (one byte per
 * char), so stock texts with accents show as Latin-1 in the file, not UTF-8.
 *
 * Two ways of writing:
 *   direct    (probe mode, and before the worker exists): the caller's thread writes the line;
 *   deferred  (mode=on, HaCarUi sets it): the line goes into a small queue in memory (at most
 *             64 lines, the rest counted as dropped) and HaCarUi's worker thread writes it. So in
 *             mode=on no file is touched on the HMI thread.
 * Rotation: over 64 KB the file is renamed to .1; /tmp on the unit is /dev/shmem, which has no
 * rename(), so when the rename fails the file is started again from empty instead.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package local.hamib.hmi;

import java.io.File;
import java.io.FileOutputStream;
import java.util.Vector;

final class HaLog {
    static final String PATH = System.getProperty("hamib.hmi.log", "/tmp/hamib_hmi.log");
    private static final long MAX = 65536L;
    private static final int MAX_QUEUED = 64;
    private static final Object LOCK = new Object();    // the file
    private static final Object QLOCK = new Object();   // the queue (never held during I/O)
    private static Vector queue = new Vector();         // guarded by QLOCK
    private static int dropped;                         // guarded by QLOCK
    static volatile boolean deferred;

    private HaLog() {
    }

    static void w(String a) {
        w(a, null);
    }

    static void w(String a, Object b) {
        try {
            StringBuffer sb = new StringBuffer(96).append(System.currentTimeMillis()).append(' ').append(a);
            if (b != null) {
                sb.append(String.valueOf(b));
            }
            sb.append('\n');
            if (deferred) {
                synchronized (QLOCK) {
                    if (queue.size() < MAX_QUEUED) {
                        queue.addElement(sb.toString());
                    } else {
                        dropped++;
                    }
                }
                HaCarUi.kick();
                return;
            }
            write(sb.toString());
        } catch (Throwable ignored) {
            // never into the HMI
        }
    }

    /** Writes the queued lines (deferred mode); called by the worker thread only. */
    static void flush() {
        try {
            Vector batch;
            int d;
            synchronized (QLOCK) {
                if (queue.size() == 0 && dropped == 0) {
                    return;
                }
                batch = queue;
                queue = new Vector();
                d = dropped;
                dropped = 0;
            }
            StringBuffer sb = new StringBuffer(512);
            for (int i = 0; i < batch.size(); i++) {
                sb.append((String) batch.elementAt(i));
            }
            if (d > 0) {
                sb.append(System.currentTimeMillis()).append(" log: ").append(d).append(" lines dropped\n");
            }
            write(sb.toString());
        } catch (Throwable ignored) {
            // never into the HMI
        }
    }

    private static void write(String text) {
        try {
            synchronized (LOCK) {
                File f = new File(PATH);
                boolean append = true;
                if (f.length() > MAX) {
                    File old = new File(new StringBuffer(PATH).append(".1").toString());
                    old.delete();
                    if (!f.renameTo(old)) {
                        append = false;         // no rename() on /dev/shmem: start again
                    }
                }
                FileOutputStream out = new FileOutputStream(PATH, append);
                try {
                    out.write(text.getBytes("ISO-8859-1"));
                } finally {
                    out.close();
                }
            }
        } catch (Throwable ignored) {
            // never into the HMI
        }
    }
}
