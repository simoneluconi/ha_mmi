/*
 * hamib: AdBlue (SCR) data from the extra file of the HMI module (/tmp/hamib_extra).
 *
 * The module (a separate project, jar 0.8) subscribes to DSI attributes that the stock HMI does
 * not ask for on this car and writes what arrives: plain ASCII, one key=value per line, a final
 * newline, atomically (temp file + rename, or an in-place rewrite on /dev/shmem), at most every
 * 5 s and only when something changed. With the ignition off it writes extra_state=paused once
 * and keeps the last values. Unknown keys are ignored; the key order does not matter.
 *
 * Only the AdBlue group is published (the other groups are invalid or NOT_EXISTING on the test
 * car): vinfo (view options, scr_view = scrInfo) and scr (DynamicVehicleInfoSCR). Pure logic plus
 * one stat/read: unit-tested on the host.
 */
#ifndef HAMIB_EXTRA_H
#define HAMIB_EXTRA_H

#include <stddef.h>
#include "location.h"
#include "map.h"

#define EXTRA_FILE_MAX 4096  /* a larger file is not the module's file */

enum {
    EXTRA_OK = 0,      /* parsed: *d holds the state and the keys found */
    EXTRA_UNCHANGED,   /* stat signature unchanged: not read */
    EXTRA_MISSING,     /* no file (extra=off on the module side, or not written yet) */
    EXTRA_EMPTY,       /* empty file or only blank lines */
    EXTRA_TRUNCATED,   /* no final newline: being written, read again */
    EXTRA_MALFORMED,   /* larger than EXTRA_FILE_MAX, or a NUL byte */
    EXTRA_NO_STATE     /* extra_state missing or neither "on" nor "paused" */
};

enum { EXTRA_ON = 1, EXTRA_PAUSED = 2 };

/* Keys read from the file (others are ignored). */
enum {
    XK_VINFO_N, XK_VINFO_VALID, XK_SCR_VIEW, XK_SCR_N, XK_SCR_VALID, XK_SCR_RANGE,
    XK_SCR_RANGE_UNIT, XK_SCR_LEVEL, XK_SCR_REFILL_MIN, XK_SCR_REFILL_MAX, XK_SCR_TANK_VOLUME,
    XK_SCR_VOLUME_UNIT, XK_SCR_STATUS, XK_N
};

struct extra_data {
    int state;                 /* EXTRA_ON or EXTRA_PAUSED */
    unsigned char has[XK_N];   /* the key is in the file */
    double v[XK_N];            /* its value; NaN for "nan" or text that is not a number */
};

/* The published sensors, in this order (extra_lines). */
enum { XS_RANGE, XS_LEVEL, XS_REFILL, XS_REFILL_MAX, XS_TANK, XS_STATUS, XS_N };

/* What happened to the AdBlue group in one evaluation. */
enum {
    XW_PUBLISHED,      /* vinfo_valid=1, scr_view=2, scr_valid=1: values set */
    XW_PAUSED,         /* extra_state=paused: last values kept */
    XW_NO_DATA,        /* vinfo or scr not received yet (<g>_n 0 or keys missing): kept */
    XW_VIEW_INVALID,   /* vinfo_valid is not 1: kept */
    XW_NOT_EXISTING,   /* scr_view=0: the car has no AdBlue data, values cleared (null) */
    XW_NOT_ACCESSIBLE, /* scr_view 1 or -1 (e.g. bus asleep around ignition off): kept */
    XW_INVALID         /* scr_valid is not 1: kept */
};

struct extra_out {
    int why;                   /* XW_* */
    int code;                  /* the view state / valid flag behind why (-1 if not a number) */
    unsigned char set[XS_N];   /* 1 = store v[i] (a value or null), 0 = keep the last value */
    struct value v[XS_N];
};

/* Sensor index of each XS_* in the map, -1 if the map defines that id itself (the map wins)
 * or there was no room. */
struct extra_map {
    int sid[XS_N];
};

/* Map lines of the published sensors (the pseudo interface hamib_extra never matches a tracer
 * line; the method names the file key). tools/gen_sensors_md.py reads them from extra.c. */
extern const char *const extra_lines[XS_N];
/* adblue_status names, index = SCRSTATE_* (0..7) */
extern const char *const extra_scr_states[8];

/* Parse the file content (n bytes). Returns EXTRA_OK or an error. */
int extra_parse(const char *buf, size_t n, struct extra_data *d);
const char *extra_error(int rc);
/* stat the file; read and parse it only when mtime/size/inode changed (or after
 * LOC_REREAD_CHECKS unchanged stats). An empty or truncated read is not remembered. */
int extra_check(struct loc_src *s, const char *path, struct extra_data *d);
/* The publish rules: which sensors get which value, which keep the last one. */
void extra_eval(const struct extra_data *d, struct extra_out *o);
const char *extra_why(int why);
/* The sensor id of extra_lines[i]. Returns 0, or -1 if it does not fit. */
int extra_sensor_id(int i, char *out, size_t osz);
/* Add the sensor lines to the map (after map_load, before the state file is loaded). An id
 * the map already defines is skipped (x->sid -1). Returns the number of lines added, or -1
 * (message in err) if one could not be added. */
int extra_add_sensors(struct map *m, struct extra_map *x, char *err, size_t errsz);

#endif
