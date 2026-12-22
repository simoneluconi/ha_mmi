/* hamib unit tests: parser, map, transforms, payloads, JSON, HTTP, WebSocket, persistence.
 * Usage: unit_tests <fixtures dir>   (run from the repo root: uses conf/ha_sensors.map) */
#include "car.h"
#include "conf.h"
#include "control.h"
#include "dns.h"
#include "dsi.h"
#include "extra.h"
#include "http.h"
#include "json.h"
#include "location.h"
#include "log.h"
#include "map.h"
#include "reboot.h"
#include "tunnel.h"
#include "util.h"
#include "ws.h"

#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int g_fail, g_count;

#define CHECK(c) do { g_count++; if (!(c)) { g_fail++; fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)
#define CHECK_STR(a, b) do { const char *a_ = (a), *b_ = (b); g_count++; \
    if (strcmp(a_, b_) != 0) { g_fail++; fprintf(stderr, "FAIL %s:%d: \"%s\" != \"%s\"\n", __FILE__, __LINE__, a_, b_); } } while (0)

static struct map g_map;
static struct car g_car;

static void feed(struct car *c, const char *line)
{
    car_line(c, line, strlen(line));
}

static const char *val(struct car *c, const char *id)
{
    int i;
    for (i = 0; i < c->map->n; i++)
        if (strcmp(c->map->s[i].id, id) == 0)
            return c->st[i].v.t == JT_NONE ? "(none)" : c->st[i].v.t == JT_NULL ? "null" : c->st[i].v.s;
    return "(no such sensor)";
}

/* ------------------------------------------------------------------ dsi */
static void test_dsi(void)
{
    const char *l1 = "27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCShortTermGeneral#140401|"
                     "{org.dsi.ifc.carkombi.BCShortTermGeneralData:{org.dsi.ifc.global.CarBCDistance:1:4624971637328130867:0}:"
                     "{org.dsi.ifc.global.CarBCSpeed:1:1090519040:0}:{org.dsi.ifc.global.CarBCTime:1:123}}|int:1";
    struct dsi_line l;
    struct dsi_val v;
    int path[4];
    CHECK(dsi_parse_line(l1, strlen(l1), &l) == 0);
    CHECK(l.nargs == 2 && l.valid && l.ms == 140401);
    CHECK(l.iface_short.n == 19 && memcmp(l.iface_short.p, "DSICarKombiListener", 19) == 0);
    path[0] = 1; path[1] = 1;
    CHECK(dsi_path(l.arg[0], path, 2, &v) == 0 && v.kind == DSI_SCALAR && v.v.n == 10 &&
          memcmp(v.v.p, "1090519040", 10) == 0);
    path[0] = 2; path[1] = 1;
    CHECK(dsi_path(l.arg[0], path, 2, &v) == 0 && v.v.n == 3 && memcmp(v.v.p, "123", 3) == 0);
    path[0] = 3;
    CHECK(dsi_path(l.arg[0], path, 1, &v) == -1);
    path[0] = 0;
    CHECK(dsi_path(l.arg[0], path, 1, &v) == 0 && v.kind == DSI_BLOCK);

    CHECK(dsi_parse_line("TelnetAppender v1.0 (1 active connections)", 42, &l) == -1);
    CHECK(dsi_parse_line("", 0, &l) == -1);
    {
        const char *s = "5#x.DSIFooListener#updateBar#1|$|int:2";
        CHECK(dsi_parse_line(s, strlen(s), &l) == 0 && !l.valid);
    }
    {
        const char *s = "5#x.DSIFooListener#updateBar#1|{a.B:1:{c.D:2";
        CHECK(dsi_parse_line(s, strlen(s), &l) == -1); /* truncated */
    }
    {
        const char *s = "0#x.DSIFoo#setNotification#47003|{int[]:12:13}|int:5";
        CHECK(dsi_parse_line(s, strlen(s), &l) == 0 && l.valid && l.nargs == 2);
        path[0] = 1;
        CHECK(dsi_path(l.arg[0], path, 1, &v) == 0 && v.v.n == 2 && memcmp(v.v.p, "13", 2) == 0);
        CHECK(dsi_path(l.arg[1], path, 0, &v) == 0 && v.kind == DSI_SCALAR && v.type.n == 3);
    }
    {
        int p[DSI_MAX_DEPTH];
        CHECK(dsi_parse_path("-", p, DSI_MAX_DEPTH) == 0);
        CHECK(dsi_parse_path("0.12.3", p, DSI_MAX_DEPTH) == 3 && p[1] == 12);
        CHECK(dsi_parse_path("1.x", p, DSI_MAX_DEPTH) == -1);
    }
}

