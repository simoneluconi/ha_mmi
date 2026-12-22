/*
 * Offline test of the real de.audi.tghu.car.hmi.Activator (with local.hamib.hmi.*) against the
 * K3346 stubs: which model bank and screen factory the Activator ends up with, and what it logs,
 * for each switch. One scenario per JVM (HaCarUi decides its mode once per VM), run by check.sh
 * in a throw-away container where /ifs/lsd.jxe, /mnt/ota/app/hamib/... and /fs/sda0/... can be
 * created. References no local.hamib class, so it also runs with HaCarUi*.class deleted (the
 * "any Throwable -> stock" case). Desktop JDK only; string "+" is fine here.
 *
 *   java -Dhamib.hmi.log=<file> ActivatorSwitchTest <stock|ours> <stock|ours> <log text or "">
 *        (expected bank, expected factory, text the log must contain; "" = log must be empty)
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
import java.io.File;
import java.io.FileInputStream;

import de.audi.atip.activator.AbstractHMIActivator;
import de.audi.tghu.car.hmi.Activator;
import de.audi.tghu.car.hmi.evohigh.CarConditionBank;

public class ActivatorSwitchTest {
    static int fails = 0, checks = 0;

    static void ok(String what, boolean cond, String detail) {
        checks++;
        if (!cond) {
            fails++;
            System.out.println("FAIL " + what + ": " + detail);
        }
    }

    static String kind(Object o, String stockName) {
        if (o == null) {
            return "null";
        }
        String n = o.getClass().getName();
        return n.equals(stockName) ? "stock" : n.startsWith("local.hamib.hmi.") ? "ours" : n;
    }

    static String read(String path) throws Exception {
        File f = new File(path);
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
        if (a.length != 3) {
            System.out.println("usage: ActivatorSwitchTest <bank stock|ours> <factory stock|ours> <log text>");
            System.exit(2);
        }
        Activator act = new Activator();
        String bank = kind(AbstractHMIActivator.testLastBank, "de.audi.atip.model.CarModelBank");
        CarConditionBank cb = (CarConditionBank) act.getConditionBank();
        String factory = kind(cb.testFactory, "de.audi.tghu.car.hmi.evohigh.CarScreenFactory");
        String log = read(System.getProperty("hamib.hmi.log", "/tmp/hamib_hmi.log"));
        ok("bank", bank.equals(a[0]), "want " + a[0] + " got " + bank);
        ok("factory", factory.equals(a[1]), "want " + a[1] + " got " + factory);
        ok("factory cached", act.getConditionBank() == cb, "getConditionBank not cached");
        ok("log", a[2].length() == 0 ? log.length() == 0 : log.indexOf(a[2]) >= 0,
                "want [" + a[2] + "] in log [" + log.trim() + "]");
        System.out.println("switch [" + (a[2].length() == 0 ? "no log" : a[2]) + "] -> bank " + bank + ", factory "
                + factory + ": " + checks + " checks, " + fails + " failed");
        System.exit(fails == 0 ? 0 : 1);
    }
}
