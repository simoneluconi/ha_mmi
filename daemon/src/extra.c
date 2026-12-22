/* hamib: AdBlue data and engine_running from the HMI module's extra file. See extra.h. */
#include "extra.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Map lines of the published sensors. The method is the file key the value comes from; the
 * values are set by extra_eval, so only the meta data (unit, class, icon, name, enum options,
 * @slow, @diag) of these lines is used. The AdBlue sensors are @slow: their changes never open
 * a coalescing window. engine_running is not: a start or stop is pushed at once (automations). */
const char *const extra_lines[XS_N] = {
    [XS_RANGE] = "hamib_extra#scr_range - adblue_range int km distance mdi:water AdBlue range @slow",
    [XS_LEVEL] = "hamib_extra#scr_level - adblue_level int % - mdi:water-percent AdBlue level @slow",
    [XS_REFILL] = "hamib_extra#scr_refill_min - adblue_refill raw L volume_storage mdi:water-plus "
                  "AdBlue refill @slow",
    [XS_REFILL_MAX] = "hamib_extra#scr_refill_max - adblue_refill_max raw L volume_storage "
                      "mdi:water-plus-outline AdBlue refill max @slow",
    [XS_TANK] = "hamib_extra#scr_tank_volume - adblue_tank_volume raw L volume_storage mdi:storage-tank "
                "AdBlue tank volume @slow @diag",
    [XS_STATUS] = "hamib_extra#scr_status - adblue_status enum:0=init,1=normal,2=warning_1,3=warning_2,"
                  "4=system_error,5=tilt,6=frozen,7=warning_3 - enum mdi:water-check AdBlue status @slow",
    [XS_ENGINE] = "hamib_extra#engine_running - engine_running bool - running mdi:engine Engine running",
};

const char *const extra_scr_states[8] = {"init", "normal", "warning_1", "warning_2",
                                         "system_error", "tilt", "frozen", "warning_3"};

static const char *const k_keys[XK_N] = {
    [XK_VINFO_N] = "vinfo_n", [XK_VINFO_VALID] = "vinfo_valid", [XK_SCR_VIEW] = "scr_view",
    [XK_SCR_N] = "scr_n", [XK_SCR_VALID] = "scr_valid", [XK_SCR_RANGE] = "scr_range",
    [XK_SCR_RANGE_UNIT] = "scr_range_unit", [XK_SCR_LEVEL] = "scr_level",
    [XK_SCR_REFILL_MIN] = "scr_refill_min", [XK_SCR_REFILL_MAX] = "scr_refill_max",
    [XK_SCR_TANK_VOLUME] = "scr_tank_volume", [XK_SCR_VOLUME_UNIT] = "scr_volume_unit",
    [XK_SCR_STATUS] = "scr_status", [XK_VIEW_ENGINE_SPEED] = "view_engine_speed",
    [XK_ENGINE_RUNNING] = "engine_running",
};

/* no libm (see map.c) */
static int finite_x(double x)
{
    return x == x && x - x == 0;
}

static double nan_x(void)
{
    volatile double z = 0;
    return z / z;
}

static double num(const char *s, size_t n)
{
    char tmp[48], *end;
    double x;
    if (n == 0 || n >= sizeof tmp)
        return nan_x();
    memcpy(tmp, s, n);
    tmp[n] = 0;
    x = strtod(tmp, &end);
    return *end ? nan_x() : x; /* "nan" parses to NaN; trailing junk is not a number */
}

static int span_is(const char *p, size_t n, const char *z)
{
    return strlen(z) == n && memcmp(p, z, n) == 0;
}

int extra_parse(const char *buf, size_t n, struct extra_data *d)
{
    const char *p, *end = buf + n;
    int lines = 0, k;

    memset(d, 0, sizeof *d);
    if (n == 0)
        return EXTRA_EMPTY;
    if (n > EXTRA_FILE_MAX)
        return EXTRA_MALFORMED; /* first: a cut read has no final newline either */
    if (buf[n - 1] != '\n')
        return EXTRA_TRUNCATED;
    if (memchr(buf, 0, n))
        return EXTRA_MALFORMED;
    for (p = buf; p < end;) {
        const char *nl = memchr(p, '\n', (size_t)(end - p)), *le = nl, *eq;
        if (le > p && le[-1] == '\r')
            le--;
        if (le > p)
            lines++;
        eq = memchr(p, '=', (size_t)(le - p));
        if (eq) { /* a line without '=' is ignored, like an unknown key */
            size_t kn = (size_t)(eq - p), vn = (size_t)(le - eq - 1);
            if (span_is(p, kn, "extra_state")) {
                d->state = span_is(eq + 1, vn, "on") ? EXTRA_ON : span_is(eq + 1, vn, "paused") ? EXTRA_PAUSED : 0;
            } else {
                for (k = 0; k < XK_N; k++) {
                    if (span_is(p, kn, k_keys[k])) {
                        d->has[k] = 1;
                        d->v[k] = num(eq + 1, vn);
                        break;
                    }
                }
            }
        }
        p = nl + 1;
    }
    if (!lines)
        return EXTRA_EMPTY;
    if (!d->state)
        return EXTRA_NO_STATE;
    return EXTRA_OK;
}