/* ------------------------------------------------------------------ map + transforms */
static void test_map(void)
{
    struct map *m = malloc(sizeof *m);
    struct car *c = malloc(sizeof *c);
    char err[200];
    map_init(m);
    CHECK(map_add_line(m, "# comment", err, sizeof err) == 0);
    CHECK(map_add_line(m, "   ", err, sizeof err) == 0);
    CHECK(map_add_line(m, "DSICarKombiListener#updateBCTankLevel1 1?0=1 fuel int % - mdi:fuel Fuel level", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateX 1 a float_bits|recip:100|round:1 km/L - - Cons", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateY 1?0=2,3 due int|neg_if:0=3 km distance - Due", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateZ 0 sel enum:1=P,2=R - enum - Gear", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateZ 1 lamp bool - light - Lamp", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateW 0?1=1 multi int - - - Multi", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateW 0?1=0 multi int|scale:10 - - - Multi", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateV 4.0?4.0=1,2 ign enum:2=ON,1=OFF - power - Ignition", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateD 0 dbl double_bits|offset:-0.5|scale:2 - - - D", err, sizeof err) == 1);
    CHECK(map_add_line(m, "DSICarKombiListener#updateB - b bool - - - B", err, sizeof err) == 1);
    /* errors */
    CHECK(map_add_line(m, "DSICarVehicleStatesListener#updateVINData - vin raw - - - VIN", err, sizeof err) == -1);
    CHECK(map_add_line(m, "Foo#bar 1 x nope - - - X", err, sizeof err) == -1);
    CHECK(map_add_line(m, "Foo#bar 1 x int", err, sizeof err) == -1);
    CHECK(map_add_line(m, "Foo#bar 1?0 x int - - - X", err, sizeof err) == -1);
    CHECK(map_add_line(m, "Foo#bar 1 x-y int - - - X", err, sizeof err) == -1);
    map_finish(m, "ign");
    CHECK(m->n == 9 && m->nd == 10);
    CHECK(m->ign >= 0 && strcmp(m->s[m->ign].id, "ign") == 0);
    CHECK(m->s[m->ign].binary && m->s[4].binary && !m->s[3].binary && m->s[3].is_enum);

    car_init(c, m);
    feed(c, "27#a.DSICarKombiListener#updateBCTankLevel1#1|{a.BCTankLevel:1:60}|int:1");
    CHECK_STR(val(c, "fuel"), "60");
    feed(c, "27#a.DSICarKombiListener#updateBCTankLevel1#1|{a.BCTankLevel:0:60}|int:1");
    CHECK_STR(val(c, "fuel"), "null"); /* guard fails, no other line: unavailable */
    feed(c, "27#a.DSICarKombiListener#updateBCTankLevel1#1|{a.BCTankLevel:1:59}|int:2");
    CHECK_STR(val(c, "fuel"), "null"); /* invalid update */
    feed(c, "27#a.DSICarKombiListener#updateBCTankLevel1#1|{a.BCTankLevel:1:59}|int:1");
    CHECK_STR(val(c, "fuel"), "59");
    /* 15.2 km/l as l/100km: float bits of 6.5789 */
    feed(c, "1#a.DSICarKombiListener#updateX#1|{a.X:1:1087541084:0}|int:1"); /* 6.58 -> 15.2 */
    CHECK_STR(val(c, "a"), "15.2");
    feed(c, "1#a.DSICarKombiListener#updateX#1|{a.X:1:0:0}|int:1");         /* 0 -> recip: null */
    CHECK_STR(val(c, "a"), "null");
    feed(c, "1#a.DSICarKombiListener#updateY#1|{a.Y:3:800:0}|int:1");
    CHECK_STR(val(c, "due"), "-800");
    feed(c, "1#a.DSICarKombiListener#updateY#1|{a.Y:2:800:0}|int:1");
    CHECK_STR(val(c, "due"), "800");
    feed(c, "1#a.DSICarKombiListener#updateZ#1|{a.Z:2:1}|int:1");
    CHECK_STR(val(c, "sel"), "R");
    CHECK_STR(val(c, "lamp"), "true");
    feed(c, "1#a.DSICarKombiListener#updateZ#1|{a.Z:9:0}|int:1");
    CHECK_STR(val(c, "sel"), "9"); /* unmapped enum passes through */
    CHECK_STR(val(c, "lamp"), "false");
    CHECK(c->st[3].v.t == JT_NUM || c->st[3].v.t == JT_STR);
    feed(c, "1#a.DSICarKombiListener#updateW#1|{a.W:7:1}|int:1");
    CHECK_STR(val(c, "multi"), "7");
    feed(c, "1#a.DSICarKombiListener#updateW#1|{a.W:7:0}|int:1");
    CHECK_STR(val(c, "multi"), "70");
    feed(c, "1#a.DSICarKombiListener#updateW#1|{a.W:7:5}|int:1");
    CHECK_STR(val(c, "multi"), "null");
    /* double bits 170295.0 -> (x-0.5)*2 */
    feed(c, "1#a.DSICarKombiListener#updateD#1|{a.D:4685091304483323904}|int:1");
    CHECK_STR(val(c, "dbl"), "340589");
    feed(c, "1#a.DSICarKombiListener#updateB#1|boolean:1|int:1");
    CHECK_STR(val(c, "b"), "true");
    feed(c, "1#a.DSICarKombiListener#updateB#1|$|int:1");
    CHECK_STR(val(c, "b"), "null");

    /* ignition from view options */
    CHECK(c->ignition == -1);
    {
        const char *on = "1#a.DSICarKombiListener#updateV#1|{a.V:0:0:0:0:{g.O:2:0}}|int:1";
        CHECK(car_line(c, on, strlen(on)) & CAR_IGNITION);
        CHECK(c->ignition == 1);
    }
    {
        const char *off = "1#a.DSICarKombiListener#updateV#1|{a.V:0:0:0:0:{g.O:1:2}}|int:1";
        CHECK(car_line(c, off, strlen(off)) & CAR_IGNITION);
        CHECK(c->ignition == 0);
        CHECK((car_line(c, off, strlen(off)) & CAR_IGNITION) == 0); /* no change */
    }
    {
        const char *odd = "1#a.DSICarKombiListener#updateV#1|{a.V:0:0:0:0:{g.O:0:0}}|int:1";
        car_line(c, odd, strlen(odd));
        CHECK(c->ignition == 0); /* null does not flip the ignition */
    }

    /* round / number formatting (own floor/isfinite, no libm since 0.3.3) */
    map_init(m);
    CHECK(map_add_line(m, "K#updateR - r2 int|scale:0.001|round:2 - - - R2", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateR - r0 int|scale:0.001|round:0 - - - R0", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateR - big int|scale:1000 - - - Big", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateR - x int|round:10 - - - X", err, sizeof err) == -1);
    map_finish(m, "");
    car_init(c, m);
    feed(c, "1#a.K#updateR#1|int:1234|int:1");
    CHECK_STR(val(c, "r2"), "1.23");
    CHECK_STR(val(c, "r0"), "1");
    feed(c, "1#a.K#updateR#1|int:-1234|int:1");
    CHECK_STR(val(c, "r2"), "-1.23"); /* floor(-123.4 + 0.5) */
    CHECK_STR(val(c, "r0"), "-1");
    feed(c, "1#a.K#updateR#1|int:-400|int:1");
    CHECK_STR(val(c, "r0"), "0"); /* no "-0" */
    feed(c, "1#a.K#updateR#1|int:2500|int:1");
    CHECK_STR(val(c, "r0"), "3");
    CHECK_STR(val(c, "r2"), "2.5");
    feed(c, "1#a.K#updateR#1|int:99999999999|int:1");
    CHECK_STR(val(c, "big"), "99999999999000"); /* integral below 1e15: %lld */
    CHECK_STR(val(c, "r0"), "100000000");
    feed(c, "1#a.K#updateR#1|int:2000000000000|int:1");
    CHECK_STR(val(c, "big"), "2e+15"); /* from 1e15 on: %.10g */
    feed(c, "1#a.K#updateR#1|int:123456789|int:1");
    CHECK_STR(val(c, "big"), "123456789000");
    free(c);
    free(m);
}

static void test_value_truth(void)
{
    struct value v;
    v.t = JT_STR;
    strcpy(v.s, "ON");
    CHECK(value_truth(&v) == 1);
    strcpy(v.s, "OFF");
    CHECK(value_truth(&v) == 0);
    strcpy(v.s, "maybe");
    CHECK(value_truth(&v) == -1);
    v.t = JT_NUM;
    strcpy(v.s, "0");
    CHECK(value_truth(&v) == 0);
    v.t = JT_NULL;
    v.s[0] = 0;
    CHECK(value_truth(&v) == -1);
}

/* ------------------------------------------------------------------ captures + real map */
static int feed_file(struct car *c, const char *path, int *ign_changes)
{
    FILE *f = fopen(path, "rb");
    char *line = malloc(65536);
    *ign_changes = 0;
    if (!f || !line) {
        fprintf(stderr, "cannot open %s\n", path);
        free(line);
        if (f)
            fclose(f);
        return -1;
    }
    while (fgets(line, 65536, f)) {
        size_t n = strlen(line);
        while (n && (line[n - 1] == '\n' || line[n - 1] == '\r'))
            line[--n] = 0;
        if (car_line(c, line, n) & CAR_IGNITION)
            (*ign_changes)++;
    }
    fclose(f);
    free(line);
    return 0;
}

static void test_captures(const char *dir)
{
    char path[512], err[300];
    int ch;
    CHECK(map_load(&g_map, "conf/ha_sensors.map", "", err, sizeof err) == 0);
    if (g_map.n == 0) {
        fprintf(stderr, "map: %s\n", err);
        return;
    }
    CHECK(g_map.ign >= 0 && strcmp(g_map.s[g_map.ign].id, "ignition") == 0);

    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/capture1.txt", dir);
    CHECK(feed_file(&g_car, path, &ch) == 0);
    CHECK(ch == 0 && g_car.ignition == -1); /* no DSIPowerManagement in the early captures */
    CHECK_STR(val(&g_car, "odometer"), "170295");
    CHECK_STR(val(&g_car, "range"), "520");
    CHECK_STR(val(&g_car, "fuel_level"), "60");
    CHECK_STR(val(&g_car, "trip_short_distance"), "15.6");
    CHECK_STR(val(&g_car, "trip_long_avg_speed"), "38");
    CHECK_STR(val(&g_car, "trip_short_avg_consumption"), "15.2");
    CHECK_STR(val(&g_car, "oil_change_due_km"), "-800");
    CHECK_STR(val(&g_car, "inspection_due_km"), "11200");
    CHECK_STR(val(&g_car, "gear_selector"), "P");
    CHECK_STR(val(&g_car, "ignition"), "(none)");
    CHECK_STR(val(&g_car, "oil_refill_volume"), "1"); /* refillVolume 8 x 0.125 l */
    CHECK_STR(val(&g_car, "climate_ac"), "(no such sensor)"); /* NOT_EXISTING: disabled */
    CHECK(g_car.lines_bad <= 1); /* the banner */

    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/capture_long.txt", dir);
    CHECK(feed_file(&g_car, path, &ch) == 0);
    CHECK(g_car.ignition == -1);
    CHECK_STR(val(&g_car, "ignition_reason"), "kl15_off");

    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/capture2_engine.txt", dir);
    CHECK(feed_file(&g_car, path, &ch) == 0);
    CHECK(ch == 0);
    CHECK_STR(val(&g_car, "fuel_level"), "59");

    /* DSIPowerManagement ClampSignal: ignition off -> on inside capture6 */
    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/capture6_lightswitch.txt", dir);
    CHECK(feed_file(&g_car, path, &ch) == 0);
    CHECK(ch == 2 && g_car.ignition == 1); /* unknown -> off -> on */
    CHECK_STR(val(&g_car, "ignition"), "true");
    CHECK_STR(val(&g_car, "clamp_s"), "true");
    CHECK_STR(val(&g_car, "mmi_power_state"), "on");
    CHECK_STR(val(&g_car, "lights_on"), "false");

    /* night design = lights, selector and brake from capture5 */
    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/capture5_lights.txt", dir);
    CHECK(feed_file(&g_car, path, &ch) == 0);
    CHECK_STR(val(&g_car, "lights_on"), "true");
    CHECK_STR(val(&g_car, "gear_selector"), "S");
    CHECK_STR(val(&g_car, "brake_pressed"), "true");
    CHECK_STR(val(&g_car, "climate_on"), "true");
    {
        int i, binary = -1;
        for (i = 0; i < g_map.n; i++)
            if (strcmp(g_map.s[i].id, "lights_on") == 0)
                binary = g_map.s[i].binary;
        CHECK(binary == 1);
    }
}

/* ------------------------------------------------------------------ push body + commands */
static int hook_calls;
static struct cmd_info hook_ci;
static int test_hook(void *ctx, const char *id, const char *type, const struct cmd_info *ci)
{
    (void)ctx;
    (void)id;
    hook_calls++;
    hook_ci = *ci;
    return strcmp(type, "tunnel_open") == 0 || strcmp(type, "reboot_mmi") == 0 ? 0 : -1;
}

static void test_push(void)
{
    struct map *m = malloc(sizeof *m);
    struct car *c = malloc(sizeof *c);
    struct push_snap *snap = malloc(sizeof *snap);
    char err[200], buf[4096];
    int n;
    char msgpath[] = "/tmp/hamib_ut_msgXXXXXX";
    int fd = mkstemp(msgpath);
    close(fd);
    unlink(msgpath);

    map_init(m);
    map_add_line(m, "K#updateA - fuel int % - mdi:fuel Fuel level", err, sizeof err);
    map_add_line(m, "K#updateB - _ignition bool - - - Ign", err, sizeof err);
    map_add_line(m, "K#updateC 0 mode enum:1=eco,2=sport - enum - Mode \"quoted\"", err, sizeof err);
    map_add_line(m, "K#updateG 0 _gps_lat raw - - - lat", err, sizeof err);
    map_add_line(m, "K#updateG 1 _gps_lon raw - - - lon", err, sizeof err);
    map_finish(m, "");
    car_init(c, m);
    scopy(c->car_id, sizeof c->car_id, "a4b9", (size_t)-1);
    scopy(c->messages_path, sizeof c->messages_path, msgpath, (size_t)-1);
    c->boot = 7;
    c->cmd_hook = test_hook;

    feed(c, "1#x.K#updateA#1|int:60|int:1");
    feed(c, "1#x.K#updateB#1|boolean:1|int:1");
    CHECK(c->ignition == 1);
    CHECK(car_has_changes(c, 0));
    n = car_build_push(c, "startup", 1, 0, 42, buf, sizeof buf, snap);
    CHECK(n > 0);
    CHECK_STR(buf, "{\"v\":1,\"car_id\":\"a4b9\",\"seq\":1,\"boot\":7,\"uptime_s\":42,\"event\":\"startup\","
                   "\"ignition\":true,\"schema\":[{\"id\":\"fuel\",\"name\":\"Fuel level\",\"kind\":\"sensor\","
                   "\"unit\":\"%\",\"state_class\":\"measurement\",\"icon\":\"mdi:fuel\"},"
                   "{\"id\":\"mode\",\"name\":\"Mode \\\"quoted\\\"\",\"kind\":\"sensor\",\"device_class\":\"enum\","
                   "\"options\":[\"eco\",\"sport\"]}],\"sensors\":{\"fuel\":60}}");
    /* not accepted yet: same changes again (seq increments) */
    n = car_build_push(c, "startup", 1, 0, 43, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"seq\":2") != NULL);
    car_push_ok(c, snap);
    CHECK(c->startup_done && !car_has_changes(c, 1));

    feed(c, "1#x.K#updateA#1|int:55|int:1");
    feed(c, "1#x.K#updateC#1|{x.C:2}|int:1");
    feed(c, "1#x.K#updateG#1|{x.G:44.5:11.25}|int:1");
    CHECK(car_has_changes(c, 0));
    n = car_build_push(c, "update", 0, 1, 50, buf, sizeof buf, snap);
    CHECK_STR(buf, "{\"v\":1,\"car_id\":\"a4b9\",\"seq\":3,\"boot\":7,\"uptime_s\":50,\"event\":\"update\","
                   "\"ignition\":true,\"sensors\":{\"fuel\":55,\"mode\":\"sport\"},"
                   "\"location\":{\"lat\":44.5,\"lon\":11.25}}");
    /* a change during the push must survive car_push_ok */
    feed(c, "1#x.K#updateA#1|int:54|int:1");
    car_push_ok(c, snap);
    CHECK(car_has_changes(c, 1));
    n = car_build_push(c, "update", 0, 0, 51, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"sensors\":{\"fuel\":54}}") != NULL);
    car_push_ok(c, snap);
    CHECK(!car_has_changes(c, 1));

    /* "awake": no key by default (car_init), true / false right after "ignition" */
    CHECK(c->awake_field == CAR_AWAKE_NONE);
    CHECK(strstr(buf, "awake") == NULL);
    feed(c, "1#x.K#updateB#1|boolean:0|int:1");
    CHECK(c->ignition == 0);
    c->awake_field = CAR_AWAKE_TRUE;
    n = car_build_push(c, "update", 0, 0, 52, buf, sizeof buf, snap);
    CHECK_STR(buf, "{\"v\":1,\"car_id\":\"a4b9\",\"seq\":5,\"boot\":7,\"uptime_s\":52,\"event\":\"update\","
                   "\"ignition\":false,\"awake\":true,\"sensors\":{}}");
    c->awake_field = CAR_AWAKE_FALSE;
    n = car_build_push(c, "update", 0, 0, 53, buf, sizeof buf, snap);
    CHECK_STR(buf, "{\"v\":1,\"car_id\":\"a4b9\",\"seq\":6,\"boot\":7,\"uptime_s\":53,\"event\":\"update\","
                   "\"ignition\":false,\"awake\":false,\"sensors\":{}}");
    c->awake_field = CAR_AWAKE_NONE; /* awake_reporting=0: the body of 0.3.8 */
    n = car_build_push(c, "ignition_off", 1, 0, 54, buf, sizeof buf, snap);
    CHECK_STR(buf, "{\"v\":1,\"car_id\":\"a4b9\",\"seq\":7,\"boot\":7,\"uptime_s\":54,\"event\":\"ignition_off\","
                   "\"ignition\":false,\"sensors\":{\"fuel\":54,\"mode\":\"sport\"}}");
    car_push_ok(c, snap);
    feed(c, "1#x.K#updateB#1|boolean:1|int:1");
    CHECK(c->ignition == 1);

    /* the power states that stop awake reporting (map enum targets of POWERSTATE_*) */
    CHECK(car_power_state_stops("off") && car_power_state_stops("critical_temperature") &&
          car_power_state_stops("standby_power_save"));
    CHECK(!car_power_state_stops("on") && !car_power_state_stops("standby") &&
          !car_power_state_stops("on_delay") && !car_power_state_stops("on_tel") &&
          !car_power_state_stops("standby_restricted") && !car_power_state_stops("") &&
          !car_power_state_stops("Off"));
    { /* "seen" bumps on every value of this run, changed or not; ver only on a change */
        int fid = 0;
        unsigned seen = c->st[fid].seen, ver = c->st[fid].ver;
        feed(c, "1#x.K#updateA#1|int:54|int:1");
        CHECK(c->st[fid].seen == seen + 1 && c->st[fid].ver == ver);
        feed(c, "1#x.K#updateA#1|int:53|int:1");
        CHECK(c->st[fid].seen == seen + 2 && c->st[fid].ver == ver + 1);
        feed(c, "1#x.K#updateA#1|int:54|int:1");
        car_build_push(c, "update", 0, 0, 55, buf, sizeof buf, snap);
        car_push_ok(c, snap);
        CHECK(!car_has_changes(c, 1));
    }

    /* response with commands */
    {
        const char *resp = "{\"ok\":true,\"interval_s\":5,\"commands\":["
                           "{\"id\":\"c1\",\"type\":\"message\",\"text\":\"Cancello aperto \\u00e8\\n!\",\"ttl_s\":600},"
                           "{\"id\":\"c2\",\"type\":\"noop\"},"
                           "{\"id\":\"c3\",\"type\":\"reboot\"},"
                           "{\"id\":\"t1\",\"type\":\"tunnel_open\",\"ttl_s\":120}]}";
        char *txt;
        CHECK(car_handle_response(c, resp, strlen(resp), 99) == 4);
        CHECK(c->interval_s_server == 10); /* clamped */
        CHECK(c->nres == 3 && hook_calls == 2);
        CHECK(hook_ci.age_s == -1 && hook_ci.ttl_s == 120); /* t1: no age_s */
        CHECK(car_handle_response(c, resp, strlen(resp), 100) == 0); /* re-delivered: ignored */
        car_add_result(c, "t1", 0, "ignition off");
        n = car_build_push(c, "update", 0, 0, 60, buf, sizeof buf, snap);
        CHECK(strstr(buf, "\"ack\":[\"c1\",\"c2\",\"c3\",\"t1\"]") != NULL);
        CHECK(strstr(buf, "\"results\":{\"c1\":{\"ok\":true,\"msg\":\"\"},\"c2\":{\"ok\":true,\"msg\":\"\"},"
                          "\"c3\":{\"ok\":false,\"msg\":\"unsupported\"},\"t1\":{\"ok\":false,\"msg\":\"ignition off\"}}") != NULL);
        car_push_ok(c, snap);
        CHECK(c->nres == 0);
        txt = read_file(msgpath, 4096, NULL);
        CHECK(txt && strcmp(txt, "99 c1 Cancello aperto \xc3\xa8 !\n") == 0);
        free(txt);
        CHECK(car_handle_response(c, "not json", 8, 1) == -1);
        CHECK(car_handle_response(c, "{}", 2, 1) == 0);
        /* age_s / ttl_s reach the hook; anything but a non-negative number is -1 */
        {
            const char *r1 = "{\"commands\":[{\"id\":\"r1\",\"type\":\"reboot_mmi\",\"age_s\":5,\"ttl_s\":55}]}";
            const char *r2 = "{\"commands\":[{\"id\":\"r2\",\"type\":\"reboot_mmi\",\"age_s\":\"5\",\"ttl_s\":-1}]}";
            const char *r3 = "{\"commands\":[{\"id\":\"r3\",\"type\":\"reboot_mmi\",\"age_s\":3.7,\"ttl_s\":1e12}]}";
            CHECK(car_handle_response(c, r1, strlen(r1), 1) == 1 && hook_ci.age_s == 5 && hook_ci.ttl_s == 55);
            CHECK(car_handle_response(c, r2, strlen(r2), 1) == 1 && hook_ci.age_s == -1 && hook_ci.ttl_s == -1);
            CHECK(car_handle_response(c, r3, strlen(r3), 1) == 1 && hook_ci.age_s == 3 &&
                  hook_ci.ttl_s == 1000000000);
            CHECK(c->nres == 0); /* the hook reports results itself */
            car_add_result(c, "r1", 1, "rebooting");
            CHECK(car_find_result(c, "r1") != NULL && car_find_result(c, "r2") == NULL);
            n = car_build_push(c, "update", 0, 0, 61, buf, sizeof buf, snap);
            car_push_ok(c, snap);
            CHECK(car_find_result(c, "r1") == NULL); /* delivered */
        }
    }
    unlink(msgpath);

    /* persistence round trip */
    {
        char sp[] = "/tmp/hamib_ut_stateXXXXXX";
        struct car *c2 = malloc(sizeof *c2);
        int sfd = mkstemp(sp);
        close(sfd);
        feed(c, "1#x.K#updateA#1|int:50|int:1"); /* unsent change */
        CHECK(car_state_save(c, sp) == 0);
        car_init(c2, m);
        CHECK(car_state_load(c2, sp) == 0);
        CHECK(c2->boot == 7);
        CHECK_STR(val(c2, "fuel"), "50");
        CHECK_STR(val(c2, "mode"), "sport");
        CHECK(c2->st[m->ign].v.t == JT_NONE); /* ignition is never restored */
        CHECK(car_has_changes(c2, 0));        /* the unsent change is still pending */
        n = car_build_push(c2, "update", 0, 0, 1, buf, sizeof buf, snap);
        CHECK(strstr(buf, "\"sensors\":{\"fuel\":50}") != NULL);
        unlink(sp);
        free(c2);
    }
    free(snap);
    free(c);
    free(m);
}

/* ------------------------------------------------------------------ location file */

static int parse_s(const char *s, struct loc_fix *f)
{
    return loc_parse(s, strlen(s), f);
}

static void write_str(const char *path, const char *s)
{
    FILE *f = fopen(path, "wb");
    if (f) {
        fputs(s, f);
        fclose(f);
    }
}

