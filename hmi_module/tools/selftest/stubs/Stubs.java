// Deliberately WRONG stand-ins for K3346 classes, so that tools/selftest/run.sh can show that
// linkage_audit.py catches each kind of mismatch. Split into files by run.sh (one per "//@ path").
// Names and signatures only (see stubs_k3346.py), no stock code.
// SPDX-License-Identifier: GPL-3.0-or-later
//@ de/audi/atip/activator/AbstractHMIActivator.java
package de.audi.atip.activator;
public abstract class AbstractHMIActivator {
    protected AbstractHMIActivator(int id, String name, String skin, de.audi.atip.hmi.HMIModelBank bank) { }
    protected abstract de.audi.atip.hmi.view.AbstractScreenFactory getScreenFactory();
}
//@ de/audi/atip/hmi/HMIModelBank.java
package de.audi.atip.hmi;
public interface HMIModelBank { }
//@ de/audi/atip/hmi/HMIConditionBank.java
package de.audi.atip.hmi;
public interface HMIConditionBank { }
//@ de/audi/atip/model/CarModelBank.java
package de.audi.atip.model;
public class CarModelBank implements de.audi.atip.hmi.HMIModelBank { public CarModelBank() { } }
//@ de/audi/atip/base/IFrameworkAccess.java
package de.audi.atip.base;
public interface IFrameworkAccess { }
//@ de/audi/atip/i18n/Language.java
package de.audi.atip.i18n;
public class Language { }
//@ de/audi/atip/hmi/view/Screen.java
package de.audi.atip.hmi.view;
public interface Screen { }
//@ de/audi/atip/hmi/view/AbstractScreenFactory.java
package de.audi.atip.hmi.view;
public abstract class AbstractScreenFactory {
    public de.audi.atip.base.IFrameworkAccess getFramework() { return null; }   // real: protected
    public void setLanguage(de.audi.atip.i18n.Language l) { }                  // real: final
    public static int getLanguage() { return 0; }                              // real: instance
    public void hamibNoSuchMethod(int x) { }                                   // real: absent
}
//@ de/audi/tghu/car/hmi/evohigh/CarScreenFactory.java
package de.audi.tghu.car.hmi.evohigh;
public class CarScreenFactory extends de.audi.atip.hmi.view.AbstractScreenFactory {
    public CarScreenFactory(de.audi.atip.base.IFrameworkAccess fw) { }
    protected de.audi.atip.hmi.view.Screen createScreen(int id, int terminal) { return null; }
}
