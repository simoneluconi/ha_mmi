/*
 * hamib HMI module: replacement of the stock de.audi.tghu.car.hmi.Activator (the Car
 * module's HMI bundle, "HMICar" in hmi_startup.json), loaded ahead of /ifs/lsd.jxe from
 * /mnt/app/eso/hmi/lsd/jars/HamibMenu.jar.
 *
 * The stock K3346 class, read with javap -c -p from a jxe2jar conversion of /ifs/lsd.jxe
 * (58131096 bytes), is exactly:
 *
 *   public class Activator extends AbstractHMIActivator {
 *     private CarScreenFactory instance;
 *     private CarConditionBank conditionBank;
 *     public Activator() {
 *       super(6, "Car", System.getProperty("variant.skin", "EvoHigh"), new CarModelBank());
 *       this.instance = null;
 *     }
 *     protected synchronized AbstractScreenFactory getScreenFactory() {
 *       if (instance == null) instance = new CarScreenFactory(getFramework());
 *       return instance;
 *     }
 *     public HMIConditionBank getConditionBank() {
 *       if (conditionBank == null)
 *         conditionBank = new CarConditionBank((CarScreenFactory) getScreenFactory());
 *       return conditionBank;
 *     }
 *   }
 *
 * This class is the same, member for member and flag for flag (tools/linkage_audit.py checks
 * it), with two changes: the model bank comes from HaCarUi.newBank() and the screen factory
 * from HaCarUi.newFactory(). Both fall back to the stock objects on any Throwable, and
 * HaCarUi gives the stock objects itself (new CarModelBank(), null = new CarScreenFactory)
 * when the firmware guard fails (/ifs/lsd.jxe not 58131096 bytes), an off file exists or
 * hmi.conf says mode=off. In probe mode (the default) the bank is the stock one and the
 * factory is a subclass that only logs. Pattern of LuKa's patched Connectivity / Tone
 * activators (mib2q-carplay-rgi, GPL-3.0).
 *
 * Not in the pack's jars (RGI.jar, AltScreen.jar, WCP.jar shadow Connectivity, Settings, Phone SM,
 * TerminalMode... but not this class): checked from the jar file names only.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
package de.audi.tghu.car.hmi;

import de.audi.atip.activator.AbstractHMIActivator;
import de.audi.atip.hmi.HMIConditionBank;
import de.audi.atip.hmi.view.AbstractScreenFactory;
import de.audi.atip.model.CarModelBank;
import de.audi.tghu.car.hmi.evohigh.CarConditionBank;
import de.audi.tghu.car.hmi.evohigh.CarScreenFactory;
import local.hamib.hmi.HaCarUi;

public class Activator extends AbstractHMIActivator {
    private CarScreenFactory instance = null;
    private CarConditionBank conditionBank;

    public Activator() {
        super(6, "Car", System.getProperty("variant.skin", "EvoHigh"), newBank());
    }

    private static CarModelBank newBank() {
        try {
            return HaCarUi.newBank();
        } catch (Throwable t) {
            return new CarModelBank();
        }
    }

    protected synchronized AbstractScreenFactory getScreenFactory() {
        if (this.instance == null) {
            try {
                this.instance = HaCarUi.newFactory(this.getFramework());
            } catch (Throwable t) {
                this.instance = null;
            }
            if (this.instance == null) {
                this.instance = new CarScreenFactory(this.getFramework());
            }
        }
        return this.instance;
    }

    public HMIConditionBank getConditionBank() {
        if (this.conditionBank == null) {
            this.conditionBank = new CarConditionBank((CarScreenFactory) this.getScreenFactory());
        }
        return this.conditionBank;
    }
}