static void test_location(void)
{
    struct map *m = malloc(sizeof *m);
    struct car *c = malloc(sizeof *c);
    struct push_snap *snap = malloc(sizeof *snap);
    struct loc_fix f, f2;
    struct loc_src src;
    char err[200], buf[4096], num[48], lp[] = "/tmp/hamib_ut_locXXXXXX";
    int fd, i, rc;

    /* parser: a valid line (fake coordinates), every field the module writes */
    CHECK(parse_s("lat=45.0 lon=9.0 alt=120 speed=12.5 heading=90 state=3 ts=1000 fix=1 raw_lat=1 "
                  "raw_lon=2 raw_speed=347 rel=1 hdop=1\n", &f) == LOC_OK);
    CHECK(f.lat == 45.0 && f.lon == 9.0 && f.speed_kmh == 12.5 && f.heading == 90);
    CHECK_STR(f.ts, "1000");
    /* heading 65535 = invalid, CRLF, key order and unknown keys do not matter */
    CHECK(parse_s("fix=1 ts=2 heading=65535 speed=0 lon=0.5 lat=-0.5 new_key=x junk\r\n", &f) == LOC_OK);
    CHECK(f.lat == -0.5 && f.lon == 0.5 && f.speed_kmh == 0 && f.heading < 0);
    /* implausible optional values are left out, the position still counts */
    CHECK(parse_s("lat=45 lon=9 speed=-3 heading=400 ts=3 fix=1\n", &f) == LOC_OK);
    CHECK(f.speed_kmh < 0 && f.heading < 0);
    CHECK(parse_s("lat=45 lon=9 speed=fast ts=3 fix=1\n", &f) == LOC_OK && f.speed_kmh < 0);
    /* empty and truncated lines (no final newline: being written) */
    CHECK(parse_s("", &f) == LOC_EMPTY);
    CHECK(parse_s("\n", &f) == LOC_EMPTY);
    CHECK(parse_s("  \t \n", &f) == LOC_EMPTY);
    CHECK(parse_s("lat=45.0 lon=9.0 ts=1000 fix=1", &f) == LOC_TRUNCATED);
    CHECK(parse_s("lat=45.0 lon=9.0 ts=10", &f) == LOC_TRUNCATED);
    /* no fix */
    CHECK(parse_s("lat=45.0 lon=9.0 ts=1000 fix=0\n", &f) == LOC_NOFIX);
    CHECK(parse_s("lat=45.0 lon=9.0 ts=1000\n", &f) == LOC_NOFIX);
    CHECK(parse_s("lat=45.0 lon=9.0 ts=1000 fix=11\n", &f) == LOC_NOFIX);
    /* out of range */
    CHECK(parse_s("lat=90.5 lon=9.0 ts=1 fix=1\n", &f) == LOC_RANGE);
    CHECK(parse_s("lat=-90.01 lon=9.0 ts=1 fix=1\n", &f) == LOC_RANGE);
    CHECK(parse_s("lat=45.0 lon=180.5 ts=1 fix=1\n", &f) == LOC_RANGE);
    CHECK(parse_s("lat=45.0 lon=-181 ts=1 fix=1\n", &f) == LOC_RANGE);
    CHECK(parse_s("lat=inf lon=9 ts=1 fix=1\n", &f) == LOC_RANGE);
    CHECK(parse_s("lat=90 lon=-180 ts=1 fix=1\n", &f) == LOC_OK); /* the limits are valid */
    /* 0/0 is no position */
    CHECK(parse_s("lat=0 lon=0 ts=1 fix=1\n", &f) == LOC_ZERO);
    CHECK(parse_s("lat=0.000 lon=-0.0 ts=1 fix=1\n", &f) == LOC_ZERO);
    CHECK(parse_s("lat=0 lon=0.5 ts=1 fix=1\n", &f) == LOC_OK); /* one zero is a place */
    /* malformed: missing lat/lon/ts, not numbers, two lines */
    CHECK(parse_s("lon=9.0 ts=1 fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=45.0 ts=1 fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=45.0 lon=9.0 fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=45.0 lon=9.0 ts=12a fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=45.0 lon=9.0 ts= fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=4x5 lon=9.0 ts=1 fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=nan lon=9.0 ts=1 fix=1\n", &f) == LOC_MALFORMED);
    CHECK(parse_s("lat=45 lon=9 ts=1 fix=1\nlat=45 lon=9 ts=2 fix=1\n", &f) == LOC_MALFORMED);
    CHECK(loc_parse("lat=45 lon=9 ts=1\0fix=1\n", 24, &f) == LOC_MALFORMED);
    {
        char longl[LOC_LINE_MAX + 2];
        memset(longl, ' ', sizeof longl);
        memcpy(longl, "lat=45 lon=9 ts=1 fix=1", 23);
        longl[LOC_LINE_MAX] = '\n';
        CHECK(loc_parse(longl, LOC_LINE_MAX + 1, &f) == LOC_MALFORMED); /* too long */
        longl[LOC_LINE_MAX] = ' ';
        longl[LOC_LINE_MAX - 1] = '\n';
        CHECK(loc_parse(longl, LOC_LINE_MAX, &f) == LOC_OK); /* exactly the limit */
    }
    CHECK_STR(loc_error(LOC_TRUNCATED), "truncated line (no final newline)");

    /* JSON numbers */
    loc_fmt(45.0, 6, num, sizeof num);
    CHECK_STR(num, "45");
    loc_fmt(0.5, 6, num, sizeof num);
    CHECK_STR(num, "0.5");
    loc_fmt(-0.0000001, 6, num, sizeof num);
    CHECK_STR(num, "0");
    loc_fmt(9.1234567, 6, num, sizeof num);
    CHECK_STR(num, "9.123457");
    loc_fmt(-45.25, 6, num, sizeof num);
    CHECK_STR(num, "-45.25");
    loc_fmt(90.04, 1, num, sizeof num);
    CHECK_STR(num, "90");

    /* car: version counter, push body, send_location=0, stale, map wins */
    map_init(m);
    map_add_line(m, "K#updateA - fuel int % - mdi:fuel Fuel level", err, sizeof err);
    map_add_line(m, "K#updateB - _ignition bool - - - Ign", err, sizeof err);
    map_finish(m, "");
    car_init(c, m);
    scopy(c->car_id, sizeof c->car_id, "a4b9", (size_t)-1);
    c->boot = 7;
    CHECK(!car_map_has_gps(c));
    feed(c, "1#x.K#updateA#1|int:60|int:1");
    car_build_push(c, "startup", 1, 1, 1, buf, sizeof buf, snap);
    car_push_ok(c, snap);
    CHECK(strstr(buf, "location") == NULL && !car_has_changes(c, 1)); /* no fix yet */

    CHECK(parse_s("lat=45.0 lon=9.0 alt=1 speed=12.5 heading=90 state=1 ts=1000 fix=1\n", &f) == LOC_OK);
    CHECK(car_set_location(c, &f) == 1 && c->loc.ver == 1 && c->loc.sent_ver == 0);
    CHECK(car_set_location(c, &f) == 0 && c->loc.ver == 1); /* unchanged ts: not new */
    f2 = f;
    f2.lat = 45.5; /* same ts, other content: still not new (ts decides) */
    CHECK(car_set_location(c, &f2) == 0 && c->loc.fix.lat == 45.0);
    CHECK(car_has_changes(c, 1));
    CHECK(!car_has_changes(c, 0));       /* send_location=0: the fix is not a change */
    CHECK(!car_has_fast_changes(c));     /* like @slow: waits for the interval or rides along */
    car_build_push(c, "update", 0, 0, 2, buf, sizeof buf, snap);
    CHECK(strstr(buf, "location") == NULL); /* send_location=0: never in the body */
    car_push_ok(c, snap);
    CHECK(c->loc.sent_ver == 0);         /* ... and not marked sent */
    car_build_push(c, "update", 0, 1, 3, buf, sizeof buf, snap);
    CHECK_STR(buf, "{\"v\":1,\"car_id\":\"a4b9\",\"seq\":3,\"boot\":7,\"uptime_s\":3,\"event\":\"update\","
                   "\"ignition\":null,\"sensors\":{},"
                   "\"location\":{\"lat\":45,\"lon\":9,\"speed_kmh\":12.5,\"heading\":90}}");
    CHECK(snap->loc_inc && snap->loc_ver == 1);
    /* a new fix while the push is in flight stays pending */
    CHECK(parse_s("lat=45.001 lon=9.0 speed=0 heading=65535 ts=6000 fix=1\n", &f) == LOC_OK);
    CHECK(car_set_location(c, &f) == 1);
    car_push_ok(c, snap);
    CHECK(c->loc.sent_ver == 1 && car_has_changes(c, 1));
    car_build_push(c, "update", 0, 1, 4, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"location\":{\"lat\":45.001,\"lon\":9,\"speed_kmh\":0}") != NULL); /* no heading */
    car_push_ok(c, snap);
    CHECK(!car_has_changes(c, 1));
    car_build_push(c, "update", 0, 1, 5, buf, sizeof buf, snap);
    CHECK(strstr(buf, "location") == NULL); /* delivered: not repeated in updates */
    car_build_push(c, "ignition_off", 1, 1, 6, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"location\":{\"lat\":45.001") != NULL); /* full push repeats it */
    car_push_ok(c, snap);
    /* stale: not repeated in full pushes; a stale fix that is still pending is delivered */
    c->loc.stale = 1;
    car_build_push(c, "ignition_off", 1, 1, 7, buf, sizeof buf, snap);
    CHECK(strstr(buf, "location") == NULL && !snap->loc_inc);
    c->loc.ver++; /* pending (e.g. pushes failed until it went stale) */
    car_build_push(c, "ignition_off", 1, 1, 8, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"location\"") != NULL);
    car_push_ok(c, snap);
    CHECK(parse_s("lat=45.002 lon=9.0 ts=7000 fix=1\n", &f) == LOC_OK);
    CHECK(car_set_location(c, &f) == 1 && !c->loc.stale); /* a new ts clears stale */
    /* send_location=0 drops the fix: nothing pending, nothing in full pushes */
    car_clear_location(c);
    CHECK(!c->loc.have && !car_has_changes(c, 1));
    car_build_push(c, "ignition_off", 1, 1, 9, buf, sizeof buf, snap);
    CHECK(strstr(buf, "location") == NULL);
    CHECK(car_set_location(c, &f) == 1 && car_has_changes(c, 1)); /* on again: same ts is new */
    car_build_push(c, "update", 0, 1, 10, buf, sizeof buf, snap);
    car_push_ok(c, snap);

    /* the map defines _gps_*: the map wins, the file's fix is never sent */
    map_add_line(m, "K#updateG 0 _gps_lat raw - - - lat", err, sizeof err);
    map_add_line(m, "K#updateG 1 _gps_lon raw - - - lon", err, sizeof err);
    map_finish(m, "");
    car_init(c, m);
    CHECK(car_map_has_gps(c));
    CHECK(car_set_location(c, &f) == 1);
    CHECK(!car_has_changes(c, 1));
    car_build_push(c, "startup", 1, 1, 1, buf, sizeof buf, snap);
    CHECK(strstr(buf, "location") == NULL);
    feed(c, "1#x.K#updateG#1|{x.G:0.5:0.5}|int:1");
    car_build_push(c, "update", 0, 1, 2, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"location\":{\"lat\":0.5,\"lon\":0.5}") != NULL && !snap->loc_inc);

    /* loc_check: stat signature, re-read on change, truncated reads not remembered */
    fd = mkstemp(lp);
    close(fd);
    loc_src_reset(&src);
    write_str(lp, "lat=45.0 lon=9.0 ts=1000 fix=1\n");
    CHECK(loc_check(&src, lp, &f) == LOC_OK && strcmp(f.ts, "1000") == 0);
    CHECK(loc_check(&src, lp, &f) == LOC_UNCHANGED);
    write_str(lp, "lat=45.0 lon=9.0 ts=10"); /* caught mid-rewrite */
    CHECK(loc_check(&src, lp, &f) == LOC_TRUNCATED);
    CHECK(loc_check(&src, lp, &f) == LOC_TRUNCATED); /* read again, not "unchanged" */
    write_str(lp, "lat=45.0 lon=9.0 ts=10500 fix=1\n");
    CHECK(loc_check(&src, lp, &f) == LOC_OK && strcmp(f.ts, "10500") == 0);
    write_str(lp, "lat=45.0 lon=9.0 ts=10500 fix=0\n"); /* same size, maybe same mtime second */
    for (i = 0, rc = LOC_UNCHANGED; i < LOC_REREAD_CHECKS && rc == LOC_UNCHANGED; i++)
        rc = loc_check(&src, lp, &f);
    CHECK(rc == LOC_NOFIX); /* the periodic re-read catches an in-place rewrite at the latest */
    unlink(lp);
    CHECK(loc_check(&src, lp, &f) == LOC_MISSING);
    CHECK(loc_check(&src, lp, &f) == LOC_MISSING);

    free(snap);
    free(c);
    free(m);
}

/* ------------------------------------------------------------------ extra file (AdBlue) */

/* The file as the HMI module 0.8 wrote it in the car (one session, values as seen). */
static const char k_car_extra[] =
    "ts=30767\nextra_state=on\nsvc_vehiclestates=subscribed\nsvc_vehiclestates_async=0\n"
    "svc_eco=subscribed\nsvc_eco_async=0\nsvc_auxheater=not_registered\nsvc_auxheater_async=0\n"
    "svc_kombi=subscribed\nsvc_kombi_async=0\nvinfo_n=1\nvinfo_valid=1\nscr_view=2\n"
    "scr_view_reason=0\ndrvschool_view=0\ndrvschool_view_reason=0\nvinfo_all=0/0,2/0\nscr_n=1\n"
    "scr_valid=1\nscr_range=4000\nscr_range_unit=0\nscr_level=45\nscr_refill_min=6.00\n"
    "scr_refill_max=6.00\nscr_tank_volume=12.00\nscr_volume_unit=2\nscr_status=0\nmidview_n=1\n"
    "midview_valid=1\nview_batt_voltage=0\nview_batt_voltage_reason=0\nhighview_n=1\n"
    "highview_valid=1\nview_engine_speed=2\nview_vehicle_speed=2\nbcmeview_n=1\nbcmeview_valid=2\n"
    "bcme_n=1\nbcme_valid=2\nssview_n=1\nssview_valid=2\nstartstop_n=1\nstartstop_valid=2\n"
    "bcview_n=1\nbcview_valid=1\nview_outside_temp=0\nview_oil_temp=0\nview_coolant_temp=0\n";

/* base with key's line replaced by key=val (val NULL: removed; key absent: appended) */
static const char *xset(const char *base, const char *key, const char *val)
{
    static char bufs[4][EXTRA_FILE_MAX + 64];
    static int next;
    char *out = bufs[next++ % 4];
    size_t kl = strlen(key), o = 0;
    int found = 0;
    const char *p = base;
    while (*p) {
        const char *nl = strchr(p, '\n');
        size_t n = nl ? (size_t)(nl - p + 1) : strlen(p);
        if (strncmp(p, key, kl) == 0 && p[kl] == '=') {
            found = 1;
            if (val)
                o += (size_t)sprintf(out + o, "%s=%s\n", key, val);
        } else {
            memcpy(out + o, p, n);
            o += n;
        }
        p += n;
    }
    if (!found && val)
        o += (size_t)sprintf(out + o, "%s=%s\n", key, val);
    out[o] = 0;
    return out;
}

