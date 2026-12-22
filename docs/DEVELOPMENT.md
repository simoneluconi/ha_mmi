# Development

## Repository layout

```
custom_components/ha_mmi/   Home Assistant integration "MMI Bridge" (HACS installs this folder)
custom_components/__init__.py   test-harness helper only (not installed)
tests/, tests_standalone/   integration tests (pytest-homeassistant-custom-component / plain Python)
daemon/                     hamib, the C daemon for the head unit
  src/                      sources; mbedTLS config in src/hamib_mbedtls_config.h
  third_party/mbedtls-3.6.8/  vendored mbedTLS 3.6.8 LTS (Apache-2.0, see its LICENSE)
  conf/ha_sensors.map       THE sensor map (the only copy in the repo)
  conf/*.example.conf       example configuration and runtime settings
  deploy/start.sh           boot starter installed on the unit
  tests/                    unit tests (C), end-to-end tests (Python), VIN-masked fixtures, test PKI
  scripts/                  docker builds, test-certificate generator, capture masking
hmi_module/                 the HMI module HamibMenu.jar (Java, K3346; see hmi_module/README.md)
  src/, tests/              sources; offline tests run by check.sh
  check.sh, stubs_k3346.py  offline check against interoperability stubs (Docker JDK; CI)
  build.sh, tools/          real build against your own converted lsd.jar, linkage audit, jar writer
  build/                    build output (git-ignored): HamibMenu.jar, .sha256, linkage_audit.txt
sd_installer/               the SD card for the M.I.B. green menu
  mod/command.sh, mod/custom.sh   launchers
  ha_mmi/scripts/           main.sh (dispatcher, install/uninstall/status/...), lib.sh, extras.sh
  ha_mmi/action.txt, usb_eth_ids.txt, hamib/hamib.conf.example, README.txt
  make_sd.sh, make_sd.ps1   assemble dist/sd_installer/ and dist/sd_installer.zip
  tests/sandbox_test.sh     runs the installer against a fake unit file tree
tools/decoder/              DSITracer parser, reference map implementation, firmware class dumper
tools/gen_sensors_md.py     generates docs/SENSORS.md from the map
docs/                       user and developer documentation; docs/research/ = research notes
dist/                       build output (git-ignored): hamib, HamibMenu.jar, sd_installer/, sd_installer.zip
```

## The daemon

Build environment: Linux/WSL with `make`, `gcc`, `python3` for the host build and tests; Docker
for the QNX cross-build. On Windows without make/gcc, the scripts run everything in containers.

| command (in `daemon/`) | result |
|---|---|
| `make host` | `build/host/hamib` (host build, for tests and offline `parse`) |
| `make test` | host build + unit tests + end-to-end tests |
| `make test-quick` | unit tests + a smoke subset of the e2e tests with scaled timers |
| `sh scripts/docker_test.sh` | `make test` inside the `gcc:14` image |
| `make qnx-dynamic` / `sh scripts/build_qnx.sh dynamic` | `out/hamib-dyn`: stripped QNX 6.5 armv7 binary, dynamically linked against the unit's `libc.so.3` and `libsocket.so.3`; **the release binary** (no QNX libc code inside, see [THIRD_PARTY.md](../THIRD_PARTY.md)) |
| `make qnx` / `sh scripts/build_qnx.sh` | `out/hamib`: static, stripped QNX 6.5 armv7 binary (embeds QNX libc code: own use only, never published) |

The QNX toolchain image is built once from
[luka-dev/qnx65-armv7-toolchain](https://github.com/luka-dev/qnx65-armv7-toolchain):

```sh
git clone https://github.com/luka-dev/qnx65-armv7-toolchain
cd qnx65-armv7-toolchain
docker build --platform=linux/amd64 --target env-8.5 -t qnx65-armv7-toolchain:8.5 .
```

Tests (`make test`): `tests/unit_tests.c` (DSI parser, map grammar and transforms, the masked
captures through the real map, push bodies, commands, persistence, JSON, HTTP, WebSocket, DNS,
settings) and `tests/e2e.py` (a fake Home Assistant over HTTPS + WebSocket, fake DNS, fake
DSITracer and an echo "sshd": TLS acceptance/rejection, pins, pushes, keep-alive, ignition rules,
tunnel, control socket, recorder). Details and every configuration key: [daemon/README.md](../daemon/README.md).

Useful offline: `build/host/hamib -c conf/hamib.example.conf -m conf/ha_sensors.map parse tests/fixtures/drive1.txt`
runs a capture through the map and prints the values and the push body.

## The integration

Python 3.14 and Linux (Home Assistant imports `fcntl`; WSL works):

```sh
uv venv -p 3.14 .venv && . .venv/bin/activate
uv pip install pytest-homeassistant-custom-component==0.13.375
# the plugin does not pin the bluetooth stack; match Home Assistant 2026.10:
uv pip install habluetooth==7.1.2 bleak==3.0.2 bluetooth-auto-recovery==1.6.4
python -m pytest          # tests/, tests_standalone/ and tools/decoder/ (see pyproject.toml)
```

`python tests_standalone/test_protocol.py` runs the protocol tests anywhere (no Home Assistant).

### Brand images

`custom_components/ha_mmi/brand/` holds the integration's icon (`icon.png` 256×256,
`icon@2x.png` 512×512 and `dark_` variants for dark themes). Home Assistant 2026.x serves the
`brand/` folder of a custom integration itself (`logo.png` falls back to `icon.png`), so the
device and integration pages show it without the central brands repository. The artwork is
original (a house with a generic car, no car-maker marks) and is drawn by
`tools/make_brand_icons.py` (Pillow); change the script, not the PNGs.

