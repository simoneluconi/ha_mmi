# Research notes

Background for `hamib` (the daemon on the head unit) and the `ha_mmi` Home Assistant integration:
how the car data is obtained, what it means, and what the head unit can and cannot do.

**Scope:** tested on **one Audi A4 B9, MHI2 (Tegra) head unit, firmware train
MHI2_ER_AUG22_K3346**. Other trains, other models and other equipment levels are untested; field
layouts, available data and file locations may differ.

## Confidence tags

Every finding in these notes carries one of three tags:

| Tag | Meaning |
|---|---|
| **verified on car** | observed on the running test unit: captures, command output, logs, or the owner's direct observation |
| **from firmware** | read from firmware files: scripts, configuration, strings, file lists, Java class layouts and constants. Not necessarily exercised on the car. |
| **inferred** | reasoning or general VAG/QNX knowledge, not proven on this car |

## Notes

| Note | Content |
|---|---|
| [dsitracer.md](dsitracer.md) | The stock DSITracer: how to enable it, ports 1797/1798/1800/20991, line format, argument encoding, validity flags, view options, why it is passive |
| [dsi_fields.md](dsi_fields.md) | Field meanings and enums: ClampSignal (ignition), POWERSTATE, BEMSTATE, trip computer, service intervals, DynamicVehicleInfoMidFrequent, the night-design light signal, and what the test car does not deliver |
| [power.md](power.md) | Power behaviour after ignition off, the "never keep the unit awake" rule, battery popup and chargers, and the timed wake-up (ULP) study with its warnings |
| [network.md](network.md) | LTE uplink (ALS6, `ecm0`), DNS via `confstr(_CS_RESOLVE)`, pf rules and anchors, shell tool inventory and pitfalls, 2.4 GHz hotspot |
| [security.md](security.md) | SSH opened on LTE and hotspot by the M.I.B. installer, sshd hardening, telnet, DSITracer port exposure and how to check it |
| [usb_ethernet.md](usb_ethernet.md) | USB Ethernet for development: the two usblauncher instances, the missing `0b95:772b` rule and its fix, addressing on the unit and the PC |
| [cluster_and_wireless_aa.md](cluster_and_wireless_aa.md) | Measured facts about the Virtual Cockpit Android Auto sink and wireless Android Auto through the head unit (side notes) |

The push and tunnel protocol between `hamib` and `ha_mmi` is documented in
[../PROTOCOL.md](../PROTOCOL.md).

## Ground rules used for this research

- Read-only probes first. The changes made on the unit (tracer activation, the daemon and its
  autostart, the USB Ethernet rule, SSH hardening) are documented in this repo, and each keeps a
  copy of the original file.
- Firmware was studied through text files, strings, file names and class layouts only.
- Captures contain the VIN; it is masked before anything is stored in the repo.