static int xparse(const char *s, struct extra_data *d)
{
    return extra_parse(s, strlen(s), d);
}

static int ev(const char *s, struct extra_out *o)
{
    struct extra_data d;
    int rc = extra_parse(s, strlen(s), &d);
    if (rc == EXTRA_OK)
        extra_eval(&d, o);
    else
        memset(o, 0, sizeof *o);
    return rc;
}

static int nset(const struct extra_out *o)
{
    int i, n = 0;
    for (i = 0; i < XS_N; i++)
        n += o->set[i];
    return n;
}

static int is_null(const struct extra_out *o, int i)
{
    return o->set[i] && o->v[i].t == JT_NULL;
}

static int is_num(const struct extra_out *o, int i, const char *s)
{
    return o->set[i] && o->v[i].t == JT_NUM && strcmp(o->v[i].s, s) == 0;
}

static void test_extra(void)
{
    struct map *m = malloc(sizeof *m);
    struct car *c = malloc(sizeof *c);
    struct push_snap *snap = malloc(sizeof *snap);
    struct extra_data d;
    struct extra_out o;
    struct extra_map x;
    struct loc_src src;
    char err[200], *buf = malloc(16384), xp[] = "/tmp/hamib_ut_extraXXXXXX", sp[] = "/tmp/hamib_ut_xstXXXXXX";
    int i, fd, rc;

    /* parser: the car's file */
    CHECK(extra_parse(k_car_extra, strlen(k_car_extra), &d) == EXTRA_OK);
    CHECK(d.state == EXTRA_ON && d.has[XK_SCR_RANGE] && d.v[XK_SCR_RANGE] == 4000);
    CHECK(d.has[XK_SCR_REFILL_MIN] && d.v[XK_SCR_REFILL_MIN] == 6.0 && d.v[XK_SCR_TANK_VOLUME] == 12.0);
    CHECK(d.has[XK_SCR_STATUS] && d.v[XK_SCR_STATUS] == 0 && d.has[XK_VINFO_VALID]);
    /* paused, CRLF, key order, unknown keys and lines without '=' do not matter */
    CHECK(xparse("scr_level=7\r\nextra_state=paused\r\njunk\r\nnew_key=1\r\n\r\n", &d) == EXTRA_OK);
    CHECK(d.state == EXTRA_PAUSED && d.has[XK_SCR_LEVEL] && d.v[XK_SCR_LEVEL] == 7 && !d.has[XK_SCR_RANGE]);
    /* nan and text that is not a number: present, NaN */
    CHECK(xparse("extra_state=on\nscr_refill_min=nan\nscr_range=4k\nscr_level=\n", &d) == EXTRA_OK);
    CHECK(d.has[XK_SCR_REFILL_MIN] && d.v[XK_SCR_REFILL_MIN] != d.v[XK_SCR_REFILL_MIN]);
    CHECK(d.has[XK_SCR_RANGE] && d.v[XK_SCR_RANGE] != d.v[XK_SCR_RANGE]);
    CHECK(d.has[XK_SCR_LEVEL] && d.v[XK_SCR_LEVEL] != d.v[XK_SCR_LEVEL]);
    /* empty, truncated (no final newline: being written), binary, too large, no state */
    CHECK(extra_parse("", 0, &d) == EXTRA_EMPTY);
    CHECK(extra_parse("\n\n", 2, &d) == EXTRA_EMPTY);
    CHECK(extra_parse(k_car_extra, strlen(k_car_extra) - 1, &d) == EXTRA_TRUNCATED);
    CHECK(xparse("ts=1\nextra_state=on\nscr_le", &d) == EXTRA_TRUNCATED);
    CHECK(extra_parse("extra_state=on\nscr\0_level=4\n", 28, &d) == EXTRA_MALFORMED);
    CHECK(xparse("ts=1\nscr_level=4\n", &d) == EXTRA_NO_STATE);
    CHECK(xparse("extra_state=starting\n", &d) == EXTRA_NO_STATE);
    CHECK(xparse("extra_state=on \n", &d) == EXTRA_NO_STATE); /* no spaces in the format */
    {
        char big[EXTRA_FILE_MAX + 2];
        memset(big, '\n', sizeof big);
        memcpy(big, "extra_state=on\n", 15);
        CHECK(extra_parse(big, EXTRA_FILE_MAX + 1, &d) == EXTRA_MALFORMED); /* too large */
        big[EXTRA_FILE_MAX] = 'x'; /* a read cut at the limit is too large, not "truncated" */
        CHECK(extra_parse(big, EXTRA_FILE_MAX + 1, &d) == EXTRA_MALFORMED);
        CHECK(extra_parse(big, EXTRA_FILE_MAX, &d) == EXTRA_OK); /* exactly the limit */
    }
    CHECK_STR(extra_error(EXTRA_TRUNCATED), "truncated (no final newline)");

    /* publish rules: the car's file -> every sensor */
    CHECK(ev(k_car_extra, &o) == EXTRA_OK && o.why == XW_PUBLISHED && nset(&o) == XS_ADBLUE_N);
    CHECK(o.engine == EW_NONE && !o.set[XS_ENGINE]); /* jar 0.8's file: no engine_running */
    CHECK(is_num(&o, XS_RANGE, "4000") && is_num(&o, XS_LEVEL, "45") && is_num(&o, XS_REFILL, "6"));
    CHECK(is_num(&o, XS_REFILL_MAX, "6") && is_num(&o, XS_TANK, "12"));
    CHECK(o.set[XS_STATUS] && o.v[XS_STATUS].t == JT_STR && strcmp(o.v[XS_STATUS].s, "init") == 0);
    /* the offline example of the module: 2 decimals, min and max differ */
    CHECK(ev(xset(xset(xset(k_car_extra, "scr_refill_min", "5.50"), "scr_refill_max", "12.00"),
                  "scr_status", "1"), &o) == EXTRA_OK);
    CHECK(is_num(&o, XS_REFILL, "5.5") && is_num(&o, XS_REFILL_MAX, "12"));
    CHECK(strcmp(o.v[XS_STATUS].s, "normal") == 0);
    CHECK(ev(xset(k_car_extra, "scr_status", "7"), &o) == EXTRA_OK && strcmp(o.v[XS_STATUS].s, "warning_3") == 0);
    /* paused: nothing set (the last values stay) */
    CHECK(ev(xset(k_car_extra, "extra_state", "paused"), &o) == EXTRA_OK && o.why == XW_PAUSED && nset(&o) == 0);
    /* gating: group not valid or view not 2 -> nothing set; view 0 -> all null */
    CHECK(ev(xset(k_car_extra, "scr_valid", "2"), &o) == EXTRA_OK && o.why == XW_INVALID && o.code == 2 && nset(&o) == 0);
    CHECK(ev(xset(k_car_extra, "scr_valid", "0"), &o) == EXTRA_OK && o.why == XW_INVALID && nset(&o) == 0);
    CHECK(ev(xset(k_car_extra, "scr_valid", NULL), &o) == EXTRA_OK && o.why == XW_INVALID && o.code == -1);
    CHECK(ev(xset(k_car_extra, "vinfo_valid", "2"), &o) == EXTRA_OK && o.why == XW_VIEW_INVALID && nset(&o) == 0);
    CHECK(ev(xset(k_car_extra, "scr_view", "1"), &o) == EXTRA_OK && o.why == XW_NOT_ACCESSIBLE && o.code == 1 &&
          nset(&o) == 0);
    CHECK(ev(xset(k_car_extra, "scr_view", "-1"), &o) == EXTRA_OK && o.why == XW_NOT_ACCESSIBLE && o.code == -1);
    CHECK(ev(xset(k_car_extra, "scr_view", "0"), &o) == EXTRA_OK && o.why == XW_NOT_EXISTING &&
          nset(&o) == XS_ADBLUE_N);
    for (i = 0; i < XS_ADBLUE_N; i++)
        CHECK(is_null(&o, i));
    /* no data yet: the module leaves out the keys of a group with <g>_n=0 */
    CHECK(ev("ts=1\nextra_state=on\nsvc_vehiclestates=waiting\nvinfo_n=0\nscr_n=0\n", &o) == EXTRA_OK &&
          o.why == XW_NO_DATA && nset(&o) == 0);
    CHECK(ev("extra_state=on\nvinfo_n=3\nvinfo_valid=1\nscr_view=2\nscr_n=0\n", &o) == EXTRA_OK &&
          o.why == XW_NO_DATA && nset(&o) == 0);
    CHECK(ev(xset(k_car_extra, "vinfo_n", NULL), &o) == EXTRA_OK && o.why == XW_NO_DATA);
    CHECK(ev("extra_state=on\n", &o) == EXTRA_OK && o.why == XW_NO_DATA && nset(&o) == 0);
    /* single values: nan / implausible / other unit -> null; a missing key -> kept */
    CHECK(ev(xset(k_car_extra, "scr_refill_min", "nan"), &o) == EXTRA_OK && is_null(&o, XS_REFILL) &&
          is_num(&o, XS_REFILL_MAX, "6"));
    CHECK(ev(xset(k_car_extra, "scr_tank_volume", "nan"), &o) == EXTRA_OK && is_null(&o, XS_TANK));
    CHECK(ev(xset(k_car_extra, "scr_tank_volume", "-1.00"), &o) == EXTRA_OK && is_null(&o, XS_TANK));
    CHECK(ev(xset(k_car_extra, "scr_volume_unit", "4"), &o) == EXTRA_OK && is_null(&o, XS_REFILL) &&
          is_null(&o, XS_REFILL_MAX) && is_null(&o, XS_TANK) && is_num(&o, XS_LEVEL, "45"));
    CHECK(ev(xset(k_car_extra, "scr_volume_unit", NULL), &o) == EXTRA_OK && !o.set[XS_REFILL] &&
          !o.set[XS_TANK] && is_num(&o, XS_RANGE, "4000"));
    CHECK(ev(xset(k_car_extra, "scr_range_unit", "1"), &o) == EXTRA_OK && is_null(&o, XS_RANGE)); /* miles */
    CHECK(ev(xset(k_car_extra, "scr_range", "65535.5"), &o) == EXTRA_OK && is_null(&o, XS_RANGE));
    CHECK(ev(xset(k_car_extra, "scr_level", "200"), &o) == EXTRA_OK && is_null(&o, XS_LEVEL));
    CHECK(ev(xset(k_car_extra, "scr_level", "100"), &o) == EXTRA_OK && is_num(&o, XS_LEVEL, "100"));
    CHECK(ev(xset(k_car_extra, "scr_level", "-1"), &o) == EXTRA_OK && is_null(&o, XS_LEVEL));
    CHECK(ev(xset(k_car_extra, "scr_status", "8"), &o) == EXTRA_OK && is_null(&o, XS_STATUS));
    CHECK(ev(xset(k_car_extra, "scr_status", "1.5"), &o) == EXTRA_OK && is_null(&o, XS_STATUS));
    CHECK(ev(xset(k_car_extra, "scr_level", NULL), &o) == EXTRA_OK && o.why == XW_PUBLISHED &&
          !o.set[XS_LEVEL] && nset(&o) == XS_ADBLUE_N - 1);
    CHECK(ev(xset(k_car_extra, "scr_status", NULL), &o) == EXTRA_OK && !o.set[XS_STATUS]);
    CHECK(ev(xset(k_car_extra, "scr_range_unit", NULL), &o) == EXTRA_OK && !o.set[XS_RANGE]);

    /* engine_running (jar 0.9): 1 / 0 -> true / false, -1 or junk -> null, missing -> kept */
    CHECK(xparse("extra_state=on\nengine_running=1\nview_engine_speed=2\n", &d) == EXTRA_OK &&
          d.has[XK_ENGINE_RUNNING] && d.v[XK_ENGINE_RUNNING] == 1 && d.v[XK_VIEW_ENGINE_SPEED] == 2);
    CHECK(ev(xset(k_car_extra, "engine_running", "1"), &o) == EXTRA_OK && o.engine == EW_RUNNING &&
          o.set[XS_ENGINE] && o.v[XS_ENGINE].t == JT_BOOL && strcmp(o.v[XS_ENGINE].s, "true") == 0);
    CHECK(o.why == XW_PUBLISHED && nset(&o) == XS_ADBLUE_N + 1); /* AdBlue as before */
    CHECK(ev(xset(k_car_extra, "engine_running", "0"), &o) == EXTRA_OK && o.engine == EW_STOPPED &&
          o.v[XS_ENGINE].t == JT_BOOL && strcmp(o.v[XS_ENGINE].s, "false") == 0);
    CHECK(ev(xset(k_car_extra, "engine_running", "-1"), &o) == EXTRA_OK && o.engine == EW_UNKNOWN &&
          is_null(&o, XS_ENGINE));
    CHECK(ev(xset(k_car_extra, "engine_running", "2"), &o) == EXTRA_OK && o.engine == EW_UNKNOWN &&
          is_null(&o, XS_ENGINE));
    CHECK(ev(xset(k_car_extra, "engine_running", "on"), &o) == EXTRA_OK && is_null(&o, XS_ENGINE));
    CHECK(ev(xset(k_car_extra, "engine_running", "0.5"), &o) == EXTRA_OK && is_null(&o, XS_ENGINE));
    CHECK(ev(k_car_extra, &o) == EXTRA_OK && o.engine == EW_NONE && !o.set[XS_ENGINE]);
    /* the car has no engine speed (view option 0): null, whatever the module wrote */
    CHECK(ev(xset(xset(k_car_extra, "engine_running", "1"), "view_engine_speed", "0"), &o) == EXTRA_OK &&
          o.engine == EW_NOT_EXISTING && is_null(&o, XS_ENGINE));
    CHECK(ev(xset(xset(k_car_extra, "engine_running", "1"), "view_engine_speed", NULL), &o) == EXTRA_OK &&
          o.engine == EW_RUNNING); /* no view key: the module decides */
    /* paused: nothing (the daemon sets off itself at ignition off) */
    CHECK(ev(xset(xset(k_car_extra, "engine_running", "1"), "extra_state", "paused"), &o) == EXTRA_OK &&
          o.engine == EW_NONE && !o.set[XS_ENGINE] && nset(&o) == 0);
    /* not gated by the AdBlue group */
    CHECK(ev(xset(xset(k_car_extra, "engine_running", "1"), "scr_valid", "2"), &o) == EXTRA_OK &&
          o.why == XW_INVALID && o.engine == EW_RUNNING && nset(&o) == 1);
    CHECK(ev("ts=1\nextra_state=on\nvinfo_n=0\nscr_n=0\nengine_running=0\n", &o) == EXTRA_OK &&
          o.why == XW_NO_DATA && o.engine == EW_STOPPED && nset(&o) == 1);
    CHECK(ev(xset(xset(k_car_extra, "engine_running", "1"), "scr_view", "0"), &o) == EXTRA_OK &&
          o.why == XW_NOT_EXISTING && o.engine == EW_RUNNING && nset(&o) == XS_N);
    CHECK_STR(extra_engine_why(EW_NOT_EXISTING), "not existing on this car (view_engine_speed=0), null");
    CHECK_STR(extra_engine_why(EW_RUNNING), "running");

    /* the sensors in the map: declared like map lines, AdBlue @slow, tank @diag, status enum
     * options; engine_running a binary_sensor "running", not @slow */
    map_init(m);
    map_add_line(m, "K#updateA - fuel int % - mdi:fuel Fuel level", err, sizeof err);
    map_add_line(m, "K#updateB - _ignition bool - - - Ign", err, sizeof err);
    map_finish(m, "");
    CHECK(extra_add_sensors(m, &x, err, sizeof err) == XS_N);
    for (i = 0; i < XS_N; i++) {
        char id[48];
        CHECK(x.sid[i] >= 2 && m->s[x.sid[i]].slow == (i < XS_ADBLUE_N) && !m->s[x.sid[i]].internal);
        CHECK(m->s[x.sid[i]].diag == (i == XS_TANK));
        CHECK(m->s[x.sid[i]].binary == (i == XS_ENGINE));
        CHECK(extra_sensor_id(i, id, sizeof id) == 0 && strcmp(id, m->s[x.sid[i]].id) == 0);
    }
    CHECK_STR(m->s[x.sid[XS_RANGE]].id, "adblue_range");
    CHECK_STR(m->s[x.sid[XS_REFILL]].device_class, "volume_storage");
    CHECK_STR(m->s[x.sid[XS_ENGINE]].id, "engine_running");
    CHECK_STR(m->s[x.sid[XS_ENGINE]].device_class, "running");
    CHECK_STR(m->s[x.sid[XS_ENGINE]].name, "Engine running");
    car_init(c, m);
    scopy(c->car_id, sizeof c->car_id, "a4b9", (size_t)-1);
    c->boot = 3;
    feed(c, "1#x.K#updateA#1|int:60|int:1");
    car_build_push(c, "startup", 1, 1, 1, buf, 16384, snap);
    CHECK(strstr(buf, "{\"id\":\"adblue_range\",\"name\":\"AdBlue range\",\"kind\":\"sensor\",\"unit\":\"km\","
                      "\"device_class\":\"distance\",\"state_class\":\"measurement\",\"icon\":\"mdi:water\"}") != NULL);
    CHECK(strstr(buf, "{\"id\":\"adblue_level\",\"name\":\"AdBlue level\",\"kind\":\"sensor\",\"unit\":\"%\","
                      "\"state_class\":\"measurement\",\"icon\":\"mdi:water-percent\"}") != NULL);
    CHECK(strstr(buf, "{\"id\":\"adblue_refill\",\"name\":\"AdBlue refill\",\"kind\":\"sensor\",\"unit\":\"L\","
                      "\"device_class\":\"volume_storage\",\"state_class\":\"measurement\","
                      "\"icon\":\"mdi:water-plus\"}") != NULL);
    CHECK(strstr(buf, "{\"id\":\"adblue_tank_volume\",\"name\":\"AdBlue tank volume\",\"kind\":\"sensor\","
                      "\"unit\":\"L\",\"device_class\":\"volume_storage\",\"state_class\":\"measurement\","
                      "\"icon\":\"mdi:storage-tank\",\"entity_category\":\"diagnostic\"}") != NULL);
    CHECK(strstr(buf, "{\"id\":\"adblue_status\",\"name\":\"AdBlue status\",\"kind\":\"sensor\","
                      "\"device_class\":\"enum\",\"icon\":\"mdi:water-check\",\"options\":[\"init\",\"normal\","
                      "\"warning_1\",\"warning_2\",\"system_error\",\"tilt\",\"frozen\",\"warning_3\"]}") != NULL);
    CHECK(strstr(buf, "{\"id\":\"engine_running\",\"name\":\"Engine running\",\"kind\":\"binary_sensor\","
                      "\"device_class\":\"running\",\"icon\":\"mdi:engine\"}") != NULL);
    {
        const char *ec = strstr(buf, "\"entity_category\"");
        CHECK(ec && strstr(ec + 1, "\"entity_category\"") == NULL); /* the tank only */
    }
    CHECK(strstr(buf, "adblue_range\":") == NULL); /* no value yet: not in "sensors" */
    CHECK(strstr(buf, "engine_running\":") == NULL);
    car_push_ok(c, snap);
    CHECK(!car_has_changes(c, 1));
    /* values: pending like @slow values (no fast push), sent once */
    ev(k_car_extra, &o);
    for (i = 0, rc = 0; i < XS_ADBLUE_N; i++)
        rc |= car_set(c, x.sid[i], &o.v[i]);
    CHECK(rc == CAR_CHANGED); /* never CAR_FAST */
    CHECK(car_has_changes(c, 1) && !car_has_fast_changes(c));
    car_build_push(c, "update", 0, 1, 2, buf, 16384, snap);
    CHECK(strstr(buf, "\"sensors\":{\"adblue_range\":4000,\"adblue_level\":45,\"adblue_refill\":6,"
                      "\"adblue_refill_max\":6,\"adblue_tank_volume\":12,\"adblue_status\":\"init\"}") != NULL);
    car_push_ok(c, snap);
    CHECK(!car_has_changes(c, 1));
    for (i = 0, rc = 0; i < XS_ADBLUE_N; i++) /* the same values again (re-read): no change */
        rc |= car_set(c, x.sid[i], &o.v[i]);
    CHECK(rc == 0 && !car_has_changes(c, 1));
    /* engine_running: a change is a fast change (pushed at once), sent as a JSON boolean */
    ev(xset(k_car_extra, "engine_running", "1"), &o);
    CHECK(car_set(c, x.sid[XS_ENGINE], &o.v[XS_ENGINE]) == (CAR_CHANGED | CAR_FAST));
    CHECK(car_has_fast_changes(c));
    car_build_push(c, "update", 0, 1, 3, buf, 16384, snap);
    CHECK(strstr(buf, "\"sensors\":{\"engine_running\":true}") != NULL);
    car_push_ok(c, snap);
    CHECK(car_set(c, x.sid[XS_ENGINE], &o.v[XS_ENGINE]) == 0); /* the same again: nothing */
    ev(xset(k_car_extra, "engine_running", "0"), &o);
    CHECK(car_set(c, x.sid[XS_ENGINE], &o.v[XS_ENGINE]) == (CAR_CHANGED | CAR_FAST));
    car_build_push(c, "update", 0, 1, 4, buf, 16384, snap);
    CHECK(strstr(buf, "\"sensors\":{\"engine_running\":false}") != NULL);
    car_push_ok(c, snap);
    ev(xset(k_car_extra, "engine_running", "-1"), &o);
    CHECK(car_set(c, x.sid[XS_ENGINE], &o.v[XS_ENGINE]) == (CAR_CHANGED | CAR_FAST));
    car_build_push(c, "update", 0, 1, 5, buf, 16384, snap);
    CHECK(strstr(buf, "\"sensors\":{\"engine_running\":null}") != NULL);
    car_push_ok(c, snap);
    ev(xset(k_car_extra, "engine_running", "0"), &o);
    car_set(c, x.sid[XS_ENGINE], &o.v[XS_ENGINE]);
    car_push_ok(c, snap);
    /* persisted in state.dat: the last values survive a restart (the car still has its AdBlue) */
    fd = mkstemp(sp);
    close(fd);
    CHECK(car_state_save(c, sp) == 0);
    car_init(c, m);
    CHECK(car_state_load(c, sp) == 0);
    CHECK_STR(val(c, "adblue_range"), "4000");
    CHECK_STR(val(c, "adblue_status"), "init");
    CHECK_STR(val(c, "engine_running"), "false");
    unlink(sp);
    /* not existing -> null */
    ev(xset(k_car_extra, "scr_view", "0"), &o);
    for (i = 0; i < XS_ADBLUE_N; i++)
        car_set(c, x.sid[i], &o.v[i]);
    CHECK_STR(val(c, "adblue_level"), "null");
    CHECK_STR(val(c, "engine_running"), "false"); /* not touched by the AdBlue view */

    /* the map defines one of the ids: the map is the source, the line is not added */
    map_init(m);
    map_add_line(m, "DSICarVehicleStatesListener#updateDynamicVehicleInfoSCR 0 adblue_range int km distance "
                    "mdi:water AdBlue range", err, sizeof err);
    map_finish(m, "");
    CHECK(extra_add_sensors(m, &x, err, sizeof err) == XS_N - 1);
    CHECK(x.sid[XS_RANGE] < 0 && x.sid[XS_LEVEL] >= 0 && m->n == XS_N && m->nd == XS_N);
    CHECK(car_set(c, -1, &o.v[0]) == 0);
    /* @diag in the grammar, with @slow in any order */
    map_init(m);
    CHECK(map_add_line(m, "K#updateD - d1 int - - - Diag one @diag @slow", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateD - d2 int - - - Diag two @slow @diag", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateD - d3 int - - - Not@diag", err, sizeof err) == 1);
    CHECK(m->s[0].diag && m->s[0].slow && strcmp(m->s[0].name, "Diag one") == 0);
    CHECK(m->s[1].diag && m->s[1].slow && strcmp(m->s[1].name, "Diag two") == 0);
    CHECK(!m->s[2].diag && strcmp(m->s[2].name, "Not@diag") == 0);

    /* extra_check: stat signature, re-read on change, truncated reads not remembered */
    fd = mkstemp(xp);
    close(fd);
    loc_src_reset(&src);
    write_str(xp, k_car_extra);
    CHECK(extra_check(&src, xp, &d) == EXTRA_OK && d.v[XK_SCR_LEVEL] == 45);
    CHECK(extra_check(&src, xp, &d) == EXTRA_UNCHANGED);
    write_str(xp, "ts=1\nextra_state=paused\nscr_le"); /* caught mid-rewrite */
    CHECK(extra_check(&src, xp, &d) == EXTRA_TRUNCATED);
    CHECK(extra_check(&src, xp, &d) == EXTRA_TRUNCATED); /* read again, not "unchanged" */
    write_str(xp, xset(k_car_extra, "extra_state", "paused"));
    CHECK(extra_check(&src, xp, &d) == EXTRA_OK && d.state == EXTRA_PAUSED);
    write_str(xp, xset(k_car_extra, "extra_state", "pause!")); /* same size */
    for (i = 0, rc = EXTRA_UNCHANGED; i < LOC_REREAD_CHECKS && rc == EXTRA_UNCHANGED; i++)
        rc = extra_check(&src, xp, &d);
    CHECK(rc == EXTRA_NO_STATE); /* the periodic re-read catches an in-place rewrite */
    unlink(xp);
    CHECK(extra_check(&src, xp, &d) == EXTRA_MISSING);

    free(buf);
    free(snap);
    free(c);
    free(m);
}

