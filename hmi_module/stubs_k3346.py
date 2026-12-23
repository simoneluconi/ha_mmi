#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compile-time stand-ins for the stock K3346 HMI classes the module calls.

    python3 -I stubs_k3346.py <out_dir>      writes the .java stubs under <out_dir>

Interoperability stubs: only the names, signatures and modifiers of the members the module
uses, with empty or trivial bodies written here; no stock code or bytecode, never packaged (on
the unit the real classes in /ifs/lsd.jxe are used). Every name, signature and modifier below
was read from the K3346 lsd.jxe with a J9 ROM reader and matched
to javap of a jxe2jar conversion of the same lsd.jxe (getFramework() of AbstractScreenFactory and
the AbstractHMIActivator constructor are protected). Class hierarchy is simplified where it does
not change the bytecode we emit (javac names the receiver's static type as the owner; J9
resolves up the real hierarchy). Some stand-ins keep the values set on them, and a few public
fields named test* exist only here, so the offline tests can look at the row and the model. These stubs are for check.sh only: build.sh compiles against
the converted lsd.jar itself and tools/linkage_audit.py checks every link against it.
"""
import os
import re
import sys

STUBS = {
    # --- activator / framework
    "de/audi/atip/activator/AbstractActivator.java": """
package de.audi.atip.activator;
public abstract class AbstractActivator {
    public de.audi.atip.base.IFrameworkAccess getFramework() { return null; }
}""",
    "de/audi/atip/activator/AbstractHMIActivator.java": """
package de.audi.atip.activator;
public abstract class AbstractHMIActivator extends AbstractActivator {
    public static Object testLastBank;          // test hook (HaCarUiTest), not in the real class
    protected AbstractHMIActivator(int id, String name, String skin, de.audi.atip.hmi.HMIModelBank bank) {
        testLastBank = bank;
    }
    protected abstract de.audi.atip.hmi.view.AbstractScreenFactory getScreenFactory();
}""",
    "de/audi/atip/base/IFrameworkAccess.java": """
package de.audi.atip.base;
public interface IFrameworkAccess {
    de.audi.atip.hmi.HMIService getHMIService();
    org.osgi.framework.BundleContext getBundleCxt();
    long getMonotonicTime();
}""",
    "de/audi/atip/hmi/HMIModelBank.java": """
package de.audi.atip.hmi;
public interface HMIModelBank { }""",
    "de/audi/atip/hmi/HMIConditionBank.java": """
package de.audi.atip.hmi;
public interface HMIConditionBank { }""",
    # HMIService and EventDispatcher are interfaces in K3346 (javap; the first stubs had classes,
    # which would compile invokevirtual and fail on the unit with IncompatibleClassChangeError)
    # showPartialPopup is declared in IHMIServiceApp (HMIService extends it); javac names
    # HMIService as the owner either way, and J9 resolves it through the superinterface
    "de/audi/atip/hmi/HMIService.java": """
package de.audi.atip.hmi;
public interface HMIService {
    de.audi.atip.hmi.event.EventDispatcher getEventDispatcher();
    IRootWindow getRootWindow(int terminal);
    boolean isPartialPopupVisibleInSlot(int terminal, int slot);
    void showPartialPopup(int terminal, int id);
}""",
    "de/audi/atip/hmi/IRootWindow.java": """
package de.audi.atip.hmi;
public interface IRootWindow { de.audi.atip.hmi.view.Screen getCurrentScreen(); }""",
    "de/audi/atip/hmi/view/IPartialPopupController.java": """
