# hamib: Audi MHI2 -> Home Assistant bridge
#
#   make host       host (Linux/WSL) build          -> build/host/hamib
#   make test       host build + unit tests + end-to-end tests (needs python3), the full gate
#   make test-quick unit tests + smoke e2e subset with scaled timers, for iteration
#   make qnx        QNX 6.5 armle-v7 build in the qnx65-armv7-toolchain:8.5 Docker image
#                   -> out/hamib (static, stripped)   see scripts/build_qnx.sh
#   make clean
#
# On Windows without make/gcc: sh scripts/docker_test.sh  (runs "make test" in gcc:14)
#
# Inside the toolchain container scripts/build_qnx.sh runs:
#   make TARGET=qnx CROSS=arm-unknown-nto-qnx6.5.0eabi- qnx-binary

TARGET ?= host
CROSS ?=
CC := $(CROSS)gcc
AR := $(CROSS)ar
STRIP := $(CROSS)strip
OUT := build/$(TARGET)
MBED := third_party/mbedtls-3.6.8

# The config needs a unique name: build_info.h includes it with quotes, so "mbedtls_config.h"
# would silently pick mbedTLS's own default config sitting next to build_info.h.
CPPFLAGS := -Isrc -I$(MBED)/include -DMBEDTLS_CONFIG_FILE='"hamib_mbedtls_config.h"'
WARN := -Wall -Wextra -Wshadow -Wstrict-prototypes -Wformat=2 -Wno-unused-parameter
CFLAGS ?= -Os -g
CFLAGS += -std=gnu99 -ffunction-sections -fdata-sections
LDFLAGS := -Wl,--gc-sections
LDLIBS := -lm
ifeq ($(TARGET),qnx)
  # Tegra 3 = Cortex-A9; QNX 6.5 keeps sockets/resolver in libsocket. Fully static binary.
  CFLAGS += -march=armv7-a -mtune=cortex-a9
  LDFLAGS += -static
  LDLIBS += -lsocket
else
  CFLAGS += -pthread
  LDLIBS += -pthread
endif

SRC := src/util.c src/log.c src/conf.c src/dsi.c src/map.c src/json.c src/car.c src/http.c \
       src/net.c src/ca_bundle.c src/record.c src/ws.c src/tunnel.c src/dns.c
OBJ := $(SRC:src/%.c=$(OUT)/%.o)
HDR := $(wildcard src/*.h)

MBED_SRC := $(wildcard $(MBED)/library/*.c)
MBED_OBJ := $(MBED_SRC:$(MBED)/library/%.c=$(OUT)/mbedtls/%.o)

all: $(OUT)/hamib
host: $(OUT)/hamib

$(OUT)/%.o: src/%.c $(HDR) | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -c -o $@ $<

$(OUT)/mbedtls/%.o: $(MBED)/library/%.c src/hamib_mbedtls_config.h | $(OUT)/mbedtls
	$(CC) $(CPPFLAGS) $(CFLAGS) -c -o $@ $<

$(OUT)/libmbedtls.a: $(MBED_OBJ)
	rm -f $@
	$(AR) rcs $@ $^

$(OUT)/hamib: $(OBJ) $(OUT)/main.o $(OUT)/libmbedtls.a
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(OBJ) $(OUT)/main.o $(OUT)/libmbedtls.a $(LDLIBS)

$(OUT)/unit_tests: tests/unit_tests.c $(OBJ) $(OUT)/libmbedtls.a $(HDR) | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) $(LDFLAGS) -o $@ tests/unit_tests.c $(OBJ) $(OUT)/libmbedtls.a $(LDLIBS)

$(OUT) $(OUT)/mbedtls:
	mkdir -p $@

test: $(OUT)/hamib $(OUT)/unit_tests
	$(OUT)/unit_tests tests/fixtures
	python3 -B tests/e2e.py $(OUT)/hamib

# fast iteration: unit tests + a smoke subset of the e2e scenarios with scaled timers
test-quick: $(OUT)/hamib $(OUT)/unit_tests
	$(OUT)/unit_tests tests/fixtures
	HAMIB_E2E_TIME_SCALE=0.25 python3 -B tests/e2e.py --only fixtures,tls,events,flap $(OUT)/hamib

# used by scripts/build_qnx.sh inside the toolchain container
qnx-binary: $(OUT)/hamib
	mkdir -p out
	$(STRIP) -o out/hamib $(OUT)/hamib

qnx:
	sh scripts/build_qnx.sh

clean:
	rm -rf build

.PHONY: all host test test-quick qnx qnx-binary clean