Older Home Assistant versions only load brand images from
[home-assistant/brands](https://github.com/home-assistant/brands). To submit them there: fork it, add `custom_integrations/ha_mmi/icon.png`, `icon@2x.png`,
`dark_icon.png`, `dark_icon@2x.png` (same files; PNG, transparent background, trimmed, square
icons 256/512 px), check them with the repository's own validation (`script/validate` or its CI),
and open a pull request titled "Add ha_mmi (MMI Bridge)". The domain must match `manifest.json`.

## The SD installer

The scripts run on the head unit's `/bin/ksh` (pdksh): POSIX subset, no `local`, no arrays, no
`wc`/`tr`/`date`/`tar`; `sed`/`awk` come from `/mnt/app/armle/usr/bin`. Every unit path goes
through `$R` (`HA_MMI_ROOT`), so the same scripts run against a sandbox copy of the unit.

```sh
sh -n sd_installer/mod/*.sh sd_installer/ha_mmi/scripts/*.sh
sh sd_installer/tests/sandbox_test.sh            # mksh, ksh or bash; or name a shell: dash, mksh
SANDBOX_TOOLS=busybox sh sd_installer/tests/sandbox_test.sh dash   # busybox awk/sed/grep
```

The sandbox test builds a fake unit (`lsd.sh`, `traceConfig.properties`, usblauncher configs,
M.I.B. `sshd_config` with a fake `sshd -t`, the HMI's `jars/` folder and a sparse
`/ifs/lsd.jxe` of the K3346 size) from synthetic stand-ins and runs: install, re-install
(idempotency), both launchers, sourcing the launcher, status/disable/enable/check, uninstall
(back to the originals), uninstall twice, install after uninstall, a unit set up by hand, a
pre-existing tracer marker, duplicate lines, refusals that must leave the unit untouched, and
the extras. For the HMI module (a stand-in jar on the card): install with `/mnt/app` remounted
and restored, an update that keeps the user's `hmi.conf` and the previous jar, `hmi_off` /
`hmi_on`, `status` (cksum, firmware match, start line of the module log, coordinates hidden),
uninstall (jar moved to `jars_off/`), and the skips: another `lsd.jxe` size, no `lsd.jxe`,
`hmi_module=no` in `action.txt` (also before the action, with CRLF), no jar on the card. To test against copies of **your own** unit's files (never commit them), set
`UNIT_LSD_SH`, `UNIT_TRACE_ORIG`, `UNIT_USBL_MAIN`, `UNIT_USBL_OTG` and optionally the
hand-patched references `UNIT_LSD_SH_REF`, `UNIT_TRACE_REF`, `UNIT_USBL_REF` (see the script header).

### Building the SD card folder

```sh
cd daemon && make qnx-dynamic && cd ..  # or: sh daemon/scripts/build_qnx.sh dynamic
STOCK_JAR=/path/to/lsd.jar sh hmi_module/build.sh   # the HMI module (hmi_module/README.md)
sh sd_installer/make_sd.sh              # or: powershell -File sd_installer\make_sd.ps1
```

Result: `dist/hamib`, `dist/HamibMenu.jar`, `dist/sd_installer/` (ready to copy to a card) and
`dist/sd_installer.zip`. The module jar comes from `hmi_module/build/HamibMenu.jar`, or from
`--hmi-jar <path>` / `-HmiJar <path>` (for example a release's `HamibMenu.jar`, if you do not
have a converted `lsd.jar`); `--no-hmi` / `-NoHmi` makes a card without it. `make_sd` checks that
the jar holds only `de/audi/tghu/car/hmi/Activator.class` and `local/hamib/hmi/` classes.
By default `make_sd` takes the dynamic `daemon/out/hamib-dyn` (installed as `hamib` on the card);
`make_sd.sh --static` / `make_sd.ps1 -Static` takes the static `daemon/out/hamib` instead (for
your own unit only: it contains QNX libc code).
`make_sd` refuses a binary that is not a 32-bit ARM ELF and text files with CR line endings, and
never includes a `hamib.conf`.

## Decoder tools

In `tools/decoder/` (Python 3.8+, standard library only):

- `dsi_parse.py <capture>`: pretty-prints a capture (`--updates`, `--grep Kombi`), VIN masked;
- `dsi_sensors.py <map> <capture> [--final]`: the reference implementation of the map: sensor
  changes over time, or the final state. It accepts the full hamib map syntax;
- `j9_romdump.py <lsd.jxe> <class-prefix>`: dumps field layouts, constants and listener methods
  from the HMI's Java image (pull `lsd.jxe` from your own unit; it is not in this repository);
- `test_dsi_parse.py`: unit tests (also collected by pytest).

## Capturing

To find new sensors you need captures of the tracer stream:
- with SSH on the unit: `telnet 127.0.0.1 1798` (or a small `nc`-like tool) and save the output;
- without SSH: `hamib record [DIR]` writes the stream to the SD card (8.3 file names, rotation,
  `hamib record --stop`), see [daemon/README.md](../daemon/README.md).

**Captures contain the VIN** (base64, in `updateVINData`). Before a capture goes anywhere near the
repository, mask it: `sh daemon/scripts/mask_capture.sh <capture> <out>`. The e2e test re-checks
every fixture. Raw captures (`capture*.txt`, `*.raw.txt`) are git-ignored except the masked
fixtures.

Connect as early as possible after the MMI starts: the HMI subscribes its car data in the
start-up burst, and the tracer does not replay values to a late client. Opening MMI screens (Car → vehicle status, service, tyre pressure, climate, trip computer pages)
adds no subscription, but it lets you compare the values on screen with the stream, and the tyre
values arrived on the test car with the tyre menu open.

## Adding a sensor

1. Find the method and field in a capture (`dsi_parse.py capture.txt --updates --grep <Iface>`);
   look up the struct layout with `j9_romdump.py` (field order = declaration order).
2. Add a line to `daemon/conf/ha_sensors.map`:

   ```
   <Interface>Listener#<method> <field-path>[?<guard>] <sensor_id> <transforms> <unit|-> <device_class|-> <icon|-> <Name> [@slow] [@diag]
   ```

   Use guards on value-state and unit fields (e.g. `1?0=1&2=0`), so a changed MMI unit setting can
   never produce a wrong number. Grammar and transforms: [tools/decoder/README.md](../tools/decoder/README.md#sensor-map-ha_sensorsmap).
   If the interface is not traced yet, its `=full` line must be enabled in `traceConfig.properties`
   (add it to `TRACE_KEYS` in `sd_installer/ha_mmi/scripts/lib.sh`).
3. Check it offline: `python -I tools/decoder/dsi_sensors.py daemon/conf/ha_sensors.map <capture>`
   and `hamib parse`.
4. Add a confidence note to `CONFIDENCE` in `tools/gen_sensors_md.py` and regenerate:
   `python -I tools/gen_sensors_md.py > docs/SENSORS.md`.
5. Run the tests (the unit tests run every fixture through the map).

Never map the VIN; the map loader refuses `updateVIN*` methods anyway. Prefer no sensor over a
wrong one: enable a field only after a capture proves its meaning.

## Releases

Build outputs are never committed (`dist/`, `daemon/out/`, `daemon/build/`, `hmi_module/build/`
and every `*.jar` are git-ignored). For a release:

1. Update `CHANGELOG.md`, the versions (`daemon/src/util.h` `HAMIB_VERSION`,
   `custom_components/ha_mmi/manifest.json` `version`, `HA_MMI_VERSION` in
   `sd_installer/ha_mmi/scripts/lib.sh`, `MENU_VERSION` in
   `hmi_module/src/local/hamib/hmi/HaCarUi.java` when the module changes), run all tests.
2. Build: `sh daemon/scripts/build_qnx.sh dynamic`, `STOCK_JAR=... sh hmi_module/build.sh`
   (linkage audit: 0 errors), then `sh sd_installer/make_sd.sh` (never `--static` for a
   release: the static binary contains QNX libc code). The build prints NEEDED: only
   `libsocket.so.3` and `libc.so.3`, interpreter `/usr/lib/ldqnx.so.2`. A module that changed
   is tested in a car before the release ([HMI_MODULE.md](HMI_MODULE.md)).
3. Tag (`git tag v0.x.y`) and create a GitHub release for the tag; **attach
   `dist/sd_installer.zip`, `dist/hamib` and `dist/HamibMenu.jar`** (users download the zip;
   HACS installs the integration from the tag). Add the SHA-256 of the three files, and the
   jar's `cksum` (what the `status` action shows), to the release notes.

## Continuous integration

`.github/workflows/tests.yml` runs, on every push and pull request: the integration tests, the
decoder tests, a check that `docs/SENSORS.md` matches the output of `tools/gen_sensors_md.py`,
the daemon host build with unit and e2e tests, the installer lint + sandbox tests (mksh, and
dash with busybox awk/sed/grep), and the HMI module's `check.sh` (compiled against the stubs in
the public `eclipse-temurin:21-jdk` image; all module tests). It needs no secrets, builds no
QNX binary and no `HamibMenu.jar` (`build.sh` needs a firmware conversion, which is never in
the repository).