package de.audi.atip.hmi.view;
public interface IPartialPopupController { int getID(); }""",
    # test stand-in keeps what is set (test* fields: test hooks, not in the real class)
    "de/esolutions/hmi/widgets/audi/evo/widgets/AbstractPartialPopupController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public abstract class AbstractPartialPopupController
        extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController
        implements de.audi.atip.hmi.view.IPartialPopupController {
    public int testId, testAutoHide = 3000, testHKReturn = 2, testDDS = 5, testKeyTurned = 2, testSlot;
    public boolean testFallback = true;
    public int getID() { return testId; }
    public int getSlot() { return testSlot; }
    public void setAutoHideTime(int ms) { testAutoHide = ms; }
    public void setConsumeHKReturn(int v) { testHKReturn = v; }
    public void setConsumeDDSPress(int v) { testDDS = v; }
    public void setConsumeKeyTurned(int v) { testKeyTurned = v; }
    public void setFallbackScreenAllowed(boolean b) { testFallback = b; }
}""",
    "de/esolutions/hmi/widgets/audi/evo/InstructionTextContoller.java": """
package de.esolutions.hmi.widgets.audi.evo;
public class InstructionTextContoller extends de.esolutions.hmi.widgets.audi.evo.widgets.LayoutContainerController {
    public de.esolutions.hmi.widgets.audi.evo.widgets.LabelController testHint;
    public de.esolutions.hmi.widgets.audi.evo.widgets.LabelController getHintText() { return testHint; }
}""",
    # --- DSI and OSGi (0.6 position): only what HaGps calls; DSINavigationListener and the types
    # of its methods are generated below from src/local/hamib/hmi/HaNavListener.java
    "org/dsi/ifc/base/DSIListener.java": """
package org.dsi.ifc.base;
public interface DSIListener { void asyncException(int a0, String a1, int a2); }""",
    "org/dsi/ifc/base/DSIBase.java": """
package org.dsi.ifc.base;
public interface DSIBase {
    void setNotification(int attr, DSIListener l);
    void clearNotification(int attr, DSIListener l);
    void setNotification(int[] attrs, DSIListener l);
    void clearNotification(int[] attrs, DSIListener l);
}""",
    # --- 0.8 extra subscriptions: the four services and the value classes HaExtra reads (public
    # fields as in javap of the K3346 lsd.jxe, same order); the listener interfaces are generated
    # below from the generated Ha*Listener.java files
    "org/dsi/ifc/carvehiclestates/DSICarVehicleStates.java": """
package org.dsi.ifc.carvehiclestates;
public interface DSICarVehicleStates extends org.dsi.ifc.base.DSIBase { }""",
    "org/dsi/ifc/careco/DSICarEco.java": """
package org.dsi.ifc.careco;
public interface DSICarEco extends org.dsi.ifc.base.DSIBase { }""",
    "org/dsi/ifc/carauxheatercooler/DSICarAuxHeaterCooler.java": """
package org.dsi.ifc.carauxheatercooler;
public interface DSICarAuxHeaterCooler extends org.dsi.ifc.base.DSIBase { }""",
    "org/dsi/ifc/carkombi/DSICarKombi.java": """
package org.dsi.ifc.carkombi;
public interface DSICarKombi extends org.dsi.ifc.base.DSIBase { }""",
    "org/dsi/ifc/global/CarViewOption.java": """
package org.dsi.ifc.global;
public class CarViewOption {
    public int state;
    public int reason;
    public CarViewOption() { }
    public CarViewOption(int s, int r) { state = s; reason = r; }
}""",
    "org/dsi/ifc/carvehiclestates/VehicleInfoViewOptions.java": """
package org.dsi.ifc.carvehiclestates;
import org.dsi.ifc.global.CarViewOption;
public class VehicleInfoViewOptions {
    public CarViewOption drvSchoolSystem, scrInfo;
}""",
    "org/dsi/ifc/carvehiclestates/DynamicVehicleInfoSCR.java": """
package org.dsi.ifc.carvehiclestates;
public class DynamicVehicleInfoSCR {
    public int range, rangeUnit;
    public byte level;
    public float refillLevelMin, refillLevelMax, tankVolume;
    public int volumeUnit, status;
}""",
    "org/dsi/ifc/carvehiclestates/DynamicVehicleInfoMidFrequentViewOptions.java": """
package org.dsi.ifc.carvehiclestates;
import org.dsi.ifc.global.CarViewOption;
public class DynamicVehicleInfoMidFrequentViewOptions {
    public CarViewOption currentGear, recommendedGear, clutch, acceleratorKickDown, driverIsBraking, coastingIsActive,
        gearboxOilTemperature, blinkingState, aCCIsActive, automaticGearShiftTransMode, recuperationLevel, hdcColor,
        hdcSpeed, edsDisplay, valetParkingState, batteryVoltage, lowBeamHeadlightIsActive, highBeamHeadlightIsActive,
        fogLightFrontIsActive, fogLightRearIsActive, daytimeRunningLightIsActive;
}""",
    "org/dsi/ifc/carvehiclestates/DynamicVehicleInfoHighFrequentViewOptions.java": """
package org.dsi.ifc.carvehiclestates;
import org.dsi.ifc.global.CarViewOption;
public class DynamicVehicleInfoHighFrequentViewOptions {
    public CarViewOption longitudinalAcceleration, engineSpeed, powermeter, lateralAcceleration, relChargingAirPressure,
        absChargingAirPressure, currentOutputPower, currentTorque, yawRate, brakePressure, wheelAngle,
        acceleratorPosition, vehicleSpeed, systemCycleDistance, torqueDistributionFrontLeft,
        torqueDistributionFrontRight, torqueDistributionRearLeft, torqueDistributionRearRight, realVehicleSpeed;
}""",
    # 0.9 engine sampler: only engineSpeed is read (public int, field 1 of the K3346 class)
    "org/dsi/ifc/carvehiclestates/DynamicVehicleInfoHighFrequent.java": """
package org.dsi.ifc.carvehiclestates;
public class DynamicVehicleInfoHighFrequent {
    public float longitudinalAcceleration;
    public int engineSpeed;
}""",
    "org/dsi/ifc/careco/BCmEViewOptions.java": """
package org.dsi.ifc.careco;
import org.dsi.ifc.global.CarViewOption;
public class BCmEViewOptions {
    public CarViewOption consumerList, consumption, liveTip, energyFlowComfort, rangeGainTotal, consumerListConsumption,
        consumerListRange, currentRange, bcmeSetFactoryDefault;
    public Object configuration;
    public CarViewOption currentRangeSOC, catalogueRange;
}""",
    "org/dsi/ifc/careco/StartStopViewOptions.java": """
package org.dsi.ifc.careco;
import org.dsi.ifc.global.CarViewOption;
public class StartStopViewOptions {
    public CarViewOption state, startStopProhibitReasonList, startStopRestartReasonList, startStopRestartProhibitReasonList;
}""",
    "org/dsi/ifc/carauxheatercooler/AuxHeaterCoolerViewOptions.java": """
package org.dsi.ifc.carauxheatercooler;
import org.dsi.ifc.global.CarViewOption;
public class AuxHeaterCoolerViewOptions {
    public CarViewOption auxHeaterCoolerState, auxHeaterCoolerOnOff, auxHeaterCoolerRemainingTime,
        auxHeaterCoolerRunningTime, auxHeaterCoolerMode, auxHeaterCoolerDefaultStartMode, auxHeaterCoolerEngineHeater,
        auxHeaterCoolerTimerStatus, auxHeaterCoolerTimer1, auxHeaterCoolerTimer2, auxHeaterCoolerTimer3,
        auxHeaterSetFactoryDefault, auxHeaterCoolerErrorReason, auxHeaterCoolerCurrentHeaterState;
    public int auxHeaterCoolerTimerMode;
}""",
    # only the fields HaExtra reads (the real class has 77 CarViewOption fields: 0, 27, 35, 56, 57 here)
    "org/dsi/ifc/carkombi/BCViewOptions.java": """
package org.dsi.ifc.carkombi;
import org.dsi.ifc.global.CarViewOption;
public class BCViewOptions {
    public CarViewOption currentConsumption1, oilTemperature, outsideTemperature, oilTemperatureValue, coolantTemperature;
}""",
    "org/dsi/ifc/navigation/DSINavigation.java": """
package org.dsi.ifc.navigation;
public interface DSINavigation extends org.dsi.ifc.base.DSIBase { }""",
    # the real class: public fields 0 state, 1-3 vdop/hdop/pdop, 4 longitude, 5 latitude, 6..13 (javap)
    "org/dsi/ifc/navigation/PosPosition.java": """
package org.dsi.ifc.navigation;
public class PosPosition {
    public int state;
    public double vdop, hdop, pdop;
    public int longitude, latitude, directionSymbolic, directionAngle, speed, reliability, height;
    public short visibleSatellites, usedSatellites;
    public int roadClass;
    public PosPosition() { }
}""",
    "org/osgi/framework/ServiceReference.java": """
package org.osgi.framework;
public interface ServiceReference { Object getProperty(String key); }""",
    "org/osgi/framework/BundleContext.java": """
package org.osgi.framework;
public interface BundleContext {
    Object getService(ServiceReference r);
    boolean ungetService(ServiceReference r);
}""",
    "org/osgi/util/tracker/ServiceTrackerCustomizer.java": """
package org.osgi.util.tracker;
public interface ServiceTrackerCustomizer {
    Object addingService(org.osgi.framework.ServiceReference r);
    void modifiedService(org.osgi.framework.ServiceReference r, Object s);
    void removedService(org.osgi.framework.ServiceReference r, Object s);
}""",
    # test stand-in: open() offers every testRefs entry to the customizer (as OSGi does for the
    # services already registered), close() removes the tracked ones; test* = test hooks.
    # 0.8: testRefsByName (service name -> Vector of refs) replaces testRefs for the names it has.
    "org/osgi/util/tracker/ServiceTracker.java": """
package org.osgi.util.tracker;
public class ServiceTracker implements ServiceTrackerCustomizer {
    public static java.util.Vector testRefs = new java.util.Vector();
    public static java.util.Hashtable testRefsByName = new java.util.Hashtable();
    public static java.util.Vector testOpenNames = new java.util.Vector();
    public static int testOpens, testCloses;
    public static String testLastName;
    private final ServiceTrackerCustomizer cust;
    private final String name;
    private final java.util.Vector tracked = new java.util.Vector();
    private final java.util.Vector objs = new java.util.Vector();
    public ServiceTracker(org.osgi.framework.BundleContext bc, String name, ServiceTrackerCustomizer c) {
        cust = c;
        this.name = name;
        testLastName = name;
    }
    public synchronized void open() {
        testOpens++;
        testOpenNames.addElement(name);
        java.util.Vector refs = (java.util.Vector) testRefsByName.get(name);
        if (refs == null) { refs = testRefs; }
        for (int i = 0; i < refs.size(); i++) {
            org.osgi.framework.ServiceReference r = (org.osgi.framework.ServiceReference) refs.elementAt(i);
            Object o = cust.addingService(r);
            if (o != null) { tracked.addElement(r); objs.addElement(o); }
        }
    }
    public synchronized void close() {
        testCloses++;
        for (int i = 0; i < tracked.size(); i++) {
            cust.removedService((org.osgi.framework.ServiceReference) tracked.elementAt(i), objs.elementAt(i));
        }
        tracked.removeAllElements();
        objs.removeAllElements();
    }
    public Object addingService(org.osgi.framework.ServiceReference r) { return null; }
    public void modifiedService(org.osgi.framework.ServiceReference r, Object s) { }
    public void removedService(org.osgi.framework.ServiceReference r, Object s) { }
}""",
    # --- events
    "de/audi/atip/hmi/event/ATIPEvent.java": """
package de.audi.atip.hmi.event;
public abstract class ATIPEvent { }""",
    "de/audi/atip/hmi/event/RunnableEvent.java": """
package de.audi.atip.hmi.event;
public class RunnableEvent extends ATIPEvent { public RunnableEvent(Runnable r) { } }""",
    "de/audi/atip/hmi/event/EventDispatcher.java": """
package de.audi.atip.hmi.event;
public interface EventDispatcher {
    de.esolutions.fw.util.commons.job.Job postEvent(ATIPEvent e);
    boolean isDispatchThread();
}""",
    "de/esolutions/fw/util/commons/job/Job.java": """
package de.esolutions.fw.util.commons.job;
public class Job { }""",
    # --- models
    "de/audi/atip/hmi/model/HMIModel.java": """
package de.audi.atip.hmi.model;
public abstract class HMIModel { }""",
    "de/audi/atip/hmi/model/ButtonModel.java": """
package de.audi.atip.hmi.model;
public class ButtonModel extends HMIModel { }""",
    "de/audi/atip/hmi/model/ChoiceListener.java": """
package de.audi.atip.hmi.model;
public interface ChoiceListener { }""",
    "de/audi/atip/hmi/model/DefaultButtonListener.java": """
package de.audi.atip.hmi.model;
public class DefaultButtonListener { }""",
    # test stand-in keeps its value and listener (testListener: test hook, not in the real class)
    "de/audi/atip/hmi/model/ChoiceModel.java": """
package de.audi.atip.hmi.model;
public class ChoiceModel extends ButtonModel {
    private int value;
    public ChoiceListener testListener;
    public ChoiceModel(int id) { }
    public int getValue() { return value; }
    public void setValue(int v) { value = v; }
    public void setChoiceListener(ChoiceListener l) { testListener = l; }
}""",
    "de/audi/atip/hmi/model/listener/DefaultChoiceListener.java": """
package de.audi.atip.hmi.model.listener;
public class DefaultChoiceListener extends de.audi.atip.hmi.model.DefaultButtonListener
        implements de.audi.atip.hmi.model.ChoiceListener {
    public void itemSelected(int id, int value, int unused, int terminal) { }
}""",
    "de/audi/atip/hmi/model/AbstractModelBank.java": """
package de.audi.atip.hmi.model;
public abstract class AbstractModelBank implements de.audi.atip.hmi.HMIModelBank {
    protected HMIModel[] models;
    protected int[] modelIDs;
    protected abstract void createModel(int i);
}""",
    "de/audi/atip/model/CarModelBank.java": """
package de.audi.atip.model;
public class CarModelBank extends de.audi.atip.hmi.model.AbstractModelBank {
    public CarModelBank() {                     // test stand-in: 2000 model slots, ids 600333...
        models = new de.audi.atip.hmi.model.HMIModel[2000];
        modelIDs = new int[] {600333};
    }
    public int[] getAllModelIds() { return modelIDs; }
    protected synchronized void createModel(int i) { }
}""",
    # --- views / factories
    "de/audi/atip/hmi/view/Screen.java": """
package de.audi.atip.hmi.view;
public interface Screen { }""",
    "de/audi/atip/hmi/view/HMIView.java": """
package de.audi.atip.hmi.view;
public interface HMIView { }""",
    "de/audi/atip/hmi/view/IDrawerController.java": """
package de.audi.atip.hmi.view;
public interface IDrawerController { }""",
    "de/audi/atip/hmi/view/AbstractScreenFactory.java": """
package de.audi.atip.hmi.view;
public abstract class AbstractScreenFactory {
    public static int testLanguage = -1;        // test hook, not in the real class (field currentLanguage)
    protected de.audi.atip.base.IFrameworkAccess getFramework() { return null; }
    public int getLanguage() { return testLanguage; }
    protected abstract Screen createScreen(int id, int terminal);
    public IPartialPopupController getPartialPopup(int id, int terminal) { return null; }
    public IPartialPopupController[] getPartialPopupStubs(int terminal) { return null; }
    public String getText(int id) { return null; }
    public int getTextStatus(int id) { return 0; }
    public String getAltText(int id) { return null; }
    public int getAltTextStatus(int id) { return 0; }
}""",
    # test stand-in: createScreen returns testScreens.get(id) and counts the calls (test hooks)
    "de/audi/tghu/car/hmi/evohigh/CarScreenFactory.java": """
package de.audi.tghu.car.hmi.evohigh;
public class CarScreenFactory extends de.audi.atip.hmi.view.AbstractScreenFactory {
    public static java.util.Hashtable testScreens = new java.util.Hashtable();
    public static int testCalls;
    public static java.util.Hashtable testPopups = new java.util.Hashtable();
    public static de.audi.atip.hmi.view.IPartialPopupController[] testStubs;
    public static java.util.Hashtable testTexts = new java.util.Hashtable();
    public CarScreenFactory(de.audi.atip.base.IFrameworkAccess fw) { }
    protected de.audi.atip.hmi.view.Screen createScreen(int id, int terminal) {
        testCalls++;
        return (de.audi.atip.hmi.view.Screen) testScreens.get(new Integer(id));
    }
    public de.audi.atip.hmi.view.IPartialPopupController getPartialPopup(int id, int terminal) {
        return (de.audi.atip.hmi.view.IPartialPopupController) testPopups.get(new Integer(id));
    }
    public de.audi.atip.hmi.view.IPartialPopupController[] getPartialPopupStubs(int terminal) { return testStubs; }
    public String getText(int id) { return (String) testTexts.get(new Integer(id)); }
    public de.audi.atip.hmi.view.IDrawerController[] getOptionDrawers(int terminal) { return null; }
}""",
    "de/audi/tghu/car/hmi/evohigh/CarConditionBank.java": """
package de.audi.tghu.car.hmi.evohigh;
public class CarConditionBank implements de.audi.atip.hmi.HMIConditionBank {
    public CarScreenFactory testFactory;        // test hook (HaCarUiTest), not in the real class
    public CarConditionBank(CarScreenFactory f) { testFactory = f; }
}""",
    "de/audi/tghu/car/hmi/evohigh/FontFactory.java": """
package de.audi.tghu.car.hmi.evohigh;
public class FontFactory {
    public static de.esolutions.hmi.widgets.audi.base.eal.IWrappedFont[] getFonts(int a, int b,
            de.audi.atip.base.IFrameworkAccess fw) { return null; }
}""",
    # --- widgets
    "de/esolutions/hmi/widgets/audi/base/eal/IWrappedFont.java": """
package de.esolutions.hmi.widgets.audi.base.eal;
public interface IWrappedFont { }""",
    # modelID -1 and event 0 by default, as in the real class (AbstractWidget.<init>)
    "de/esolutions/hmi/widgets/audi/base/AbstractWidget.java": """
package de.esolutions.hmi.widgets.audi.base;
public abstract class AbstractWidget implements de.audi.atip.hmi.view.HMIView {
    private int modelID = -1, event;
    private int[] bitmaps;
    public void setModelID(int id) { modelID = id; }
    public int getModelID() { return modelID; }
    public void setEvent(int e) { event = e; }
    public int getEvent() { return event; }
    public void setBitmaps(int[] b) { bitmaps = b; }
    public int[] getBitmapIndices() { return bitmaps; }
    public java.util.List getChildren() { return null; }
    // visible by default (widgetState bit 0); testRepaints: test hook, not in the real class
    private boolean visible = true;
    public static int testRepaints;
    public void setVisible(boolean v) { visible = v; }
    public boolean isVisible() { return visible; }
    public void triggerRepaint() { testRepaints++; }
    // 0.7: setColorIndices is declared here in K3346; isOnScreen (set by the menu layout)
    public int[] testColorIndices;
    public boolean testOnScreen = true;
    public void setColorIndices(int[] c) { testColorIndices = c; }
    public boolean isOnScreen() { return testOnScreen; }
    // 1.0: setBounds is declared here (and overridden in AbstractWidgetController) in K3346;
    // testBounds: test hook, not in the real class
    public int[] testBounds;
    public void setBounds(int x, int y, int w, int h) { testBounds = new int[] {x, y, w, h}; }
}""",
    "de/esolutions/hmi/widgets/audi/base/widgets/IRenderer.java": """
package de.esolutions.hmi.widgets.audi.base.widgets;
public interface IRenderer { }""",
    "de/esolutions/hmi/widgets/audi/base/widgets/AbstractWidgetController.java": """
package de.esolutions.hmi.widgets.audi.base.widgets;
public abstract class AbstractWidgetController extends de.esolutions.hmi.widgets.audi.base.AbstractWidget {
    public boolean testConnected;               // test hook, not in the real class
    protected void afterConnected() { testConnected = true; }
    public void disconnecting() { testConnected = false; }
    public boolean isConnected() { return testConnected; }
    public IRenderer getRenderer() { return null; }
    public java.util.List getChildren() { return null; }
    public de.esolutions.hmi.widgets.audi.base.AbstractWidget getChild(int i) { return null; }
    public int getChildrenSize() { return 0; }
    public void add(de.esolutions.hmi.widgets.audi.base.AbstractWidget w) { }
    public void remove(de.esolutions.hmi.widgets.audi.base.AbstractWidget w) { }
}""",
    "de/esolutions/hmi/widgets/audi/base/ScreenMainArea.java": """
package de.esolutions.hmi.widgets.audi.base;
public interface ScreenMainArea { }""",
    # test stand-in keeps views, conditions and replacements; testId: test hook (real: field id)
    "de/esolutions/hmi/widgets/audi/base/AbstractScreenWidget.java": """
package de.esolutions.hmi.widgets.audi.base;
public abstract class AbstractScreenWidget extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController
        implements de.audi.atip.hmi.view.Screen {
    public int testId;
    private int[] viewIds, conditionIds, replacementIds;
    private de.audi.atip.hmi.view.HMIView[][] views, replacements;
    public AbstractWidget[][] testConditionWidgets;
    public int getID() { return testId; }
    public int[] getViewIDs() { return viewIds; }
    public void setViews(int[] ids, de.audi.atip.hmi.view.HMIView[][] v) { viewIds = ids; views = v; }
    public de.audi.atip.hmi.view.HMIView[] findViews(int id) {
        for (int i = 0; viewIds != null && i < viewIds.length; i++) { if (viewIds[i] == id) return views[i]; }
        return null;
    }
    public int[] getConditionIDs() { return conditionIds; }
    public void setConditionWidgets(int[] ids, AbstractWidget[][] w) { conditionIds = ids; testConditionWidgets = w; }
    public int[] getReplacementIDs() { return replacementIds; }
    public de.audi.atip.hmi.view.HMIView[][] getReplacementWidgets() { return replacements; }
    public void setReplacementWidgets(int[] ids, de.audi.atip.hmi.view.HMIView[][] w) { replacementIds = ids; replacements = w; }
    public ScreenMainArea getMainArea() { return null; }
    public ScreenMainArea getTitleArea() { return null; }
}""",
    "de/esolutions/hmi/widgets/audi/evo/PropertyObject.java": """
package de.esolutions.hmi.widgets.audi.evo;
public class PropertyObject {
    private final int[] ctx;                    // test stand-in keeps the context ids
    public PropertyObject(de.esolutions.hmi.widgets.audi.base.AbstractWidget w, int a, int b, int c,
            int[] ctx, int[] cat, int[] show, int[] hide, int[] disable) { this.ctx = ctx; }
    public int[] getContextIDs() { return ctx; }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/CompositeRenderer.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public interface CompositeRenderer { }""",
    "de/esolutions/hmi/widgets/audi/evo/high/widgets/AbstractRendererHigh.java": """
package de.esolutions.hmi.widgets.audi.evo.high.widgets;
public abstract class AbstractRendererHigh implements de.esolutions.hmi.widgets.audi.base.widgets.IRenderer {
    public de.esolutions.hmi.widgets.audi.base.eal.IWrappedFont[] getFonts() { return null; }
    public void setFonts(de.esolutions.hmi.widgets.audi.base.eal.IWrappedFont[] f) { }
}""",
    "de/esolutions/hmi/widgets/audi/evo/high/widgets/CompositeRendererHigh.java": """
package de.esolutions.hmi.widgets.audi.evo.high.widgets;
public class CompositeRendererHigh extends AbstractRendererHigh
        implements de.esolutions.hmi.widgets.audi.evo.widgets.CompositeRenderer {
    public CompositeRendererHigh(de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController w) { }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/LayoutContainerController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class LayoutContainerController extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController {
    public void setRenderer(CompositeRenderer r) { }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/MultiLayoutContainerController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class MultiLayoutContainerController extends LayoutContainerController { }""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/ContainerController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class ContainerController extends LayoutContainerController { }""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/DrawerMain.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public interface DrawerMain { }""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/DrawerController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class DrawerController extends ContainerController implements de.audi.atip.hmi.view.IDrawerController {
    public int getID() { return 0; }
    public DrawerMain getDrawerMain() { return null; }
    public de.esolutions.hmi.widgets.audi.evo.PropertyObject[] getPropertyObjects() { return null; }
    public void setPropertyObjects(de.esolutions.hmi.widgets.audi.evo.PropertyObject[] p) { }
}""",
    # test stand-ins: title and breadcrumb lists and label text ids kept (testTitles, testCrumbs: test hooks)
    "de/esolutions/hmi/widgets/audi/evo/widgets/TitleBarWidget.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class TitleBarWidget extends LayoutContainerController {
    public java.util.List testTitles = new java.util.Vector();
    public java.util.List testCrumbs = new java.util.Vector();
    public java.util.List getTitleWidgets() { return testTitles; }
    public java.util.List getBreadcrumbWidgets() { return testCrumbs; }
}""",
    # like the real one: getText() is the cached text, updateContent() re-reads the model
    # (LabelController.calculateContent: LabelModelGUI.getText). testModel / testUpdates: test hooks
    "de/esolutions/hmi/widgets/audi/evo/widgets/LabelController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class LabelController extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController {
    private int[] textIds;
    private String text;
    public Object testModel;
    public int testUpdates;
    public void setTextIds(int[] ids) { textIds = ids; }
    public int[] getTextIds() { return textIds; }
    public String getText() { return text; }
    public boolean updateContent() {
        testUpdates++;
        String n = testModel instanceof de.audi.atip.hmi.model.LabelModel
                ? ((de.audi.atip.hmi.model.LabelModel) testModel).getText() : text;
        boolean changed = n == null ? text != null : !n.equals(text);
        text = n;
        return changed;
    }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/IconController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class IconController extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController { }""",
    # LabelModel: real class extends AbstractModel implements HMIModel (an interface); keeps its
    # text. Like AbstractModel.fireModelUpdateEvent, setText "posts" an update (testEvents) only
    # while connected (references > 0). testSets / testRefs / testEvents / testId: test hooks.
    "de/audi/atip/hmi/model/LabelModel.java": """
package de.audi.atip.hmi.model;
public class LabelModel extends HMIModel {
    private String text;
    public int testSets, testRefs;
    public final int testId;
    public static java.util.Vector testEvents = new java.util.Vector();
    public LabelModel(int id) { testId = id; }
    public String getText() { return text; }
    public synchronized void setText(String t) {
        text = t;
        testSets++;
        if (testRefs > 0) {
            testEvents.addElement(this);
        }
    }
    public boolean connected() { return testRefs > 0; }
}""",
    # 0.7: like the real add(w, role) (javap -c): the widget is stored for its role (1 focus
    # cursor, 3 scrollbar, 4 background = glass plate, ...), then add(w); getChildOfRole(role)
    # returns it (1.0: roles 3 and 4 too). testFocused / testCursorHidden: test hooks
    "de/esolutions/hmi/widgets/audi/evo/widgets/menu/MenuController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets.menu;
