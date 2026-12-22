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
| [luka-dev/qnx65-armv7-toolchain](https://github.com/luka-dev/qnx65-armv7-toolchain) | Docker image with the GCC 8.5 cross-compiler and QNX 6.5 headers/libraries used to build the head-unit binary | see that project |
| QNX 6.5 `libc.so.3` and `libsocket.so.3` | the release binary loads them **at run time from the head unit** (`/proc/boot`, `/lib`; part of the unit's firmware) | QNX (BlackBerry) |
| QNX 6.5 C library and `libsocket`, static | linked into the **static** build `daemon/out/hamib` (`make qnx`) only; that build is for your own use and is not published | QNX (BlackBerry) licence terms of the toolchain's QNX SDP files |
| M.I.B. (More Incredible Bash) | the user's green-menu toolkit that runs the SD installer; not part of this project | see the M.I.B. project |

## The HMI module

`hmi_module/` ([hmi_module/README.md](hmi_module/README.md)) is this project's own code,
GPL-3.0-or-later (SPDX headers in every file). Its technique follows two GPL-3.0 projects for
the same head units, whose authors made it public first:

| project | what the module follows | how |
|---|---|---|
| LuKa's **mib2q-carplay-rgi** (GPL-3.0) | a rewritten stock HMI Activator that falls back to the stock classes on any error; subclassed model bank and screen factory; a reused stock screen refilled with new rows; checkbox rows bound to new models; the idea of a linkage audit of a patch jar against the stock classes | pattern only; `hmi_module/tools/linkage_audit.py` is an independent Python implementation, no code copied |
| **mib-cluster-map** (GPL-3.0) | posting work to the HMI thread with `RunnableEvent`; jars of class version 46 for the unit's J9 | pattern only |

Not included, used to build the module:

| component | role | licence |
|---|---|---|
| [jxe2jar](https://github.com/luka-dev/jxe2jar) (luka-dev) | converts the user's own `/ifs/lsd.jxe` into a jar that `hmi_module/build.sh` compiles against | see that project |
| Eclipse Temurin JDK images (`eclipse-temurin:8-jdk` for `build.sh`, `eclipse-temurin:21-jdk` for `check.sh`) | the Java compiler and runtime, in Docker | GPL-2.0 with the Classpath Exception |

**No Audi/Harman code is in the module or in this repository.** The jar that `build.sh`
compiles against, a conversion of the head unit's firmware, is the user's own and is never
committed or published. `HamibMenu.jar` contains only classes compiled from `hmi_module/src/`:
the module's own, plus one class with a stock name, `de.audi.tghu.car.hmi.Activator`, written
here with the same members as the firmware's so that the HMI loads it in its place.
`hmi_module/stubs_k3346.py` and `hmi_module/tools/selftest/stubs/` contain **interoperability
stubs**: the names, signatures and modifiers of the stock classes and members the module calls,
with empty or trivial bodies written for this project, and no stock code or bytecode. They exist
so that the module can be type-checked and tested without the firmware; naming the stock
interfaces a program must call is what interoperability requires, the same approach LuKa's
GPL-3.0 projects for these head units take. The generated DSI listeners
(`hmi_module/src/local/hamib/hmi/Ha*Listener.java`) likewise copy only method names and
parameter types of the stock interfaces they must implement.

## What the release binary contains

The published binary (`dist/hamib` in a release, built by `make qnx-dynamic` as
`daemon/out/hamib-dyn` and copied as `hamib` by `make_sd`) is linked **dynamically** against the
head unit's `libc.so.3` and `libsocket.so.3` (interpreter `/usr/lib/ldqnx.so.2`; no other
library, no libm). **It contains no QNX libc or libsocket code**: the link map
(`daemon/build/qnx/hamib-dyn.map`) shows no member of `libc.a`/`libsocket.a`, and every
undefined symbol is provided by those two shared libraries of QNX 6.5.0 (the same
`libsocket.so.2` symbol version the unit's own firmware binaries use).

What is linked in:

| part | origin | licence |
|---|---|---|
| hamib's own code | `daemon/src/` | GPL-3.0-or-later |
| Mbed TLS 3.6.8 (static) | `daemon/third_party/mbedtls-3.6.8/` | Apache-2.0 |
| `crtbegin.o`, `crtend.o` (frame-info and constructor glue from GCC's `crtstuff.c`) | GCC 8.5.0 of the toolchain | GPL-3.0 with the **GCC Runtime Library Exception 3.1** (the compiled program may be distributed under any terms) |
| `libgcc.a` members `_aeabi_ldivmod.o`, `_aeabi_uldivmod.o`, `_divsi3.o`, `_udivsi3.o`, `_dvmd_tls.o`, `_udivmoddi4.o` (integer and 64-bit division), `_fixdfdi.o`, `_fixunsdfdi.o`, `_arm_addsubdf3.o` (double ↔ 64-bit integer conversion) | GCC 8.5.0 of the toolchain | GPL-3.0 with the **GCC Runtime Library Exception 3.1** |
| `crt1.o` (272 bytes of code: `_start`, which only calls `_init_libc`, `atexit`, `main` and `exit` in `libc.so.3`), `crti.o` (8 bytes) and `crtn.o` (32 bytes) (`_init`/`_fini` prologue and epilogue) | QNX 6.5 SDP startup objects in the toolchain image; every QNX executable contains them | QNX SDP terms; they are program-startup glue, not C library code |

To check a build: `arm-unknown-nto-qnx6.5.0eabi-readelf -d -l out/hamib-dyn` (NEEDED and
interpreter) and `grep -E '\.a\(' build/qnx/hamib-dyn.map` (the archive members above, plus
`libmbedtls.a`).

**Note on the static build:** `daemon/out/hamib` (`make qnx`) is a static QNX executable and
therefore contains parts of the QNX 6.5 C runtime from the toolchain. Do not publish it; use it
for your own unit only (`make_sd.sh --static`). The source code in this repository contains no
QNX code; anyone can build either binary themselves with the toolchain.

## Audi files

No Audi/VW firmware files are included. The SD installer patches the head unit's own
`lsd.sh`, `traceConfig.properties`, `usblauncher*.lua` and M.I.B.'s `sshd_config` **in place**,
with backups, and never ships replacement copies; it adds `HamibMenu.jar` (built from
`hmi_module/src/` only, see above) to the HMI's jar folder. Field names quoted in the
documentation were read from the head unit's Java class layouts for interoperability.

"Audi", "MMI" and "Virtual Cockpit" are trademarks of AUDI AG. This project is not affiliated
with or endorsed by AUDI AG, Volkswagen AG, Harman or BlackBerry/QNX.