static void test_messages_cap(void)
{
    char p[] = "/tmp/hamib_ut_capXXXXXX";
    char line[32], *txt;
    int i, fd = mkstemp(p), lines = 0;
    close(fd);
    unlink(p);
    for (i = 0; i < 60; i++) {
        snprintf(line, sizeof line, "line %d", i);
        CHECK(messages_append(p, 50, line) == 0);
    }
    txt = read_file(p, 65536, NULL);
    CHECK(txt != NULL);
    if (txt) {
        char *q;
        for (q = txt; *q; q++)
            lines += *q == '\n';
        CHECK(lines == 50);
        CHECK(strncmp(txt, "line 10\n", 8) == 0);
        CHECK(strstr(txt, "line 59\n") != NULL);
    }
    free(txt);
    unlink(p);
}

/* ------------------------------------------------------------------ utf-8 */
static size_t count_lines(const char *s)
{
    size_t n = 0;
    for (; s && *s; s++)
        n += *s == '\n';
    return n;
}

/* Is s valid UTF-8 (no truncated or stray sequences)? */
static int utf8_ok(const char *s)
{
    const unsigned char *p = (const unsigned char *)s;
    while (*p) {
        int len = *p < 0x80 ? 1 : *p >= 0xF0 && *p < 0xF8 ? 4 : *p >= 0xE0 ? 3 : *p >= 0xC2 ? 2 : 0;
        int i;
        if (!len)
            return 0;
        for (i = 1; i < len; i++)
            if ((p[i] & 0xC0) != 0x80)
                return 0;
        p += len;
    }
    return 1;
}

static void test_utf8(void)
{
    char out[8], json[4 * 600 + 64];
    struct jv v;
    size_t i, o;
    /* utf8_cut: drop a sequence that is cut off at the end, keep complete ones */
    CHECK(utf8_cut("a\xc3\xa8", 2) == 1);
    CHECK(utf8_cut("a\xc3\xa8", 3) == 3);
    CHECK(utf8_cut("\xf0\x9f\x98\x80", 1) == 0 && utf8_cut("\xf0\x9f\x98\x80", 3) == 0);
    CHECK(utf8_cut("\xf0\x9f\x98\x80", 4) == 4);
    CHECK(utf8_cut("abc", 2) == 2 && utf8_cut("", 0) == 0);
    /* scopy truncation backs off to a character boundary */
    scopy(out, sizeof out, "abcdef\xc3\xa8", (size_t)-1); /* 7 bytes fit, the 2-byte è does not */
    CHECK_STR(out, "abcdef");
    scopy(out, sizeof out, "ab\xf0\x9f\x98\x80\xf0\x9f\x98\x80", (size_t)-1);
    CHECK_STR(out, "ab\xf0\x9f\x98\x80");
    scopy(out, sizeof out, "abc\xc3\xa8xy", (size_t)-1); /* fits exactly: 7 bytes */
    CHECK_STR(out, "abc\xc3\xa8xy");
    /* jr_str: raw UTF-8 is never split when the output is too small */
    CHECK(jr_root("\"ab\xc3\xa8\xc3\xa8\"", 8, &v) == 0 && jr_str(&v, out, 4) == 0);
    CHECK_STR(out, "ab"); /* "ab" + half an è would be 3 bytes */
    CHECK(jr_root("\"\xf0\x9f\x98\x80\xf0\x9f\x98\x80\"", 10, &v) == 0 && jr_str(&v, out, 8) == 0);
    CHECK_STR(out, "\xf0\x9f\x98\x80");
    CHECK(jr_root("\"\\ud83d\\ude00\\ud83d\\ude00\"", 26, &v) == 0 && jr_str(&v, out, 8) == 0);
    CHECK_STR(out, "\xf0\x9f\x98\x80");
    /* exactly at the limit: 2000 bytes fit MSG_TEXT_MAX, one more character does not */
    o = 0;
    json[o++] = '"';
    for (i = 0; i < 500; i++) {
        memcpy(json + o, "\xf0\x9f\x9a\x97", 4); /* 🚗 raw */
        o += 4;
    }
    json[o++] = '"';
    {
        char *text = malloc(MSG_TEXT_MAX);
        CHECK(jr_root(json, o, &v) == 0 && jr_str(&v, text, MSG_TEXT_MAX) == 0);
        CHECK(strlen(text) == 2000 && utf8_ok(text));
        json[o - 1] = 'x'; /* 2001 bytes: the last character no longer fits */
        json[o++] = '"';
        CHECK(jr_root(json, o, &v) == 0 && jr_str(&v, text, MSG_TEXT_MAX) == 0);
        CHECK(strlen(text) == 2000 && utf8_ok(text));
        /* 'a' + 1000 x è = 2001 bytes: the cut falls inside an è */
        o = 0;
        json[o++] = '"';
        json[o++] = 'a';
        for (i = 0; i < 1000; i++) {
            json[o++] = '\xc3';
            json[o++] = '\xa8';
        }
        json[o++] = '"';
        CHECK(jr_root(json, o, &v) == 0 && jr_str(&v, text, MSG_TEXT_MAX) == 0);
        CHECK(strlen(text) == 1999 && utf8_ok(text));
        free(text);
    }
}