public class MenuController extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController {
    private final de.esolutions.hmi.widgets.audi.base.AbstractWidget[] roles =
        new de.esolutions.hmi.widgets.audi.base.AbstractWidget[15];
    public MenuItemIndex testFocused;
    public boolean testCursorHidden;
    public int testRoleAdds;
    public void addWithPosition(de.esolutions.hmi.widgets.audi.base.AbstractWidget w, int pos) { }
    public void add(de.esolutions.hmi.widgets.audi.base.AbstractWidget w, int role) {
        testRoleAdds++;
        if (role >= 1 && role < roles.length) {
            roles[role] = w;
        }
        add(w);
    }
    public de.esolutions.hmi.widgets.audi.base.AbstractWidget getChildOfRole(int role) {
        return role >= 1 && role < roles.length ? roles[role] : null;
    }
    public boolean hasFocusedItem() { return testFocused != null; }
    public MenuItemIndex getFocusedIndex() { return testFocused; }
    public boolean isFocusCursorVisible() { return !testCursorHidden; }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/menu/MenuItemIndex.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets.menu;
public class MenuItemIndex {
    public final int widget;
    public final int widgetPart;
    public MenuItemIndex(int widget, int widgetPart) { this.widget = widget; this.widgetPart = widgetPart; }
}""",
    # 0.7 focus cursor (K3346: FocusCursorController extends CursorController extends
    # AbstractWidgetController; FocusCursorRendererHigh extends AbstractCursorRenderer, which
    # implements CursorRenderer; setKzbIDs is inherited there). test* fields: test hooks
    "de/esolutions/hmi/widgets/audi/evo/widgets/CursorRenderer.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public interface CursorRenderer extends de.esolutions.hmi.widgets.audi.base.widgets.IRenderer { }""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/CursorController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class CursorController extends de.esolutions.hmi.widgets.audi.base.widgets.AbstractWidgetController {
    public CursorRenderer testRenderer;
    public CursorController() { }
    public void setRenderer(CursorRenderer r) { testRenderer = r; }
    public de.esolutions.hmi.widgets.audi.base.widgets.IRenderer getRenderer() { return testRenderer; }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/FocusCursorController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets;
public class FocusCursorController extends CursorController {
    public FocusCursorController() { }
}""",
    "de/esolutions/hmi/widgets/audi/evo/high/widgets/FocusCursorRendererHigh.java": """
package de.esolutions.hmi.widgets.audi.evo.high.widgets;
public class FocusCursorRendererHigh implements de.esolutions.hmi.widgets.audi.evo.widgets.CursorRenderer {
    public de.esolutions.hmi.widgets.audi.evo.widgets.CursorController testController;
    public int[] testKzb;
    public FocusCursorRendererHigh(de.esolutions.hmi.widgets.audi.evo.widgets.CursorController c) { testController = c; }
    public void setKzbIDs(int[] ids) { testKzb = ids; }
}""",
    "de/esolutions/hmi/widgets/audi/evo/widgets/menu/MenuItemController.java": """
package de.esolutions.hmi.widgets.audi.evo.widgets.menu;
public class MenuItemController extends de.esolutions.hmi.widgets.audi.evo.widgets.MultiLayoutContainerController {
    public static final int TYPE_CHECKBOX = 8;
    // test stand-in: keeps what is set (testInfolineUpdates: test hook, not in the real class)
    private int labelId, infolineId, internalID, type, widgetID;
    private int[][] mapping;
    public int testInfolineUpdates;
    public MenuItemController() { }
    protected void afterConnected() { super.afterConnected(); }
    public void disconnecting() { super.disconnecting(); }
    public void setMapping(int[][] m) { mapping = m; }
    public int[][] getMapping() { return mapping; }
    public void setLabelId(int id) { labelId = id; }
    public int getLabelId() { return labelId; }
    public void setInfolineTextIdEnabled(int id) { infolineId = id; }
    public int getInfolineTextIdEnabled() { return infolineId; }
    public void setHasInfolineDisclaimer(boolean b) { }
    public boolean testInfoLineEnabled = true;
    public void setInfoLineEnabled(boolean b) { testInfoLineEnabled = b; }
    private int insetTop, insetBottom;
    public void setGlassplateInsetsTop(int v) { insetTop = v; }
    public void setGlassplateInsetsBottom(int v) { insetBottom = v; }
    public int getGlassplateInsetsTop() { return insetTop; }
    public int getGlassplateInsetsBottom() { return insetBottom; }
    public void setInternalID(int id) { internalID = id; }
    public void setType(int t) { type = t; }
    public int getType() { return type; }
    public void setWidgetID(int id) { widgetID = id; }
    public int getWidgetID() { return widgetID; }
    public int getInternalID() { return internalID; }
    // focusable = true in the real constructor; only setFocusable changes it
    private boolean focusable = true;
    public boolean isFocusable() { return focusable; }
    public void setFocusable(boolean b) { focusable = b; }
    // children kept (testChildren: test hook); getMainLabelText as the real one: first label's text
    public java.util.Vector testChildren = new java.util.Vector();
    public java.util.List getChildren() { return testChildren; }
    public String getMainLabelText() {
        for (int i = 0; i < testChildren.size(); i++) {
            Object o = testChildren.elementAt(i);
            if (o instanceof de.esolutions.hmi.widgets.audi.evo.widgets.LabelController
                    && ((de.esolutions.hmi.widgets.audi.evo.widgets.LabelController) o).getText() != null) {
                return ((de.esolutions.hmi.widgets.audi.evo.widgets.LabelController) o).getText();
            }
        }
        return null;
    }
    public void updateInfoLineText() { testInfolineUpdates++; }
}""",
}


