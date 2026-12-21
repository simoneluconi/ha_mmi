# Third-party components and notices

This project is licensed under the **GNU General Public License v3.0 or later** (see
[LICENSE](LICENSE)). It includes or uses the following third-party material.

## Included in this repository

| component | where | licence | notes |
|---|---|---|---|
| **Mbed TLS 3.6.8 (LTS)** | `daemon/third_party/mbedtls-3.6.8/` | Apache-2.0 OR GPL-2.0-or-later (dual); used here under **Apache-2.0**, which is compatible with GPL-3.0 | unmodified library sources and headers; full text in `daemon/third_party/mbedtls-3.6.8/LICENSE`. Our build configuration is `daemon/src/hamib_mbedtls_config.h` (TLS client only). |
| Let's Encrypt / ISRG root certificates | `daemon/src/ca_bundle.c` | public trust anchors published by ISRG at letsencrypt.org/certificates | ISRG Root X1, ISRG Root X2, Root YE, Root YR, embedded as PEM |

The test PKI in `daemon/tests/certs/` (keys and certificates) was generated for the tests by
`daemon/scripts/gen_test_certs.sh`. The keys are throw-away test material, not secrets.

The DSITracer captures in `daemon/tests/fixtures/` were recorded on the author's car; the VIN is
masked (`daemon/scripts/mask_capture.sh`, re-checked by the tests).

## Used at build time or at run time, not included

| component | role | licence |
|---|---|---|
| Home Assistant, `pytest-homeassistant-custom-component` | the integration runs inside Home Assistant; test framework | Apache-2.0 |
| [luka-dev/qnx65-armv7-toolchain](https://github.com/luka-dev/qnx65-armv7-toolchain) | Docker image with the GCC cross-compiler and QNX 6.5 headers/libraries used to build the head-unit binary | see that project |
| QNX 6.5 C library and `libsocket` | **statically linked into the released `hamib` binary** by that toolchain | QNX (BlackBerry) licence terms of the toolchain's QNX SDP files |
| M.I.B. (More Incredible Bash) | the user's green-menu toolkit that runs the SD installer; not part of this project | see the M.I.B. project |

**Note on binary releases:** the release binary `hamib` is a static QNX executable and therefore
contains parts of the QNX 6.5 C runtime from the toolchain. Check the redistribution terms of
those QNX files before you publish binaries. The source code in this repository contains no QNX
code; anyone can build the binary themselves with the toolchain.

## Audi files

No Audi/VW firmware files are included. The SD installer patches the head unit's own
`lsd.sh`, `traceConfig.properties`, `usblauncher*.lua` and M.I.B.'s `sshd_config` **in place**,
with backups, and never ships replacement copies. Field names quoted in the documentation were
read from the head unit's Java class layouts for interoperability.

"Audi", "MMI" and "Virtual Cockpit" are trademarks of AUDI AG. This project is not affiliated
with or endorsed by AUDI AG, Volkswagen AG, Harman or BlackBerry/QNX.
