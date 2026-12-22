// Deliberately broken patch classes for tools/selftest/run.sh: every line marked "AUDIT:" must
// make linkage_audit.py report an error against the real K3346 lsd.jar. Never installed.
// Split into files by run.sh (one per "//@ path").
// SPDX-License-Identifier: GPL-3.0-or-later
//@ de/audi/tghu/car/hmi/Activator.java
package de.audi.tghu.car.hmi;
public class Activator extends de.audi.atip.activator.AbstractHMIActivator {
    private de.audi.tghu.car.hmi.evohigh.CarScreenFactory instance;
    // AUDIT: private field conditionBank of the stock class dropped (warning)
    public Activator() {
        super(6, "Car", "EvoHigh", new de.audi.atip.model.CarModelBank());
    }
    protected synchronized de.audi.atip.hmi.view.AbstractScreenFactory getScreenFactory() {
        return null;
    }
    // AUDIT: stock getConditionBank is public (REPLACED weaker, and HMIBundle needs it public)
    protected de.audi.atip.hmi.HMIConditionBank getConditionBank() {
        return null;
    }
}
//@ selftest/Bad.java
package selftest;
import de.audi.atip.hmi.view.AbstractScreenFactory;
import de.audi.tghu.car.hmi.evohigh.CarScreenFactory;
public class Bad extends CarScreenFactory {
    public Bad() {
        super(null);
    }
    // AUDIT: overrides a final method (OVERRIDE)
    public void setLanguage(de.audi.atip.i18n.Language l) {
    }
    protected de.audi.atip.hmi.view.Screen createScreen(int id, int terminal) {
        StringBuilder sb = new StringBuilder();          // AUDIT: J9 StringBuilder
        sb.append("x").append(id);
        if (id > 0) {                                   // AUDIT: a branch -> StackMapTable (class 52)
            sb.append('y');
        }
        Object boxed = Integer.valueOf(id);             // AUDIT: J9 boxing
        Class c = Bad.class;                            // AUDIT: J9 class literal
        hamibNoSuchMethod(id);                          // AUDIT: MISSING
        int lang = AbstractScreenFactory.getLanguage(); // AUDIT: STATIC
        return null;
    }
}
//@ selftest/Other.java
package selftest;
class Other {
    static Object f(de.audi.tghu.car.hmi.evohigh.CarScreenFactory f) {
        return f.getFramework();                        // AUDIT: ACCESS (protected, not a subclass)
    }
}