def nav_listener_stubs():
    """DSINavigationListener (0.6) and the four 0.8 listener interfaces, each from its generated
    listener (tools/gen_nav_listener.py, tools/gen_extra_listeners.py)."""
    out = {}
    for cls in ("HaNavListener", "HaVsListener", "HaEcoListener", "HaAuxListener", "HaKombiListener"):
        out.update(listener_stubs(cls))
    return out


def listener_stubs(cls):
    """The interface a generated listener implements and the (empty) types of its methods, from
    src/local/hamib/hmi/<cls>.java: same method list, so the stand-in interface is exactly as
    complete as the real one was when it was generated."""
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "src", "local", "hamib", "hmi", cls + ".java")
    text = open(path, encoding="ascii").read()
    ifc = re.search(r"^final class \w+ implements (\S+) \{", text, re.M).group(1)
    ipkg, iname = ifc.rsplit(".", 1)
    meths, types = [], set()
    for m in re.finditer(r"^    public (\S+) (\w+)\(([^)]*)\) \{", text, re.M):
        ret, name, params = m.group(1), m.group(2), m.group(3)
        if name == "asyncException":
            continue                                # declared in DSIListener
        meths.append("    %s %s(%s);" % (ret, name, params))
        for p in [ret] + [x.strip().split(" ")[0] for x in params.split(",") if x.strip()]:
            t = p.replace("[]", "")
            if "." in t and not t.startswith("java."):
                types.add(t)
    out = {ifc.replace(".", "/") + ".java":
           "package %s;\npublic interface %s extends org.dsi.ifc.base.DSIListener {\n" % (ipkg, iname)
           + "\n".join(meths) + "\n}"}
    for t in sorted(types):
        rel = t.replace(".", "/") + ".java"
        if rel in STUBS:
            continue
        pkg, cls = t.rsplit(".", 1)
        out[rel] = "package %s;\npublic class %s { }" % (pkg, cls)
    return out


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    STUBS.update(nav_listener_stubs())
    for rel, src in STUBS.items():
        path = os.path.join(argv[1], rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii", newline="\n") as fh:
            fh.write(src.lstrip("\n") + "\n")
    print("%d stubs written to %s" % (len(STUBS), argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
