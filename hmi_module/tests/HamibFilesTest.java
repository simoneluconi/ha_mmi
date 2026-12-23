/*
 * Offline tests for local.hamib.hmi.HamibFiles (any desktop JDK). Run by check.sh.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
import java.io.File;
import java.util.Hashtable;

import local.hamib.hmi.HamibFiles;

public class HamibFilesTest {
    static int fails = 0, checks = 0;

    static void eq(String what, Object want, Object got) {
        checks++;
        if (want == null ? got != null : !want.equals(got)) {
            fails++;
            System.out.println("FAIL " + what + ": want [" + want + "] got [" + got + "]");
        }
    }

    static String targets(String conf) {
        int[] t = HamibFiles.targets(conf);
        return t[0] + " " + t[1];
    }

    static String host(String conf) {
        return HamibFiles.host(conf) + " " + HamibFiles.hostWhy(conf);
    }

    static void writeText(File f, String text) throws Exception {
        java.io.FileOutputStream o = new java.io.FileOutputStream(f);
        o.write(text.getBytes("ISO-8859-1"));
        o.close();
    }

    static String readText(File f) {
        return HamibFiles.readText(f.getPath());
    }

    static String writeUtf8(File f, String text) throws Exception {
        java.io.FileOutputStream o = new java.io.FileOutputStream(f);
        o.write(text.getBytes("UTF-8"));
        o.close();
        return f.getPath();
    }

    static String flags(boolean[] b) {
        if (b == null) {
            return "null";
        }
        StringBuffer sb = new StringBuffer();
        for (int i = 0; i < b.length; i++) {
            sb.append(i == 0 ? "" : " ").append(b[i]);
        }
        return sb.toString();
    }

    static String rows(String[] r) {
        return String.join("|", r);
    }

    public static void main(String[] a) throws Exception {
        // withKey keeps other lines and order, replaces only the first enabled= line
        eq("replace", "# c\nsend_location=0\nenabled=0\ninterval_s=30\n",
                HamibFiles.withKey("# c\nsend_location=0\nenabled=1\ninterval_s=30\n", "enabled", "0"));
        eq("append", "send_location=1\nenabled=1\n", HamibFiles.withKey("send_location=1", "enabled", "1"));
        eq("new file", "enabled=0\n", HamibFiles.withKey(null, "enabled", "0"));
        eq("crlf", "a=1\nenabled=1\n", HamibFiles.withKey("a=1\r\nenabled=0\r\n", "enabled", "1"));
        eq("comment not key", "#enabled=1\nenabled=0\n", HamibFiles.withKey("#enabled=1\n", "enabled", "0"));

        File dir = new File(System.getProperty("java.io.tmpdir"), "hamib_hmi_test");
        dir.mkdirs();
        File s = new File(dir, "settings.conf");
        s.delete();
        eq("missing = enabled", Boolean.TRUE, Boolean.valueOf(HamibFiles.readEnabled(s.getPath())));
        eq("write 0", Boolean.TRUE, Boolean.valueOf(HamibFiles.writeEnabled(s.getPath(), false)));
        eq("read 0", Boolean.FALSE, Boolean.valueOf(HamibFiles.readEnabled(s.getPath())));
        eq("write 1", Boolean.TRUE, Boolean.valueOf(HamibFiles.writeEnabled(s.getPath(), true)));
        eq("read 1", Boolean.TRUE, Boolean.valueOf(HamibFiles.readEnabled(s.getPath())));
        eq("no temp left", Boolean.FALSE, Boolean.valueOf(new File(s.getPath() + ".hmi.tmp").exists()));
        eq("no dir", Boolean.FALSE, Boolean.valueOf(HamibFiles.writeEnabled(new File(dir, "x/y.conf").getPath(), true)));

        // settings.conf toggling as the daemon reads it (atoi(v) != 0), other lines kept
        String full = "# hamib\nenabled=1\nsend_location=0\n#interval_s=30\nshow_popups=1\ntunnel_allowed=1\n";
        writeText(s, full);
        eq("toggle off: written", Boolean.TRUE, Boolean.valueOf(HamibFiles.writeEnabled(s.getPath(), false)));
        eq("toggle off: other lines kept",
                "# hamib\nenabled=0\nsend_location=0\n#interval_s=30\nshow_popups=1\ntunnel_allowed=1\n", readText(s));
        eq("toggle on: written", Boolean.TRUE, Boolean.valueOf(HamibFiles.writeEnabled(s.getPath(), true)));
        eq("toggle on: back to the original", full, readText(s));
        eq("toggle: no temp left", Boolean.FALSE, Boolean.valueOf(new File(HamibFiles.tempPath(s.getPath())).exists()));
        eq("temp in the same directory", s.getParentFile().getPath(),
                new File(HamibFiles.tempPath(s.getPath())).getParentFile().getPath());
        eq("temp of the unit's file", "/mnt/ota/app/hamib/settings.conf.hmi.tmp", HamibFiles.tempPath(HamibFiles.SETTINGS));
        eq("enabled= (empty) = off, like atoi", Boolean.FALSE, Boolean.valueOf(HamibFiles.enabledValue("")));
        eq("enabled=2 = on", Boolean.TRUE, Boolean.valueOf(HamibFiles.enabledValue("2")));
        eq("enabled=00 = off", Boolean.FALSE, Boolean.valueOf(HamibFiles.enabledValue("00")));
        eq("enabled=yes = off, like atoi", Boolean.FALSE, Boolean.valueOf(HamibFiles.enabledValue("yes")));
        eq("enabled=1 # c = on", Boolean.TRUE, Boolean.valueOf(HamibFiles.enabledValue("1 # c")));
        eq("no enabled key = on", Boolean.TRUE, Boolean.valueOf(HamibFiles.enabledValue(null)));
        writeText(s, "send_location=1\n enabled = 0 \n");
        eq("spaces around =", Boolean.FALSE, Boolean.valueOf(HamibFiles.readEnabled(s.getPath())));
        File sdir = new File(dir, "settings_as_dir");
        sdir.mkdirs();
        eq("target is a directory: refused", Boolean.FALSE, Boolean.valueOf(HamibFiles.writeEnabled(sdir.getPath(), true)));
        eq("target is a directory: still there", Boolean.TRUE, Boolean.valueOf(sdir.isDirectory()));
        eq("target is a directory: no temp left", Boolean.FALSE,
                Boolean.valueOf(new File(HamibFiles.tempPath(sdir.getPath())).exists()));
        sdir.delete();

        // hmi.conf targets of mode=on
        eq("targets: default", "600003 -1", targets("mode=on\n"));
        eq("targets: no file", "600003 -1", targets(null));
        eq("targets: drawer only", "-1 600042", targets("mode=on\ntarget_drawer=600042\n"));
        eq("targets: screen", "600032 -1", targets("mode=on\ntarget_screen=600032\n"));
        eq("targets: both", "600003 600042", targets("target_screen=600003\ntarget_drawer=600042\n"));
        eq("targets: screen off", "-1 600042", targets("target_screen=-1\ntarget_drawer=600042\n"));
        eq("targets: typo = none", "-1 -1", targets("target_screen=60000x\n"));
        eq("targets: negative drawer = none", "600003 -1", targets("target_drawer=-5\n"));

        // 1.0: hmi.conf host of the page (0 = auxheat, 1 = adblue) and the reason for the start line
        eq("host: no file = auxheat (auto)", "0 auto", host(null));
        eq("host: no key = auxheat (auto)", "0 auto", host("mode=on\nrow_style=submenu\n"));
        eq("host: auto", "0 auto", host("mode=on\nhost=auto\n"));
        eq("host: auxheat", "0 hmi.conf", host("mode=on\nhost = auxheat\n"));
        eq("host: adblue (the 0.4..0.9 host)", "1 hmi.conf", host("mode=on\nhost=adblue\n"));
        eq("host: unknown = auxheat", "0 auto, hmi.conf host=AdBlue unknown", host("host=AdBlue\n"));
        eq("host: long unknown value cut", "0 auto, hmi.conf host=abcdefghijklmnopqrstuvwx unknown",
                host("host=abcdefghijklmnopqrstuvwxyz0123\n"));
        eq("host: names", "auxheat adblue", HamibFiles.HOST_NAMES[HamibFiles.HOST_AUXHEAT] + " "
                + HamibFiles.HOST_NAMES[HamibFiles.HOST_ADBLUE]);

        // HMI language index -> English texts (I18NTarget.LANGUAGE_INDEX_*)
        eq("lang it", Boolean.FALSE, Boolean.valueOf(HamibFiles.isEnglishLanguage(4)));
        eq("lang en_GB", Boolean.TRUE, Boolean.valueOf(HamibFiles.isEnglishLanguage(1)));
        eq("lang en_US", Boolean.TRUE, Boolean.valueOf(HamibFiles.isEnglishLanguage(9)));
        eq("lang de = Italian", Boolean.FALSE, Boolean.valueOf(HamibFiles.isEnglishLanguage(0)));
        eq("lang unknown = Italian", Boolean.FALSE, Boolean.valueOf(HamibFiles.isEnglishLanguage(-1)));

        // status line from the daemon's documented format (ha_mmi/daemon/README.md)
        String st = "state=ok\nlast_push_ok=1200\nlast_error=\npending_cmds=0\nignition=1\nversion=0.3.3\n"
                + "enabled=1\nparked=0\ndsi_connected=1\nboot=3\nseq=40\nuptime=1245\ntunnel=off\n";
        Hashtable kv = HamibFiles.parse(st);
        eq("ok line", "Online, ultimo invio 45 s fa", HamibFiles.statusLine(kv, true, false, 0));
        eq("ok line en", "Online, last push 45 s ago", HamibFiles.statusLine(kv, true, true, 0));
        eq("ok line, file written 60 s ago", "Online, ultimo invio 1 min fa", HamibFiles.statusLine(kv, true, false, 60));
        eq("no file", "Daemon non in esecuzione", HamibFiles.statusLine(new Hashtable(), false, false, 0));
        eq("no file en", "Daemon not running", HamibFiles.statusLine(new Hashtable(), false, true, 0));
        eq("disabled", "Disattivato", HamibFiles.statusLine(HamibFiles.parse("state=disabled\n"), true, false, 0));
        eq("disabled en", "Disabled", HamibFiles.statusLine(HamibFiles.parse("state=disabled\n"), true, true, 0));
        eq("offline", "Offline (rete), ultimo invio 10 min fa, quadro spento: dns timeout",
                HamibFiles.statusLine(HamibFiles.parse(
                        "state=offline\nlast_push_ok=100\nuptime=700\nignition=0\nlast_error=dns timeout\n"), true, false, 0));
        eq("never", "Errore di accesso (token), nessun invio, tunnel SSH aperto: HTTP 401",
                HamibFiles.statusLine(HamibFiles.parse(
                        "state=auth_error\nlast_push_ok=0\nuptime=50\ntunnel=up\nlast_error=HTTP 401\n"), true, false, 0));
        eq("tunnel connecting en", "Online, last push 5 s ago, SSH tunnel opening",
                HamibFiles.statusLine(HamibFiles.parse(
                        "state=ok\nlast_push_ok=95\nuptime=100\ntunnel=connecting\n"), true, true, 0));
        long age = HamibFiles.ageSeconds(s.getPath());
        eq("age of a fresh file", Boolean.TRUE, Boolean.valueOf(age >= 0 && age < 5));
        eq("age of a missing file", Long.valueOf(0L), Long.valueOf(HamibFiles.ageSeconds("/nonexistent/x")));

        File off = new File(dir, "hmi_off");
        off.delete();
        eq("off absent", Boolean.FALSE, Boolean.valueOf(HamibFiles.offSwitch(new String[] {off.getPath(), "/nonexistent/x"})));
        off.createNewFile();
        eq("off present", Boolean.TRUE, Boolean.valueOf(HamibFiles.offSwitch(new String[] {"/nonexistent/x", off.getPath()})));

        // firmware guard + off switches + hmi.conf: HamibFiles.decideMode (the order matters)
        eq("K3346 size", Long.valueOf(58131096L), Long.valueOf(HamibFiles.LSD_JXE_SIZE));
        eq("K3346 path", "/ifs/lsd.jxe", HamibFiles.LSD_JXE);
        eq("off files", "/mnt/ota/app/hamib/hmi_off /fs/sda0/hamib_hmi_off /fs/sda1/hamib_hmi_off "
                + "/fs/sdb0/hamib_hmi_off /fs/sdb1/hamib_hmi_off /fs/usb0/hamib_hmi_off /fs/usb1/hamib_hmi_off",
                String.join(" ", HamibFiles.OFF_FILES));
        File jxe = new File(dir, "lsd.jxe");
        java.io.FileOutputStream fo = new java.io.FileOutputStream(jxe);
        fo.write(new byte[1234]);
        fo.close();
        String j = jxe.getPath();
        String[] noOff = new String[] {new File(dir, "none_off").getPath()};
        String[] withOff = new String[] {"/nonexistent/x", off.getPath()};
        eq("size of file", Long.valueOf(1234L), Long.valueOf(HamibFiles.fileSize(j)));
        eq("size of missing", Long.valueOf(-1L), Long.valueOf(HamibFiles.fileSize("/nonexistent/lsd.jxe")));
        eq("size of a directory", Long.valueOf(-1L), Long.valueOf(HamibFiles.fileSize(dir.getPath())));
        StringBuffer why = new StringBuffer();
        eq("guard: other size = off", Integer.valueOf(HamibFiles.MODE_OFF),
                Integer.valueOf(HamibFiles.decideMode(j, 1235L, noOff, "mode=on\n", why)));
        eq("guard: reason", "off (firmware guard: " + j + " 1234 bytes, built for 1235)", why.toString());
        eq("guard: missing jxe = off", Integer.valueOf(HamibFiles.MODE_OFF),
                Integer.valueOf(HamibFiles.decideMode("/nonexistent/lsd.jxe", 1234L, noOff, "mode=on\n", null)));
        eq("guard: K3346 size vs this file = off", Integer.valueOf(HamibFiles.MODE_OFF),
                Integer.valueOf(HamibFiles.decideMode(j, HamibFiles.LSD_JXE_SIZE, noOff, "mode=on\n", null)));
        why = new StringBuffer();
        eq("off file beats mode=on", Integer.valueOf(HamibFiles.MODE_OFF),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, withOff, "mode=on\n", why)));
        eq("off file: reason", "off (off file " + off.getPath() + ")", why.toString());
        eq("mode=off", Integer.valueOf(HamibFiles.MODE_OFF),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, noOff, "# x\nmode=off\ntarget_screen=600123\n", null)));
        eq("mode=on", Integer.valueOf(HamibFiles.MODE_ON),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, noOff, "mode = on\n", null)));
        why = new StringBuffer();
        eq("no hmi.conf = probe", Integer.valueOf(HamibFiles.MODE_PROBE),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, noOff, null, why)));
        eq("no hmi.conf: reason", "probe (default, hmi.conf mode=none)", why.toString());
        eq("mode=probe", Integer.valueOf(HamibFiles.MODE_PROBE),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, noOff, "mode=probe\n", null)));
        eq("typo = probe", Integer.valueOf(HamibFiles.MODE_PROBE),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, noOff, "mode=onn\n", null)));
        eq("null off list = no off file", Integer.valueOf(HamibFiles.MODE_ON),
                Integer.valueOf(HamibFiles.decideMode(j, 1234L, null, "mode=on\n", null)));
        jxe.delete();
        off.delete();

        // 0.4: row_style, the other settings.conf flags, status rows, messages
        eq("row_style: default submenu", Integer.valueOf(HamibFiles.ROW_SUBMENU), Integer.valueOf(HamibFiles.rowStyle("mode=on\n")));
        eq("row_style: no file", Integer.valueOf(HamibFiles.ROW_SUBMENU), Integer.valueOf(HamibFiles.rowStyle(null)));
        eq("row_style=checkbox", Integer.valueOf(HamibFiles.ROW_CHECKBOX),
                Integer.valueOf(HamibFiles.rowStyle("mode=on\nrow_style = checkbox\n")));
        eq("row_style=submenu", Integer.valueOf(HamibFiles.ROW_SUBMENU), Integer.valueOf(HamibFiles.rowStyle("row_style=submenu\n")));
        eq("row_style typo = submenu", Integer.valueOf(HamibFiles.ROW_SUBMENU), Integer.valueOf(HamibFiles.rowStyle("row_style=chekbox\n")));
        eq("flag keys = daemon's boolean keys", "enabled send_location show_popups tunnel_allowed",
                String.join(" ", HamibFiles.FLAG_KEYS));
        s.delete();
        eq("flags: missing file = all 1", "true true true true", flags(HamibFiles.readFlags(s.getPath())));
        writeText(s, "# c\nenabled=1\nsend_location=0\ninterval_s=30\nshow_popups= 2\n");
        eq("flags: atoi, default 1", "true false true true", flags(HamibFiles.readFlags(s.getPath())));
        eq("flags: unreadable (a directory) = null", "null", flags(HamibFiles.readFlags(dir.getPath())));
        eq("writeKeys: two keys, one write", Boolean.TRUE, Boolean.valueOf(HamibFiles.writeKeys(s.getPath(),
                HamibFiles.FLAG_KEYS, new int[] {-1, 1, -1, 0})));
        eq("writeKeys: lines kept, missing key appended",
                "# c\nenabled=1\nsend_location=1\ninterval_s=30\nshow_popups= 2\ntunnel_allowed=0\n", readText(s));
        eq("writeKeys: nothing to write", Boolean.FALSE, Boolean.valueOf(HamibFiles.writeKeys(s.getPath(),
                HamibFiles.FLAG_KEYS, new int[] {-1, -1, -1, -1})));
        File big = new File(dir, "big.conf");
        StringBuffer bb = new StringBuffer();
        while (bb.length() < 17000) {
            bb.append("# padding padding padding padding\n");
        }
        writeText(big, bb.toString() + "enabled=1\n");
        eq("writeKeys: a file too large to read is never replaced", Boolean.FALSE,
                Boolean.valueOf(HamibFiles.writeEnabled(big.getPath(), false)));
        eq("writeKeys: large file intact", Long.valueOf(bb.length() + 10), Long.valueOf(big.length()));
        big.delete();

        String full2 = "state=ok\nlast_push_ok=1200\nlast_error=\npending_cmds=0\nignition=1\nversion=0.3.3\n"
                + "enabled=1\nsend_location=1\nshow_popups=1\ninterval_s=30\nparked=0\ndsi_connected=1\nboot=3\nseq=40\n"
                + "uptime=1245\ntunnel=up\ntunnel_allowed=1\nignition_known=1\nconnection=kept\n";
        eq("rows it", "Stato: Online|Ultimo invio: 45 s fa|Connessione: HA aperta, dati auto collegati|Quadro: acceso"
                + "|Tunnel SSH: aperto|Versione: demone 0.3.3, menu 0.4",
                rows(HamibFiles.statusRows(HamibFiles.parse(full2), true, false, 0, "0.4")));
        eq("rows en", "State: Online|Last push: 1 min ago|Connection: HA open, car data connected|Ignition: on"
                + "|SSH tunnel: open|Version: daemon 0.3.3, menu 0.4",
                rows(HamibFiles.statusRows(HamibFiles.parse(full2), true, true, 60, "0.4")));
        eq("rows offline", "Stato: offline (rete): dns timeout|Ultimo invio: nessuno|Connessione: HA chiusa, dati auto "
                + "non collegati, in pausa|Quadro: non ancora noto|Tunnel SSH: chiuso (non consentito)|Versione: demone -, menu 0.4",
                rows(HamibFiles.statusRows(HamibFiles.parse("state=offline\nlast_error=dns timeout\nlast_push_ok=0\n"
                        + "uptime=50\nconnection=none\ndsi_connected=0\nparked=1\nignition=0\nignition_known=0\n"
                        + "tunnel=off\ntunnel_allowed=0\n"), true, false, 0, "0.4")));
        eq("rows disabled", "Stato: disattivato|Ultimo invio: -|Connessione: -|Quadro: -|Tunnel SSH: -|Versione: demone -, menu 0.4",
                rows(HamibFiles.statusRows(HamibFiles.parse("state=disabled\nlast_error=x\n"), true, false, 0, "0.4")));
        eq("rows no daemon", "Stato: demone non in esecuzione|Ultimo invio: -|Connessione: -|Quadro: -|Tunnel SSH: -"
                + "|Versione: demone -, menu 0.4", rows(HamibFiles.statusRows(new Hashtable(), false, false, 0, "0.4")));
        eq("rows auth error, tunnel opening", "Stato: errore di accesso (token): HTTP 401|Ultimo invio: 5 s fa"
                + "|Connessione: -|Quadro: -|Tunnel SSH: in apertura|Versione: demone -, menu 0.4",
                rows(HamibFiles.statusRows(HamibFiles.parse("state=auth_error\nlast_error=HTTP 401\nlast_push_ok=95\n"
                        + "uptime=100\ntunnel=connecting\n"), true, false, 0, "0.4")));

        String ml = "100 m1 Primo\n200 m2 Secondo\n300 m3 Terzo è ok\n400 m4 Quarto\n";
        eq("messages: newest first, ages", "Messaggio, 14 min fa: Quarto|Messaggio, 15 min fa: Terzo è ok"
                + "|Messaggio, 17 min fa: Secondo", rows(HamibFiles.messageRows(ml, false, 1245, false, 3)));
        eq("messages: en, unknown uptime", "Message: Quarto|Message: Terzo è ok",
                rows(HamibFiles.messageRows(ml, false, -1, true, 2)));
        eq("messages: other boot (no age)", "Messaggio: Quarto", rows(HamibFiles.messageRows(ml, false, 50, false, 1)));
        eq("messages: partial first line dropped, empty row blank", "Messaggio: Quarto|Messaggio: Terzo è ok|",
                rows(HamibFiles.messageRows("o\n300 m3 Terzo è ok\n400 m4 Quarto\n", true, -1, false, 3)));
        eq("messages: none, empty rows blank", "Messaggi: nessuno||", rows(HamibFiles.messageRows(null, false, 10, false, 3)));
        eq("messages: none en", "Messages: none|", rows(HamibFiles.messageRows("\n\n", false, 10, true, 2)));
        eq("messages: malformed line whole, controls blanked", "Messaggio: hello world",
                rows(HamibFiles.messageRows("hello\tworld\n", false, 10, false, 1)));
        StringBuffer lng = new StringBuffer("7 m9 ");
        for (int i = 0; i < 159; i++) {
            lng.append('a');
        }
        lng.append("😀tail");
        String cut = HamibFiles.messageRows(lng.toString(), false, 7, false, 1)[0];
        eq("messages: cut at 160 chars, no half emoji", "Messaggio, 0 s fa: " + lng.substring(5, 5 + 159) + "...", cut);

        File mf = new File(dir, "messages.log");
        StringBuffer mb = new StringBuffer();
        for (int i = 0; i < 300; i++) {
            mb.append(1000 + i).append(" id").append(i).append(" messaggio numero ").append(i).append(" è\n");
        }
        java.io.FileOutputStream mo = new java.io.FileOutputStream(mf);
        mo.write(mb.toString().getBytes("UTF-8"));
        mo.close();
        boolean[] partial = new boolean[1];
        String tail = HamibFiles.readTail(mf.getPath(), 8192, partial);
        eq("tail: at most 8 KB", Boolean.TRUE, Boolean.valueOf(tail.getBytes("UTF-8").length <= 8192));
        eq("tail: partial start", Boolean.TRUE, Boolean.valueOf(partial[0]));
        eq("tail: newest line intact (UTF-8)", "Messaggio, 0 s fa: messaggio numero 299 è",
                HamibFiles.messageRows(tail, partial[0], 1299, false, 1)[0]);
        partial[0] = true;
        eq("tail: small file whole", "300 m3 Terzo è ok\n", HamibFiles.readTail(writeUtf8(new File(dir, "m2.log"),
                "300 m3 Terzo è ok\n"), 8192, partial));
        eq("tail: small file not partial", Boolean.FALSE, Boolean.valueOf(partial[0]));
        eq("tail: missing", null, HamibFiles.readTail("/nonexistent/messages.log", 8192, partial));
        mf.delete();

        System.out.println(checks + " checks, " + fails + " failed");
        System.exit(fails == 0 ? 0 : 1);
    }
}
