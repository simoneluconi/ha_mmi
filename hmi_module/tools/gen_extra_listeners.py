#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the 0.8 DSI listeners of the HMI module from the K3346 listener interfaces.

    python3 -I gen_extra_listeners.py <javap.txt> <out_dir>

javap.txt  output of "javap -p -constants -cp <lsd.jar>
               org.dsi.ifc.carvehiclestates.DSICarVehicleStatesListener
               org.dsi.ifc.careco.DSICarEcoListener
               org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCoolerListener
               org.dsi.ifc.carkombi.DSICarKombiListener
               org.dsi.ifc.base.DSIListener"
           run on the jxe2jar conversion of the K3346 lsd.jxe (the converted jar itself stays
           outside the project and is never published). Other interfaces in the text are ignored.
out_dir    hmi_module/src/local/hamib/hmi: HaVsListener.java, HaEcoListener.java,
           HaAuxListener.java, HaKombiListener.java are (re)written there.

Same reasoning as gen_nav_listener.py (0.6): a DSI listener must implement EVERY method of its
interface (J9 runs with -noverify, so a missing method would only fail with AbstractMethodError
inside the stock DSI dispatcher), and the stock adapters (AbstractDSICarEcoAdapter, ...) are
application classes with logging and state, not something to subclass. So each listener has one
empty method per interface method, except the few in HANDLED, which hand their arguments to
HaExtra (copy under a lock, nothing else). Only method names and parameter types are copied, no
code. build.sh compiles them against the real lsd.jar (javac refuses a missing method),
tools/linkage_audit.py checks that no abstract method is left, and stubs_k3346.py derives the
check.sh stand-ins of the four interfaces from these generated files.
"""
import os
import re
import sys

PRIM = {"int": "0", "long": "0L", "short": "(short) 0", "byte": "(byte) 0", "char": "(char) 0",
        "boolean": "false", "float": "0.0f", "double": "0.0d"}

# class name, interface, service index in HaExtra, {(method, params): body}
LISTENERS = [
    ("HaVsListener", "org.dsi.ifc.carvehiclestates.DSICarVehicleStatesListener", 0, {
        ("updateVehicleInfoViewOptions", "org.dsi.ifc.carvehiclestates.VehicleInfoViewOptions,int"):
            "        HaExtra.onInfoView(a0, a1);",
        ("updateDynamicVehicleInfoSCR", "org.dsi.ifc.carvehiclestates.DynamicVehicleInfoSCR,int"):
            "        HaExtra.onScr(a0, a1);",
        ("updateDynamicVehicleInfoMidFrequentViewOptions",
         "org.dsi.ifc.carvehiclestates.DynamicVehicleInfoMidFrequentViewOptions,int"):
            "        HaExtra.onMidView(a0, a1);",
        ("updateDynamicVehicleInfoHighFrequentViewOptions",
         "org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequentViewOptions,int"):
            "        HaExtra.onHighView(a0, a1);",
        # 0.9: the engine sampler's short windows on ATTR 14 (engineSpeed)
        ("updateDynamicVehicleInfoHighFrequent",
         "org.dsi.ifc.carvehiclestates.DynamicVehicleInfoHighFrequent,int"):
            "        HaExtra.onHigh(a0, a1);",
    }, "DSICarVehicleStates ATTR 11 (VehicleInfoViewOptions), 18 (DynamicVehicleInfoSCR),\n"
       " * 13 (DynamicVehicleInfoMidFrequentViewOptions), 12 (DynamicVehicleInfoHighFrequentViewOptions)\n"
       " * and, from 0.9, 14 (DynamicVehicleInfoHighFrequent) in the engine sampler's short windows"),
    ("HaEcoListener", "org.dsi.ifc.careco.DSICarEcoListener", 1, {
        ("updateBCmEViewOptions", "org.dsi.ifc.careco.BCmEViewOptions,int"):
            "        HaExtra.onBcmeView(a0, a1);",
        ("updateBCmEConsumption", "int,int,int,int"):
            "        HaExtra.onBcme(a0, a1, a2, a3);",
        ("updateStartStopViewOptions", "org.dsi.ifc.careco.StartStopViewOptions,int"):
            "        HaExtra.onSsView(a0, a1);",
        ("updateStartStopState", "int,int"):
            "        HaExtra.onSs(a0, a1);",
    }, "DSICarEco ATTR 1 (BCmEViewOptions), 3 (BCmEConsumption), 12 (StartStopViewOptions),\n"
       " * 8 (StartStopState)"),
    ("HaAuxListener", "org.dsi.ifc.carauxheatercooler.DSICarAuxHeaterCoolerListener", 2, {
        ("updateAuxHeaterCoolerViewOptions", "org.dsi.ifc.carauxheatercooler.AuxHeaterCoolerViewOptions,int"):
            "        HaExtra.onAuxView(a0, a1);",
    }, "DSICarAuxHeaterCooler ATTR 1 (AuxHeaterCoolerViewOptions)"),
    ("HaKombiListener", "org.dsi.ifc.carkombi.DSICarKombiListener", 3, {
        ("updateBCViewOptions", "org.dsi.ifc.carkombi.BCViewOptions,int"):
            "        HaExtra.onBcView(a0, a1);",
    }, "DSICarKombi ATTR 4 (BCViewOptions)"),
]
ASYNC = ("asyncException", "int,java.lang.String,int")


def interfaces(text):
    """{interface name: [(ret, name, params)]} of every interface block in the javap text."""
    out = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^public interface (\S+)", line)
        if m:
            cur = out.setdefault(m.group(1), [])
            continue
        if line.startswith("}"):
            cur = None
            continue
        m = re.match(r"^\s+public abstract (\S+) (\w+)\(([^)]*)\);", line)
        if m and cur is not None:
            cur.append((m.group(1), m.group(2), m.group(3).replace(" ", "")))
    return out


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    ifcs = interfaces(open(argv[1], encoding="utf-8", errors="replace").read())
    base = ifcs.get("org.dsi.ifc.base.DSIListener")
    if not base or (base[0][1], base[0][2]) != ASYNC:
        print("ERROR: org.dsi.ifc.base.DSIListener with asyncException(int,String,int) not in the javap text")
        return 1
    for cls, ifc, idx, handled, what in LISTENERS:
        meths = ifcs.get(ifc)
        if not meths:
            print("ERROR: %s not in the javap text" % ifc)
            return 1
        meths = meths + base
        seen = set((n, p) for _, n, p in meths)
        for key in handled:
            if key not in seen:
                print("ERROR: %s.%s(%s) not in the javap text" % (ifc, key[0], key[1]))
                return 1
        out = ["/*\n"
               " * GENERATED by hmi_module/tools/gen_extra_listeners.py from the K3346\n"
               " * %s (+ org.dsi.ifc.base.DSIListener): %d methods.\n"
               " * Do not edit by hand; regenerate for another firmware.\n"
               " *\n"
               " * The listener hamib's HMI module (0.8) registers for %s only.\n"
               " * Runs on the stock DSI dispatcher threads: the handled methods copy a few numbers into\n"
               " * HaExtra under its lock (HaExtra.on*), asyncException counts the error; no I/O, no log, no\n"
               " * allocation, never throws. Every other method is empty: the interface must be complete\n"
               " * (J9 -noverify would otherwise fail inside the dispatcher with AbstractMethodError).\n"
               " *\n"
               " * SPDX-License-Identifier: GPL-3.0-or-later\n"
               " */\n" % (ifc, len(meths), what)]
        out.append("package local.hamib.hmi;\n\n")
        out.append("final class %s implements %s {\n" % (cls, ifc))
        out.append("    %s() {\n    }\n" % cls)
        for ret, name, params in meths:
            ps = [p for p in params.split(",") if p]
            args = ", ".join("%s a%d" % (p, i) for i, p in enumerate(ps))
            key = (name, ",".join(ps))
            body = handled.get(key)
            if key == ASYNC:
                body = "        HaExtra.onAsync(%d, a0, a1);" % idx
            out.append("\n    public %s %s(%s) {\n" % (ret, name, args))
            if body:
                out.append(body + "\n")
            elif ret != "void":
                out.append("        return %s;\n" % PRIM.get(ret, "null"))
            out.append("    }\n")
        out.append("}\n")
        path = os.path.join(argv[2], cls + ".java")
        with open(path, "w", encoding="ascii", newline="\n") as fh:
            fh.write("".join(out))
        print("%s: %d methods -> %s" % (cls, len(meths), path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
