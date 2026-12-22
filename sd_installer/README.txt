ha_mmi SD installer (Audi MHI2 -> Home Assistant bridge)
==========================================================

Full instructions: docs/INSTALL.md in the ha_mmi repository. Short version:

1. Unzip everything in this folder to the ROOT of your M.I.B. SD card
   (it adds mod/command.sh, mod/custom.sh, ha_mmi/ and hamib/; keep a copy of any
   mod/command.sh or mod/custom.sh you already had there).
2. Copy hamib/hamib.conf.example to hamib/hamib.conf and fill in push_url, car_token
   and car_id (from the "MMI Bridge" integration in Home Assistant).
3. The action is the first word of ha_mmi/action.txt (install by default).
4. In the car, ignition on, card in the M.I.B. slot: open the green menu (GEM), then
     M.I.B. -> Advanced Settings -> Run individual script     (older M.I.B.)
   or
     M.I.B. -> Run Custom Script                               (newer M.I.B.)
5. Wait for "ALL OK" (or "FAILED: ...") on the console. Log: ha_mmi/log.txt.
6. Restart the MMI: push both rocker switches up and press the rotary knob at the
   same time, until the screen goes black.

On firmware K3346 the install also adds the HMI module (hamib/HamibMenu.jar): a
"Home Assistant" page at the end of MENU -> Car -> Servicing & checks, pop-ups for
messages from Home Assistant, GPS position and AdBlue data. On other firmware it is
skipped. To leave it out, add a line "hmi_module=no" to ha_mmi/action.txt. The
actions hmi_off / hmi_on switch it off and on again (docs/HMI_MODULE.md).

Undo everything: put "uninstall" in ha_mmi/action.txt and run the script again.
