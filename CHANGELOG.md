# Changelog

All notable changes to this repository. Versions: the repository/release version, plus the
versions of its three parts: the daemon `hamib`, the Home Assistant integration `ha_mmi`
(`manifest.json`) and the SD installer.

## 0.1.0 (unreleased): first public layout

First version of the combined repository. Status: **experimental, tested on one Audi A4 B9 with
an MHI2 head unit, firmware MHI2_ER_AUG22_K3346.**

Components:
- **hamib 0.3.2** (daemon), imported from the development repository at commit
  `6abf8eb4fd12bd345de5ae36f57f7837fbbe0857` ("0.3.2: drive-capture sensors, hold:<ms> debounce;
  fast parallel test runner"). Changes for publication: placeholder push URL in the example
  config and the docs, paths adapted to this layout.
  - 0.3.2: sensors from the first driving captures (turn signals with a `hold:1500` debounce,
    current gear, speed-above-threshold, per-wheel tyre pressure/temperature/state), the `hold:<ms>`
    map transform, parallel e2e test runner.
  - 0.3.1: ignition flap filtering, tunnel allowed with an unknown ignition, no push loop on
    re-issued commands, network retries of the final push (up to 60 s, max 90 s).
  - 0.3.0: own DNS client, event-driven pushes with coalescing, HTTPS keep-alive, ClampSignal
    (terminal 15) as the ignition signal, `@slow` sensors.
- **ha_mmi 0.2.0** (Home Assistant integration "MMI Bridge"), imported from the development
  repository at commit `efff1e3eb3f8af9cd144e72ce14be361e3345033`. Changes for publication:
  `documentation`/`issue_tracker` in `manifest.json` (placeholders until the repository is
  published), neutral example IP in the options error text.
- **SD installer 0.1.0** (new): installs, updates, checks and removes the bridge from the M.I.B.
  green menu, without Ethernet or SSH. Patches the unit's own `lsd.sh` and
  `traceConfig.properties` in place with backups and validation (`ksh -n`), idempotent, logs to
  the card, prints `ALL OK` / `FAILED: ...`. Actions: install, uninstall, status, disable,
  enable, check; extras: usb_eth_install / usb_eth_restore (ASIX AX88772B USB Ethernet), diag,
  ssh_harden / ssh_unharden (key-only M.I.B. sshd). Sandbox test suite.
- **Decoder tools**: `dsi_sensors.py` accepts the full hamib map syntax (`@slow`, `na_le`,
  `na_ge`, `b64`, `hold`) and refuses VIN methods; tests use the VIN-masked fixtures.
- Documentation: install guide, how it works, sensors (generated from the map), protocol,
  security, troubleshooting, development, extras, research notes.