/* Messages from HA: 300 accented characters, 500 emoji (2000 bytes), escaped and raw, over the
 * limit, and a messages.log of full-size lines (0.3.2: 512-byte buffer, 64 KB file cap). */
static void test_messages_long(void)
{
    char p[] = "/tmp/hamib_ut_msgXXXXXX";
    struct map *m = calloc(1, sizeof *m);
    struct car *c = malloc(sizeof *c);
    size_t cap = 160 * 1024, o, i;
    char *resp = malloc(cap), *txt, acc[700], emo[2001], *line;
    int fd = mkstemp(p);
    close(fd);
    unlink(p);
    car_init(c, m);
    scopy(c->messages_path, sizeof c->messages_path, p, (size_t)-1);
    acc[0] = emo[0] = 0;
    for (i = 0; i < 50; i++)
        strcat(acc, "\xc3\xa0\xc3\xa8\xc3\xa9\xc3\xac\xc3\xb2\xc3\xb9"); /* àèéìòù x 50 = 300 chars */
    for (i = 0; i < 500; i++)
        memcpy(emo + 4 * i, "\xf0\x9f\x98\x80", 4);
    emo[2000] = 0;
    o = (size_t)snprintf(resp, cap, "{\"ok\":true,\"commands\":[{\"id\":\"acc\",\"type\":\"message\",\"text\":\"%s\"},"
                                    "{\"id\":\"emo\",\"type\":\"message\",\"text\":\"", acc);
    for (i = 0; i < 500; i++)
        o += (size_t)snprintf(resp + o, cap - o, "\\ud83d\\ude00"); /* escaped like Python's json */
    o += (size_t)snprintf(resp + o, cap - o, "\"},{\"id\":\"over\",\"type\":\"message\",\"text\":\"%s\\u00e8\"}", emo);
    /* fill HA's queue: 17 more messages of 500 escaped emoji (~6 KB of JSON each) */
    for (i = 0; i < 17; i++) {
        size_t k;
        o += (size_t)snprintf(resp + o, cap - o, ",{\"id\":\"q%02u\",\"type\":\"message\",\"text\":\"", (unsigned)i);
        for (k = 0; k < 500; k++)
            o += (size_t)snprintf(resp + o, cap - o, "\\ud83d\\ude97");
        o += (size_t)snprintf(resp + o, cap - o, "\"}");
    }
    o += (size_t)snprintf(resp + o, cap - o, "]}");
    CHECK(o > 100 * 1024 && o < cap);
    CHECK(car_handle_response(c, resp, o, 7) == 20);
    CHECK(c->nres == 20); /* all acked in one push (MAX_RES 32) */
    txt = read_file(p, 1 << 20, NULL);
    CHECK(txt != NULL && count_lines(txt) == 20 && utf8_ok(txt ? txt : ""));
    if (txt) {
        char want[2100];
        snprintf(want, sizeof want, "7 acc %s\n", acc);
        CHECK(strncmp(txt, want, strlen(want)) == 0);
        snprintf(want, sizeof want, "7 emo %s\n", emo);
        CHECK(strstr(txt, want) != NULL);
        snprintf(want, sizeof want, "7 over %s\n", emo); /* the extra è is dropped, whole */
        CHECK(strstr(txt, want) != NULL);
    }
    free(txt);

    /* messages.log keeps 50 full-size lines (~104 KB) */
    line = malloc(MSG_LINE_MAX);
    for (i = 0; i < 60; i++) {
        snprintf(line, MSG_LINE_MAX, "%u id%02u %s", (unsigned)i, (unsigned)i, emo);
        CHECK(messages_append(p, 50, line) == 0);
    }
    txt = read_file(p, 1 << 20, NULL);
    CHECK(txt && count_lines(txt) == 50 && strncmp(txt, "10 id10 ", 8) == 0 &&
          strstr(txt, "59 id59 ") != NULL && utf8_ok(txt));
    free(txt);
    /* a file larger than the read cap (e.g. messages_keep lowered): the newest lines win */
    for (i = 0; i < 3; i++) {
        snprintf(line, MSG_LINE_MAX, "%u new%u %s", (unsigned)(100 + i), (unsigned)i, emo);
        CHECK(messages_append(p, 5, line) == 0);
    }
    txt = read_file(p, 1 << 20, NULL);
    CHECK(txt && count_lines(txt) == 5 && strstr(txt, "102 new2 ") != NULL && strstr(txt, "59 id59 ") != NULL &&
          strstr(txt, "56 id56 ") == NULL);
    free(txt);
    free(line);
    unlink(p);
    free(resp);
    free(c);
    free(m);
}

/* ------------------------------------------------------------------ json */
static void test_json(void)
{
    const char *doc = " { \"a\" : [1, {\"b\":\"x\\\"y\\u0041\\ud83d\\ude00\"}, true, null, -2.5e1 ], \"c\":{} } ";
    struct jv root, a, e, s;
    const char *it = NULL;
    char out[64];
    double d;
    int b, k = 0;
    CHECK(jr_root(doc, strlen(doc), &root) == 0);
    CHECK(jr_get(&root, "a", &a) == 0 && jr_type(&a) == '[');
    while (jr_next(&a, &it, &e) == 1) {
        if (k == 1) {
            CHECK(jr_get(&e, "b", &s) == 0 && jr_str(&s, out, sizeof out) == 0);
            CHECK_STR(out, "x\"yA\xf0\x9f\x98\x80");
        }
        if (k == 2)
            CHECK(jr_bool(&e, &b) == 0 && b == 1);
        if (k == 3)
            CHECK(jr_type(&e) == 'z');
        if (k == 4)
            CHECK(jr_num(&e, &d) == 0 && d == -25);
        k++;
    }
    CHECK(k == 5);
    CHECK(jr_get(&root, "zz", &e) == -1);
    CHECK(jr_root("{\"a\":1", 6, &root) == -1);
    CHECK(jr_root("{\"a\":1} x", 9, &root) == -1);
    CHECK(jr_root("[1,2,]", 6, &root) == -1);
    {
        char wb[64];
        struct jw w;
        jw_init(&w, wb, sizeof wb);
        jw_obj_open(&w);
        jw_kv_str(&w, "k", "a\"b\\c\n\x01");
        jw_obj_close(&w);
        CHECK(!w.err);
        CHECK_STR(wb, "{\"k\":\"a\\\"b\\\\c\\n\\u0001\"}");
        jw_init(&w, wb, 8);
        jw_kv_str(&w, "long", "overflowing");
        CHECK(w.err);
    }
}