const char *extra_error(int rc)
{
    switch (rc) {
    case EXTRA_OK: return "ok";
    case EXTRA_UNCHANGED: return "unchanged";
    case EXTRA_MISSING: return "no file";
    case EXTRA_EMPTY: return "empty";
    case EXTRA_TRUNCATED: return "truncated (no final newline)";
    case EXTRA_MALFORMED: return "malformed (larger than 4096 bytes, or binary)";
    case EXTRA_NO_STATE: return "extra_state missing or not on/paused";
    }
    return "?";
}

int extra_check(struct loc_src *s, const char *path, struct extra_data *d)
{
    char *buf;
    size_t len;
    int rc = src_read(s, path, EXTRA_FILE_MAX + 1, &buf, &len);
    if (rc == LOC_UNCHANGED)
        return EXTRA_UNCHANGED;
    if (rc != LOC_OK)
        return EXTRA_MISSING;
    rc = extra_parse(buf, len, d);
    free(buf);
    src_done(s, rc != EXTRA_EMPTY && rc != EXTRA_TRUNCATED);
    return rc;
}

/* an integer value of the file, else -1 (missing, NaN, fraction, out of range) */
static int ival(const struct extra_data *d, int k)
{
    double x = d->v[k];
    if (!d->has[k] || !finite_x(x) || x < -1000000 || x > 1000000 || x != (double)(long)x)
        return -1;
    return (int)x;
}

static void put_null(struct extra_out *o, int i)
{
    o->set[i] = 1;
    o->v[i].t = JT_NULL;
    o->v[i].s[0] = 0;
}

static void put_num(struct extra_out *o, int i, double x, int decimals)
{
    o->set[i] = 1;
    o->v[i].t = JT_NUM;
    loc_fmt(x, decimals, o->v[i].s, sizeof o->v[i].s);
}

/* A volume (refill, tank): litres only (scr_volume_unit 2 = VOLUMEUNIT_LITER). */
static void put_volume(const struct extra_data *d, struct extra_out *o, int i, int k)
{
    double x = d->v[k];
    if (!d->has[k] || !d->has[XK_SCR_VOLUME_UNIT])
        return; /* keep: nothing to interpret */
    if (ival(d, XK_SCR_VOLUME_UNIT) == 2 && finite_x(x) && x >= 0 && x <= 1000)
        put_num(o, i, x, 2);
    else
        put_null(o, i); /* nan, implausible, or another unit */
}

/* engine_running: on/off from the module's samples, null when unknown or not on this car,
 * kept when the file has no value (no sample yet in this ignition cycle, engine=off). */
static void engine_eval(const struct extra_data *d, struct extra_out *o)
{
    int x;
    if (d->has[XK_VIEW_ENGINE_SPEED] && ival(d, XK_VIEW_ENGINE_SPEED) == 0) {
        o->engine = EW_NOT_EXISTING; /* the car says it has no engine speed */
        put_null(o, XS_ENGINE);
        return;
    }
    if (!d->has[XK_ENGINE_RUNNING]) {
        o->engine = EW_NONE;
        return;
    }
    x = ival(d, XK_ENGINE_RUNNING);
    if (x == 0 || x == 1) {
        o->engine = x ? EW_RUNNING : EW_STOPPED;
        o->set[XS_ENGINE] = 1;
        o->v[XS_ENGINE].t = JT_BOOL;
        scopy(o->v[XS_ENGINE].s, sizeof o->v[XS_ENGINE].s, x ? "true" : "false", (size_t)-1);
    } else {
        o->engine = EW_UNKNOWN; /* -1, or anything else */
        put_null(o, XS_ENGINE);
    }
}

void extra_eval(const struct extra_data *d, struct extra_out *o)
{
    int i, view, x;
    memset(o, 0, sizeof *o);
    if (d->state != EXTRA_ON) {
        o->why = XW_PAUSED;
        o->engine = EW_NONE;
        return;
    }
    engine_eval(d, o); /* not gated by the AdBlue view options and validity below */
    if (ival(d, XK_VINFO_N) <= 0 || !d->has[XK_SCR_VIEW]) {
        o->why = XW_NO_DATA;
        return;
    }
    if (ival(d, XK_VINFO_VALID) != 1) {
        o->why = XW_VIEW_INVALID;
        o->code = ival(d, XK_VINFO_VALID);
        return;
    }
    view = ival(d, XK_SCR_VIEW);
    if (view == 0) { /* the car says AdBlue does not exist */
        o->why = XW_NOT_EXISTING;
        for (i = 0; i < XS_ADBLUE_N; i++)
            put_null(o, i);
        return;
    }
    if (view != 2) {
        o->why = XW_NOT_ACCESSIBLE;
        o->code = view;
        return;
    }
    if (ival(d, XK_SCR_N) <= 0) {
        o->why = XW_NO_DATA;
        return;
    }
    if (ival(d, XK_SCR_VALID) != 1) {
        o->why = XW_INVALID;
        o->code = ival(d, XK_SCR_VALID);
        return;
    }
    o->why = XW_PUBLISHED;
    /* each value: missing = keep, unusable = null */
    if (d->has[XK_SCR_RANGE] && d->has[XK_SCR_RANGE_UNIT]) {
        x = ival(d, XK_SCR_RANGE);
        if (ival(d, XK_SCR_RANGE_UNIT) == 0 && x >= 0 && x <= 100000) /* 0 = km, 1 = mi */
            put_num(o, XS_RANGE, x, 0);
        else
            put_null(o, XS_RANGE);
    }
    if (d->has[XK_SCR_LEVEL]) {
        x = ival(d, XK_SCR_LEVEL);
        /* percent, inferred (45 with a 12 l tank and 6 l to refill; the stock HMI's segment
         * thresholds are 0..100); above 100 (a byte, 0..255) is not a level: invalid */
        if (x >= 0 && x <= 100)
            put_num(o, XS_LEVEL, x, 0);
        else
            put_null(o, XS_LEVEL);
    }
    put_volume(d, o, XS_REFILL, XK_SCR_REFILL_MIN);
    put_volume(d, o, XS_REFILL_MAX, XK_SCR_REFILL_MAX);
    put_volume(d, o, XS_TANK, XK_SCR_TANK_VOLUME);
    if (d->has[XK_SCR_STATUS]) {
        x = ival(d, XK_SCR_STATUS);
        if (x >= 0 && x < 8) {
            o->set[XS_STATUS] = 1;
            o->v[XS_STATUS].t = JT_STR;
            scopy(o->v[XS_STATUS].s, sizeof o->v[XS_STATUS].s, extra_scr_states[x], (size_t)-1);
        } else {
            put_null(o, XS_STATUS);
        }
    }
}

const char *extra_why(int why)
{
    switch (why) {
    case XW_PUBLISHED: return "published";
    case XW_PAUSED: return "paused by the module, last values kept";
    case XW_NO_DATA: return "no data yet, last values kept";
    case XW_VIEW_INVALID: return "view options not valid, last values kept: vinfo_valid";
    case XW_NOT_EXISTING: return "not existing on this car (scr_view=0), values cleared";
    case XW_NOT_ACCESSIBLE: return "not accessible, last values kept: scr_view";
    case XW_INVALID: return "data not valid, last values kept: scr_valid";
    }
    return "?";
}

const char *extra_engine_why(int engine)
{
    switch (engine) {
    case EW_NONE: return "no value in the file, last value kept";
    case EW_RUNNING: return "running";
    case EW_STOPPED: return "stopped";
    case EW_UNKNOWN: return "unknown (no valid engine speed), null";
    case EW_NOT_EXISTING: return "not existing on this car (view_engine_speed=0), null";
    }
    return "?";
}

int extra_sensor_id(int i, char *out, size_t osz)
{
    const char *p = extra_lines[i], *e;
    int f;
    for (f = 0; f < 2; f++) { /* skip the key and the field path */
        p = strchr(p, ' ');
        if (!p)
            return -1;
        p++;
    }
    e = strchr(p, ' ');
    if (!e || (size_t)(e - p) >= osz)
        return -1;
    memcpy(out, p, (size_t)(e - p));
    out[e - p] = 0;
    return 0;
}

int extra_add_sensors(struct map *m, struct extra_map *x, char *err, size_t errsz)
{
    int i, j, added = 0, rc = 0;
    for (i = 0; i < XS_N; i++) {
        char id[48], e2[160];
        x->sid[i] = -1;
        if (extra_sensor_id(i, id, sizeof id))
            continue;
        for (j = 0; j < m->n && strcmp(m->s[j].id, id) != 0; j++)
            ;
        if (j < m->n)
            continue; /* the map defines it: the map is the source */
        if (map_add_line(m, extra_lines[i], e2, sizeof e2) != 1) {
            snprintf(err, errsz, "%s: %s", id, e2);
            rc = -1;
            continue;
        }
        x->sid[i] = m->n - 1;
        added++;
    }
    return rc ? rc : added;
}