/* ------------------------------------------------------------------ http */
static void test_http(void)
{
    char b[512];
    struct http_resp r;
    int n = http_request_head(b, sizeof b, "smart.example", "443", "/api/ha_mmi/push", "TOKEN", 12, 1);
    CHECK(n > 0 && strstr(b, "POST /api/ha_mmi/push HTTP/1.1\r\nHost: smart.example\r\n") == b);
    CHECK(strstr(b, "Authorization: Bearer TOKEN\r\n") && strstr(b, "Content-Length: 12\r\n"));
    CHECK(strstr(b, "Connection: keep-alive\r\n") != NULL);
    http_request_head(b, sizeof b, "localhost", "8443", "/p", "T", 0, 0);
    CHECK(strstr(b, "Host: localhost:8443\r\n") != NULL && strstr(b, "Connection: close\r\n") != NULL);

    strcpy(b, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\ncontent-length: 11\r\n\r\n{\"ok\":true}");
    CHECK(http_parse(b, strlen(b), 0, &r) == 1 && r.status == 200 && r.body_len == 11);
    CHECK(!r.conn_close && r.total == strlen(b));
    strcpy(b, "HTTP/1.1 200 OK\r\nConnection: Close\r\nContent-Length: 2\r\n\r\n{}");
    CHECK(http_parse(b, strlen(b), 0, &r) == 1 && r.conn_close);
    strcpy(b, "HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\n{}");
    CHECK(http_parse(b, strlen(b), 0, &r) == 1 && r.conn_close);
    strcpy(b, "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n");
    CHECK(http_parse(b, strlen(b), 0, &r) == 0); /* final CRLF missing: keep reading */
    strcat(b, "\r\n");
    CHECK(http_parse(b, strlen(b), 0, &r) == 1 && r.body_len == 2 && r.total == strlen(b));
    strcpy(b, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\ncontent-length: 11\r\n\r\n{\"ok\":true}");
    CHECK(http_parse(b, strlen(b) - 3, 0, &r) == 0);
    CHECK(http_parse(b, 20, 0, &r) == 0);
    strcpy(b, "HTTP/1.1 401 Unauthorized\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n{\"ok\"\r\n7\r\n:false}\r\n0\r\n\r\n");
    CHECK(http_parse(b, strlen(b) - 10, 0, &r) == 0);
    CHECK(http_parse(b, strlen(b), 0, &r) == 1 && r.status == 401 && r.body_len == 12 &&
          memcmp(b + r.body_off, "{\"ok\":false}", 12) == 0);
    strcpy(b, "HTTP/1.1 200 OK\r\n\r\nabc");
    CHECK(http_parse(b, strlen(b), 0, &r) == 0);
    CHECK(http_parse(b, strlen(b), 1, &r) == 1 && r.body_len == 3);
    strcpy(b, "garbage\r\n\r\n");
    CHECK(http_parse(b, strlen(b), 0, &r) == -1);
}

/* ------------------------------------------------------------------ conf + settings */
static void test_conf(void)
{
    char h[64], p[8], path[64], err[200];
    struct conf *c = malloc(sizeof *c);
    struct settings s;
    char sp[] = "/tmp/hamib_ut_setXXXXXX";
    int fd;
    CHECK(parse_url("https://smart.example/api/ha_mmi/push", h, sizeof h, p, sizeof p, path, sizeof path) == 0);
    CHECK_STR(h, "smart.example");
    CHECK_STR(p, "443");
    CHECK_STR(path, "/api/ha_mmi/push");
    CHECK(parse_url("https://localhost:8443/x", h, sizeof h, p, sizeof p, path, sizeof path) == 0);
    CHECK_STR(p, "8443");
    CHECK(parse_url("http://insecure/x", h, sizeof h, p, sizeof p, path, sizeof path) == -1);

    conf_defaults(c);
    CHECK(conf_set(c, "push_url", "https://smart.example/api/ha_mmi/push", err, sizeof err) == 0);
    CHECK(conf_set(c, "car_token", "abc", err, sizeof err) == 0);
    CHECK(conf_set(c, "pin_sha256", "UnrXFUNWi1OPpyNxW2ZifPyZIDzKmAwhgzPIYwtwP6w=, WZHjJJrn1RBRRqGx/b41y7HAVA6pqDmSd5TOAy4k40c=", err, sizeof err) == 0);
    CHECK(c->npins == 2);
    CHECK(conf_set(c, "pin_sha256", "short", err, sizeof err) == -1);
    CHECK(conf_set(c, "final_timeout_s", "11", err, sizeof err) == -1); /* hard cap 10 s */
    CHECK(conf_set(c, "bogus", "1", err, sizeof err) == -1);
    CHECK(conf_finish(c, err, sizeof err) == 0);
    CHECK_STR(c->tunnel_path, "/api/ha_mmi/tunnel");
    CHECK_STR(c->control_path, "/api/ha_mmi/control");
    CHECK(c->control == 1 && c->control_ping_s == 45);
    CHECK(conf_set(c, "control_ping_s", "56", err, sizeof err) == -1); /* nginx: 60 s read timeout */
    CHECK(conf_set(c, "control_ping_s", "1", err, sizeof err) == -1);
    CHECK(conf_set(c, "control_ping_s", "20", err, sizeof err) == 0 && c->control_ping_s == 20);
    CHECK(conf_set(c, "control", "2", err, sizeof err) == -1);
    CHECK(conf_set(c, "control", "0", err, sizeof err) == 0 && c->control == 0);
    /* awake reporting timers */
    CHECK(c->awake_min_gap_s == 10 && c->awake_heartbeat_s == 120 && c->awake_max_s == 1800);
    CHECK(conf_set(c, "awake_min_gap_s", "0", err, sizeof err) == -1);
    CHECK(conf_set(c, "awake_min_gap_s", "301", err, sizeof err) == -1);
    CHECK(conf_set(c, "awake_min_gap_s", "2", err, sizeof err) == 0 && c->awake_min_gap_s == 2);
    CHECK(conf_set(c, "awake_heartbeat_s", "1", err, sizeof err) == -1);
    CHECK(conf_set(c, "awake_heartbeat_s", "60", err, sizeof err) == 0 && c->awake_heartbeat_s == 60);
    CHECK(conf_set(c, "awake_max_s", "9", err, sizeof err) == -1);
    CHECK(conf_set(c, "awake_max_s", "86401", err, sizeof err) == -1);
    CHECK(conf_set(c, "awake_max_s", "600", err, sizeof err) == 0 && c->awake_max_s == 600);
    free(c);
    c = malloc(sizeof *c); /* explicit paths are kept */
    conf_defaults(c);
    CHECK(conf_set(c, "push_url", "https://h.example:8443/hooks/push", err, sizeof err) == 0);
    CHECK(conf_set(c, "car_token", "abc", err, sizeof err) == 0);
    CHECK(conf_set(c, "control_path", "/api/x/ctl", err, sizeof err) == 0);
    CHECK(conf_finish(c, err, sizeof err) == 0);
    CHECK_STR(c->tunnel_path, "/hooks/tunnel");
    CHECK_STR(c->control_path, "/api/x/ctl");
    free(c);

    settings_defaults(&s);
    CHECK(s.enabled && s.send_location && s.tunnel_allowed && s.interval_s == 0 && s.awake_reporting);
    settings_parse(&s, "enabled=0\n# x\nsend_location = 0\ninterval_s=5\nshow_popups=0\ntunnel_allowed=0\n");
    CHECK(!s.enabled && !s.send_location && s.interval_s == 10 && !s.show_popups && !s.tunnel_allowed);
    CHECK(s.awake_reporting); /* missing key: default 1 */
    settings_parse(&s, "awake_reporting=0\n");
    CHECK(!s.awake_reporting && s.enabled && s.tunnel_allowed);
    settings_parse(&s, "awake_reporting = 1\n");
    CHECK(s.awake_reporting);

    fd = mkstemp(sp);
    if (write(fd, "# hmi\nsend_location=0\nenabled=1\n", 32) != 32)
        CHECK(0);
    close(fd);
    settings_defaults(&s);
    CHECK(settings_check(&s, sp) == 1 && s.enabled && !s.send_location);
    CHECK(settings_check(&s, sp) == 0);
    CHECK(settings_write_key(sp, "enabled", "0") == 0);
    CHECK(settings_check(&s, sp) == 1 && !s.enabled && !s.send_location);
    {
        char *t = read_file(sp, 4096, NULL);
        CHECK(t && strcmp(t, "# hmi\nsend_location=0\nenabled=0\n") == 0);
        free(t);
    }
    CHECK(settings_write_key(sp, "tunnel_allowed", "0") == 0);
    CHECK(settings_check(&s, sp) == 1 && !s.tunnel_allowed);
    CHECK(settings_write_key(sp, "awake_reporting", "0") == 0);
    CHECK(settings_check(&s, sp) == 1 && !s.awake_reporting && !s.tunnel_allowed && !s.enabled);
    unlink(sp);
    CHECK(settings_check(&s, sp) == 1 && s.enabled && s.tunnel_allowed && s.awake_reporting); /* vanished: defaults */
}

/* ------------------------------------------------------------------ websocket */
static void test_ws(void)
{
    char acc[64];
    unsigned char f[70000], *pl;
    unsigned char mask[4] = {1, 2, 3, 4}, hdr[3] = {MUX_DATA, 0, 7};
    unsigned char big[66000];
    size_t pn;
    int fin, op, n;
    CHECK(ws_accept("dGhlIHNhbXBsZSBub25jZQ==", acc, sizeof acc) == 0); /* RFC 6455 example */
    CHECK_STR(acc, "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");

    n = ws_encode(f, sizeof f, WS_BIN, hdr, 3, (const unsigned char *)"hello", 5, mask);
    CHECK(n == 2 + 4 + 8 && f[0] == 0x82 && f[1] == (0x80 | 8));
    CHECK(ws_decode(f, (size_t)n - 1, 16384, &fin, &op, &pl, &pn) == 0);
    CHECK(ws_decode(f, (size_t)n, 16384, &fin, &op, &pl, &pn) == n);
    CHECK(fin && op == WS_BIN && pn == 8 && pl[0] == MUX_DATA && pl[2] == 7 && memcmp(pl + 3, "hello", 5) == 0);

    memset(big, 'x', sizeof big);
    n = ws_encode(f, sizeof f, WS_BIN, NULL, 0, big, 300, mask);
    CHECK(n == 4 + 4 + 300 && f[1] == (0x80 | 126));
    CHECK(ws_decode(f, (size_t)n, 16384, &fin, &op, &pl, &pn) == n && pn == 300 && pl[299] == 'x');
    n = ws_encode(f, sizeof f, WS_BIN, NULL, 0, big, 66000, mask);
    CHECK(n == 10 + 4 + 66000 && f[1] == (0x80 | 127));
    CHECK(ws_decode(f, (size_t)n, 16384, &fin, &op, &pl, &pn) == -1); /* larger than allowed */
    CHECK(ws_encode(f, 10, WS_BIN, NULL, 0, big, 100, mask) == -1);
    /* unmasked server frame */
    f[0] = 0x89;
    f[1] = 3;
    memcpy(f + 2, "abc", 3);
    CHECK(ws_decode(f, 5, 16384, &fin, &op, &pl, &pn) == 5 && op == WS_PING && pn == 3);
    f[0] = 0x09; /* fragmented control frame: protocol error */
    CHECK(ws_decode(f, 5, 16384, &fin, &op, &pl, &pn) == -1);

    /* the tunnel's limit (PROTOCOL.md): op + channel + 16384 data bytes = 16387 per message;
     * 0.3.2 capped the whole message at 16384 and HA's full DATA frames killed the tunnel */
    CHECK(TUNNEL_MAX_DATA == 16384);
    hdr[0] = MUX_DATA;
    n = ws_encode(f, sizeof f, WS_BIN, hdr, 3, big, TUNNEL_MAX_DATA, mask);
    CHECK(n == 4 + 4 + 16387);
    CHECK(ws_decode(f, (size_t)n, 3 + TUNNEL_MAX_DATA, &fin, &op, &pl, &pn) == n && pn == 16387);
    n = ws_encode(f, sizeof f, WS_BIN, hdr, 3, big, TUNNEL_MAX_DATA + 1, mask);
    CHECK(ws_decode(f, (size_t)n, 3 + TUNNEL_MAX_DATA, &fin, &op, &pl, &pn) == -1);
}

/* ------------------------------------------------------------------ control socket */
static void test_control(void)
{
    static const int steps[] = {2000, 5000, 15000, 30000, 60000, 60000, 60000};
    int i;
    /* the poke: {"t":"poke"} in any JSON spelling; anything else is ignored */
#define POKE(s) control_is_poke(s, strlen(s))
    CHECK(POKE("{\"t\":\"poke\"}") == 1);
    CHECK(POKE(" { \"t\" : \"poke\", \"x\": [1, {\"t\": 2}] } ") == 1);
    CHECK(control_is_poke("{\"t\":\"poke\"}xyz", 12) == 1); /* only n bytes count */
    CHECK(POKE("{\"t\":\"poke\"}garbage") == 0);
    CHECK(POKE("{\"t\":\"pokes\"}") == 0);
    CHECK(POKE("{\"t\":\"reboot\"}") == 0);
    CHECK(POKE("{\"type\":\"poke\"}") == 0);
    CHECK(POKE("{\"t\":1}") == 0);
    CHECK(POKE("[\"poke\"]") == 0);
    CHECK(POKE("poke") == 0);
    CHECK(POKE("") == 0);
    CHECK(POKE("{\"t\":\"poke\"") == 0); /* truncated */
#undef POKE
    /* reconnect backoff: 2, 5, 15, 30, 60 s, + 0..25 % jitter */
    for (i = 0; i < 7; i++) {
        int64_t lo = control_backoff_ms(i + 1, 0), hi = control_backoff_ms(i + 1, 1000);
        CHECK(lo == steps[i] && hi == steps[i] + steps[i] / 4);
        CHECK(control_backoff_ms(i + 1, 0xffffffffu) >= lo && control_backoff_ms(i + 1, 0xffffffffu) <= hi);
        CHECK(control_backoff_ms(i + 1, 12345u) >= lo && control_backoff_ms(i + 1, 12345u) <= hi);
    }
    CHECK(control_backoff_ms(0, 0) == 2000 && control_backoff_ms(-3, 0) == 2000);
    CHECK(control_backoff_ms(1, 500) == 2250);
    CHECK(CTL_POKE_GAP_MS >= 500);
}

/* ------------------------------------------------------------------ dns */
static void test_dns(void)
{
    struct sockaddr_in s[DNS_MAX_SERVERS];
    unsigned char q[512];
    struct in_addr a;
    unsigned ttl = 0;
    int n;
    char hp[] = "/tmp/hamib_ut_hostsXXXXXX";
    int fd;

    /* QNX confstr(_CS_RESOLVE) format */
    n = dns_parse_servers("nameserver_127.0.0.1 nameserver_10.1.2.3 domain_mibhigh.net", s, DNS_MAX_SERVERS);
    CHECK(n == 2 && s[0].sin_addr.s_addr == htonl(0x7f000001) && ntohs(s[0].sin_port) == 53 &&
          s[1].sin_addr.s_addr == htonl(0x0a010203));
    /* resolv.conf style, override list with port, duplicates, junk */
    n = dns_parse_servers("# comment 9.9.9.9\nnameserver 1.1.1.1\nsearch lan\n", s, DNS_MAX_SERVERS);
    CHECK(n == 1 && s[0].sin_addr.s_addr == htonl(0x01010101));
    n = dns_parse_servers("127.0.0.1:5353, 127.0.0.1:5353, 8.8.8.8", s, DNS_MAX_SERVERS);
    CHECK(n == 2 && ntohs(s[0].sin_port) == 5353);
    CHECK(dns_parse_servers("nothing here", s, DNS_MAX_SERVERS) == 0);
    CHECK(dns_system_servers(s, DNS_MAX_SERVERS) >= 1);

    n = dns_build_query(q, sizeof q, 0xBEEF, "smart.example.com");
    CHECK(n == 12 + 19 + 4 && q[0] == 0xBE && q[1] == 0xEF && q[2] == 0x01 && q[5] == 1 &&
          q[12] == 5 && memcmp(q + 13, "smart", 5) == 0 && q[18] == 7 && q[n - 3] == 1);
    CHECK(dns_build_query(q, sizeof q, 1, "a..b") == -1);
    CHECK(dns_build_query(q, sizeof q, 1, "") == -1);

    {   /* response: CNAME (compressed) then A */
        static const unsigned char resp[] = {
            0xBE, 0xEF, 0x81, 0x80, 0, 1, 0, 2, 0, 0, 0, 0,
            5, 's', 'm', 'a', 'r', 't', 7, 'e', 'x', 'a', 'm', 'p', 'l', 'e', 3, 'c', 'o', 'm', 0, 0, 1, 0, 1,
            0xC0, 12, 0, 5, 0, 1, 0, 0, 0, 60, 0, 6, 3, 'w', 'w', 'w', 0xC0, 18,
            0xC0, 47, 0, 1, 0, 1, 0, 0, 1, 44, 0, 4, 95, 243, 132, 81};
        unsigned char tmp[sizeof resp];
        CHECK(dns_parse_answer(resp, sizeof resp, 0xBEEF, &a, &ttl) == 0);
        CHECK(a.s_addr == htonl((95u << 24) | (243u << 16) | (132u << 8) | 81u) && ttl == 300);
        CHECK(dns_parse_answer(resp, sizeof resp, 0xBEEE, &a, &ttl) == -1); /* other id */
        CHECK(dns_parse_answer(resp, sizeof resp - 3, 0xBEEF, &a, &ttl) == -1); /* truncated */
        memcpy(tmp, resp, sizeof resp);
        tmp[3] = 0x83; /* NXDOMAIN */
        CHECK(dns_parse_answer(tmp, sizeof tmp, 0xBEEF, &a, &ttl) == 1);
        memcpy(tmp, resp, sizeof resp);
        tmp[2] = 0x01; /* a query, not a response */
        CHECK(dns_parse_answer(tmp, sizeof tmp, 0xBEEF, &a, &ttl) == -1);
    }

    fd = mkstemp(hp);
    {
        const char *h = "127.0.0.1 localhost\n# x\n10.0.0.5  car.lan Car # c\n";
        if (write(fd, h, strlen(h)) != (ssize_t)strlen(h))
            CHECK(0);
    }
    close(fd);
    CHECK(dns_hosts_lookup(hp, "car", &a) == 0 && a.s_addr == htonl(0x0a000005));
    CHECK(dns_hosts_lookup(hp, "CAR.lan", &a) == 0);
    CHECK(dns_hosts_lookup(hp, "nope", &a) == -1);
    unlink(hp);
}

/* ------------------------------------------------------------------ @slow, na_le, ignition */
static void test_events(const char *dir)
{
    struct map *m = malloc(sizeof *m);
    struct car *c = malloc(sizeof *c);
    struct push_snap *snap = malloc(sizeof *snap);
    char err[200], buf[2048], path[512];
    int f, ch;
    map_init(m);
    CHECK(map_add_line(m, "K#updateA - fast int - - - Fast one", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateB - temp int|na_le:-50 °C temperature - Temp @slow", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateC - _ignition bool - - - Ign", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateD - word int - - - Name ends with@slow", err, sizeof err) == 1);
    map_finish(m, "");
    CHECK(!m->s[0].slow && m->s[1].slow && !m->s[3].slow);
    CHECK(strcmp(m->s[1].name, "Temp") == 0 && strcmp(m->s[3].name, "Name ends with@slow") == 0);
    car_init(c, m);
#define LINE(c, s) car_line((c), (s), strlen(s))
    f = LINE(c, "1#x.K#updateB#1|int:-58|int:1");
    CHECK(!(f & CAR_FAST));
    CHECK_STR(val(c, "temp"), "null");
    f = LINE(c, "1#x.K#updateB#1|int:36|int:1");
    CHECK((f & CAR_CHANGED) && !(f & CAR_FAST));
    CHECK_STR(val(c, "temp"), "36");
    CHECK(car_has_changes(c, 0) && !car_has_fast_changes(c));
    f = LINE(c, "1#x.K#updateA#1|int:5|int:1");
    CHECK((f & CAR_FAST) && car_has_fast_changes(c));

    /* ignition: null while unknown, never false; optionally assumed on */
    car_build_push(c, "update", 0, 0, 1, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"ignition\":null") != NULL);
    c->ignition_assume_on = 1;
    car_build_push(c, "update", 0, 0, 1, buf, sizeof buf, snap);
    CHECK(strstr(buf, "\"ignition\":true") != NULL);
    LINE(c, "1#x.K#updateC#1|boolean:0|int:1");
    car_build_push(c, "update", 0, 0, 1, buf, sizeof buf, snap);
    CHECK(c->ignition == 0 && strstr(buf, "\"ignition\":false") != NULL); /* real value wins */

    /* the capture with the lights on: gearbox temperature -58 -> null, then 36 */
    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/capture3_lights.txt", dir);
    CHECK(feed_file(&g_car, path, &ch) == 0);
    CHECK_STR(val(&g_car, "gearbox_oil_temperature"), "36");
    CHECK_STR(val(&g_car, "low_beam"), "(no such sensor)"); /* disabled in the snapshot */
    CHECK_STR(val(&g_car, "turn_signal"), "off"); /* field 2 = 0: re-enabled after the drive */
    {
        struct dsi_line l;
        const char *s = "1#org.dsi.ifc.carvehiclestates.DSICarVehicleStatesListener#updateDynamicVehicleInfoMidFrequent#1|"
                        "{org.dsi.ifc.carvehiclestates.DynamicVehicleInfoMidFrequent:0:-58:0:0:0:0:0:0:0:1:0:0:0:0:0:0:0:0:0:0:0:0}|int:1";
        CHECK(dsi_parse_line(s, strlen(s), &l) == 0);
        car_feed(&g_car, &l);
        CHECK_STR(val(&g_car, "gearbox_oil_temperature"), "null");
    }
    {
        int i, nslow = 0;
        for (i = 0; i < g_map.n; i++)
            nslow += g_map.s[i].slow;
        /* odometer, range, 6 trip, 2 consumption, 2 SIA km, gearbox temp, brake, current gear,
         * 4 tyre pressures, 4 tyre temperatures, 4 tyre states */
        CHECK(nslow == 27);
    }
    free(snap);
    free(c);
    free(m);
}

/* ------------------------------------------------------------------ hold:<ms> + drive captures */
static void test_hold(void)
{
    struct map *m = malloc(sizeof *m);
    struct car *c = malloc(sizeof *c);
    char err[200];
    int f;
    map_init(m);
    CHECK(map_add_line(m, "K#updateT - blink enum:0=off,1=left,2=right|hold:1500 - enum - Blink", err, sizeof err) == 1);
    CHECK(map_add_line(m, "K#updateU - bad int|hold:x - - - Bad", err, sizeof err) == -1);
    CHECK(map_add_line(m, "K#updateU - bad hold:100 - - - Only hold", err, sizeof err) == -1);
    map_finish(m, "");
    CHECK(m->s[0].hold_ms == 1500 && m->s[0].is_enum && !m->s[0].binary);
    car_init(c, m);
    c->now_ms = 1000;
    f = LINE(c, "1#x.K#updateT#1|int:0|int:1");
    CHECK_STR(val(c, "blink"), "off");              /* first value: applied */
    c->now_ms = 2000;
    f = LINE(c, "1#x.K#updateT#1|int:2|int:1");
    CHECK((f & CAR_FAST) && strcmp(val(c, "blink"), "right") == 0);
    c->now_ms = 2400;
    f = LINE(c, "1#x.K#updateT#1|int:0|int:1");     /* blink pause: held */
    CHECK(f == 0 && strcmp(val(c, "blink"), "right") == 0 && car_next_hold(c) == 3500);
    c->now_ms = 2800;
    LINE(c, "1#x.K#updateT#1|int:2|int:1");          /* blinking again: pending off cancelled */
    CHECK(car_next_hold(c) == 0);
    c->now_ms = 3200;
    LINE(c, "1#x.K#updateT#1|int:0|int:1");          /* last blink at 2800 -> off at 4300 */
    c->now_ms = 4299;
    CHECK(car_tick(c) == 0 && strcmp(val(c, "blink"), "right") == 0);
    c->now_ms = 4300;
    f = car_tick(c);
    CHECK((f & CAR_FAST) && strcmp(val(c, "blink"), "off") == 0 && car_next_hold(c) == 0);
    c->now_ms = 9000;
    LINE(c, "1#x.K#updateT#1|int:1|int:1");
    c->now_ms = 20000;                               /* a late rest after a long blink-free gap */
    LINE(c, "1#x.K#updateT#1|int:0|int:1");
    CHECK_STR(val(c, "blink"), "off");              /* hold already expired: immediate */
    LINE(c, "1#x.K#updateT#1|$|int:1");
    CHECK_STR(val(c, "blink"), "null");
    free(c);
    free(m);
}

/* feed a capture using the tracer timestamps as the clock; record changes of one sensor */
static void feed_timed(struct car *c, const char *path, const char *watch, char *seq, size_t seqsz)
{
    FILE *f = fopen(path, "rb");
    char *line = malloc(65536);
    char last[VAL_MAX] = "";
    seq[0] = 0;
    if (!f || !line) {
        CHECK(0);
        free(line);
        if (f)
            fclose(f);
        return;
    }
    while (fgets(line, 65536, f)) {
        struct dsi_line l;
        size_t n = strlen(line);
        while (n && (line[n - 1] == '\n' || line[n - 1] == '\r'))
            line[--n] = 0;
        if (dsi_parse_line(line, n, &l) == 0) {
            c->now_ms = l.ms;
            car_tick(c);
        }
        car_line(c, line, n);
        if (strcmp(val(c, watch), last) != 0) {
            scopy(last, sizeof last, val(c, watch), (size_t)-1);
            snprintf(seq + strlen(seq), seqsz - strlen(seq), "%s%s", seq[0] ? "," : "", last);
        }
    }
    c->now_ms += 600000;
    car_tick(c);
    if (strcmp(val(c, watch), last) != 0)
        snprintf(seq + strlen(seq), seqsz - strlen(seq), ",%s", val(c, watch));
    fclose(f);
    free(line);
}

static void test_drive(const char *dir)
{
    char path[512], seq[512];
    /* drive1: indicator on while pulling away, then driving */
    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/drive1.txt", dir);
    feed_timed(&g_car, path, "turn_signal", seq, sizeof seq);
    /* 0/2 toggles every 400 ms for ~6 s: one "right" period instead of ~15 flaps */
    CHECK_STR(seq, "(none),off,right,off");
    CHECK_STR(val(&g_car, "speed_above_threshold"), "true");
    CHECK_STR(val(&g_car, "gear_selector"), "none"); /* reads 0 while moving */
    car_init(&g_car, &g_map);
    feed_timed(&g_car, path, "current_gear", seq, sizeof seq);
    CHECK(strncmp(seq, "(none),0,1,2", 12) == 0); /* 1 -> 2 while accelerating */

    /* drive3: tyre menu opened, speed back under the threshold at the end */
    car_init(&g_car, &g_map);
    snprintf(path, sizeof path, "%s/drive3_15min.txt", dir);
    feed_timed(&g_car, path, "speed_above_threshold", seq, sizeof seq);
    CHECK(strstr(seq, "false") != NULL);
    CHECK_STR(val(&g_car, "tyre_pressure_fl"), "2.8");
    CHECK_STR(val(&g_car, "tyre_pressure_fr"), "2.8");
    CHECK_STR(val(&g_car, "tyre_pressure_rl"), "2.6");
    CHECK_STR(val(&g_car, "tyre_pressure_rr"), "2.6");
    CHECK_STR(val(&g_car, "tyre_temp_fl"), "16");
    CHECK_STR(val(&g_car, "tyre_temp_fr"), "15");
    CHECK_STR(val(&g_car, "tyre_temp_rr"), "14");
    CHECK_STR(val(&g_car, "tyre_state_fl"), "ok");
    CHECK_STR(val(&g_car, "tyre_state_rr"), "ok");
    {   /* the spare wheel's n/a markers never leak as values */
        struct dsi_line l;
        const char *s = "1#org.dsi.ifc.carcomfort.DSICarComfortListener#updateRDKTireDisplay#1|"
                        "{org.dsi.ifc.carcomfort.RDKTireDisplayData:{org.dsi.ifc.carcomfort.RDKWheelStates:0:0:0:0:5:0}:"
                        "{org.dsi.ifc.carcomfort.RDKWheelPressures:0:32768:28:26:26:32768}:"
                        "{org.dsi.ifc.carcomfort.RDKWheelPressures:0:0:0:0:0:0}:"
                        "{org.dsi.ifc.carcomfort.RDKWheelTemperatures:0:-60:15:14:14:-60}}|int:1";
        CHECK(dsi_parse_line(s, strlen(s), &l) == 0);
        car_feed(&g_car, &l);
        CHECK_STR(val(&g_car, "tyre_pressure_fl"), "null");
        CHECK_STR(val(&g_car, "tyre_temp_fl"), "null");
    }
}

/* ------------------------------------------------------------------ reboot_mmi */
static void put_file(const char *path, const char *text, int mode)
{
    FILE *f;
    mkdirs_for(path);
    f = fopen(path, "w");
    if (f) {
        fputs(text, f);
        fclose(f);
    }
    chmod(path, (mode_t)mode);
}

static void test_reboot(void)
{
    char root[] = "/tmp/hamib_ut_rebootXXXXXX", p[512], why[96], err[160];
    struct reboot_mark m;
    char *txt;
    int i;
    static const char *const want[] = {"on", "-f", "rcc", "/usr/apps/mib2_ioc_flash", "reboot"};

    /* the one argv, NULL-terminated, nothing else */
    for (i = 0; i < 5; i++)
        CHECK(reboot_argv[i] && strcmp(reboot_argv[i], want[i]) == 0);
    CHECK(reboot_argv[5] == NULL);

    /* host builds: test prefix from the environment, "" without it */
    unsetenv("HAMIB_REBOOT_ROOT");
    CHECK_STR(reboot_root(), "");
    setenv("HAMIB_REBOOT_ROOT", "/x", 1);
    CHECK_STR(reboot_root(), "/x");
    unsetenv("HAMIB_REBOOT_ROOT");

    /* stale */
    CHECK(reboot_stale(-1, 60, why, sizeof why) && strstr(why, "no age_s"));
    CHECK(reboot_stale(61, 60, why, sizeof why) && strcmp(why, "stale: queued 61 s ago (max 60 s)") == 0);
    CHECK(reboot_stale(3600 * 5, 1, why, sizeof why) != NULL);
    CHECK(reboot_stale(5, 0, why, sizeof why) != NULL);
    CHECK(reboot_stale(60, 1, why, sizeof why) == NULL);
    CHECK(reboot_stale(0, -1, why, sizeof why) == NULL);

    /* preflight: tools and markers under a fake root */
    CHECK(mkdtemp(root) != NULL);
    CHECK(reboot_preflight(root, why, sizeof why) == -1);
    CHECK_STR(why, "reboot tool missing: /bin/on");
    snprintf(p, sizeof p, "%s/bin/on", root);
    put_file(p, "#!/bin/sh\necho \"$# $*\" > \"$(dirname \"$0\")/../argv.txt\"\n", 0644);
    CHECK(reboot_preflight(root, why, sizeof why) == -1); /* not executable */
    chmod(p, 0755);
    CHECK(reboot_preflight(root, why, sizeof why) == -1);
    CHECK_STR(why, "reboot tool missing: /net/rcc/usr/apps/mib2_ioc_flash");
    snprintf(p, sizeof p, "%s/net/rcc/usr/apps/mib2_ioc_flash", root);
    put_file(p, "", 0755);
    CHECK(reboot_preflight(root, why, sizeof why) == -1); /* empty file */
    put_file(p, "fake tool", 0755);
    CHECK(reboot_preflight(root, why, sizeof why) == 0);
    {
        static const char *const markers[] = {"flash.mib", "backup.mib", "rccd.mib", "svm.mib", "vim.mib",
                                               "ambient.mib"};
        for (i = 0; i < 6; i++) {
            char expect[96];
            snprintf(p, sizeof p, "%s/net/rcc/dev/shmem/%s", root, markers[i]);
            put_file(p, "", 0644);
            snprintf(expect, sizeof expect, "flash or backup in progress (%s)", markers[i]);
            CHECK(reboot_preflight(root, why, sizeof why) == -1);
            CHECK_STR(why, expect);
            unlink(p);
        }
        snprintf(p, sizeof p, "%s/net/rcc/dev/shmem/other.txt", root);
        put_file(p, "", 0644);
        CHECK(reboot_preflight(root, why, sizeof why) == 0);
    }

    /* exec: the fake `on` sees exactly the fixed arguments */
    CHECK(reboot_exec(root, err, sizeof err) == 0);
    snprintf(p, sizeof p, "%s/argv.txt", root);
    for (i = 0; i < 100 && access(p, R_OK) != 0; i++)
        usleep(20000);
    usleep(50000);
    txt = read_file(p, 4096, NULL);
    CHECK(txt && strcmp(txt, "4 -f rcc /usr/apps/mib2_ioc_flash reboot\n") == 0);
    free(txt);
    {
        char bad[600];
        snprintf(bad, sizeof bad, "%s/nothing", root);
        CHECK(reboot_exec(bad, err, sizeof err) == -1 && strstr(err, "cannot start /bin/on") != NULL);
    }

    /* rate-limit record */
    snprintf(p, sizeof p, "%s/reboot.dat", root);
    CHECK(reboot_mark_load(p, &m) == -1 && !m.valid);
    CHECK(reboot_wait_s(&m, 5, 10) == 0); /* never rebooted */
    CHECK(reboot_mark_save(p, 41, 1000, "cmd-1") == 0);
    CHECK(reboot_mark_load(p, &m) == 0 && m.valid && m.boot == 41 && m.uptime_s == 1000);
    CHECK_STR(m.id, "cmd-1");
    CHECK(reboot_wait_s(&m, 41, 1000) == 600);         /* same run, just now */
    CHECK(reboot_wait_s(&m, 41, 1599) == 1);
    CHECK(reboot_wait_s(&m, 41, 1600) == 0);           /* 10 min later */
    CHECK(reboot_wait_s(&m, 42, 90) == 510);           /* first run after it: uptime 90 s */
    CHECK(reboot_wait_s(&m, 42, 700) == 0);
    CHECK(reboot_wait_s(&m, 42, 1300) == 300);         /* daemon restart without a reboot */
    CHECK(reboot_wait_s(&m, 43, 60) == 0);             /* two starts since */
    CHECK(reboot_wait_s(&m, 12345678, 60) == 540);     /* unrelated (random) boot: uptime bound */
    CHECK(reboot_wait_s(&m, 40, 60) == 540);           /* counter went back */
    put_file(p, "hamib-reboot 1\nboot 3\n", 0644);     /* incomplete */
    CHECK(reboot_mark_load(p, &m) == -1 && !m.valid);
    put_file(p, "garbage\nboot 3\nuptime 4\n", 0644);
    CHECK(reboot_mark_load(p, &m) == -1);

    snprintf(p, sizeof p, "rm -rf '%s'", root);
    CHECK(system(p) == 0);
}

static void test_b64(void)
{
    unsigned char out[32];
    char enc[32];
    CHECK(b64_decode("TUFTS0VE", 8, out, sizeof out) == 6 && memcmp(out, "MASKED", 6) == 0);
    CHECK(b64_decode("YQ==", 4, out, sizeof out) == 1 && out[0] == 'a');
    CHECK(b64_decode("@@", 2, out, sizeof out) == -1);
    CHECK(b64_encode((const unsigned char *)"ab", 2, enc, sizeof enc) == 4);
    CHECK_STR(enc, "YWI=");
}

int main(int argc, char **argv)
{
    const char *fx = argc > 1 ? argv[1] : "tests/fixtures";
    log_open("-", 0, LOG_ERR);
    test_dsi();
    test_map();
    test_value_truth();
    test_captures(fx);
    test_push();
    test_location();
    test_extra();
    test_messages_cap();
    test_utf8();
    test_messages_long();
    test_json();
    test_http();
    test_conf();
    test_ws();
    test_control();
    test_dns();
    test_events(fx);
    test_hold();
    test_drive(fx);
    test_b64();
    test_reboot();
    printf("unit tests: %d checks, %d failed\n", g_count, g_fail);
    return g_fail ? 1 : 0;
}
