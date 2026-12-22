/*
 * hamib: sensor map (ha_sensors.map) and value transforms.
 *
 * One mapping per line (grammar of tools/decoder/README.md, "Sensor map"):
 *   <interface-short>#<method> <field-path>[?<guard>] <sensor_id> <transforms> <unit|-> <device_class|-> <icon|-> <name...>
 *
 * field-path  dot-separated 0-based indices into the FIRST argument; "-" = the argument itself
 * guard       cond[&cond...], cond = <path>=<v>[,<v>...] (OR within, AND between); if it
 *             fails the line does not apply
 * transforms  step[|step...] left to right: raw int bool float_bits double_bits scale:<f>
 *             offset:<f> recip:<k> round:<n> neg_if:<path>=<v>[,<v>] enum:<a=b,c=d> b64
 *             na_le:<f> / na_ge:<f> (hamib extension: value <= f / >= f becomes null)
 *             hold:<ms> (hamib extension, anywhere in the pipeline, applies to the result: a
 *             change to the rest value 0/off/false is delayed until <ms> after the last
 *             non-rest value, e.g. a blinker toggling every 400 ms reads "on" while blinking)
 * Several lines may share a sensor_id: for one update the first line whose guard holds wins;
 * if none holds the sensor becomes unavailable (null). The first line of an id defines
 * its unit/device_class/icon/name. Lines starting with '#' are comments.
 * Optional trailing token "@slow" (after the name; hamib extension, backwards compatible):
 * changes of this sensor do not trigger an immediate push, they wait for the regular interval.
 * Optional trailing token "@diag" (hamib extension, may be combined with @slow in any order):
 * the schema marks the entity as diagnostic ("entity_category": "diagnostic").
 *
 * Validity: an update* whose trailing int flag is not 1, or whose first argument is '$',
 * makes every sensor of that line unavailable.
 *
 * Special sensor ids:
 *   _ignition (or the id named by the ignition_sensor config key; "ignition" is used when the
 *   map has no _ignition)    power trigger: ON/true/1 = on, OFF/false/0 = off
 *   _gps_lat _gps_lon _gps_acc _gps_speed _gps_heading   -> "location" object
 * Ids starting with '_' are internal and never sent as sensors.
 */
#ifndef HAMIB_MAP_H
#define HAMIB_MAP_H

#include <stddef.h>
#include "dsi.h"

#define MAP_MAX 200           /* mapping lines, and also distinct sensors */
#define VAL_MAX 64
#define MAX_STEPS 8
#define MAX_CONDS 4

enum { XF_RAW, XF_INT, XF_BOOL, XF_FLOAT_BITS, XF_DOUBLE_BITS, XF_SCALE, XF_OFFSET, XF_RECIP,
       XF_ROUND, XF_NEG_IF, XF_ENUM, XF_B64, XF_NA_LE, XF_NA_GE };
enum { JT_NONE = 0, JT_NULL, JT_NUM, JT_STR, JT_BOOL };

struct value {
    int t;                     /* JT_* */
    char s[VAL_MAX];           /* JSON-ready number text, plain string, or "true"/"false" */
};

struct xpath {
    int path[DSI_MAX_DEPTH];
    int depth;
};

struct cond {                  /* <path>=<v>[,<v>...] ; values live in def->text at off/len */
    struct xpath at;
    unsigned short off, len;
};

struct step {
    int k;                     /* XF_* */
    double f;                  /* scale/offset/recip/round argument */
    struct cond c;             /* neg_if: path + values;  enum: off/len of "a=b,c=d" */
};

struct sensor_def {            /* one map line */
    char iface[64];
    char method[64];
    struct xpath at;
    struct cond conds[MAX_CONDS];
    int nconds;
    struct step steps[MAX_STEPS];
    int nsteps;
    char text[400];            /* guard + transform text referenced by cond/step offsets */
    int sid;                   /* index into map.s */
    int hold_ms;               /* "hold:<ms>" step (not part of the value pipeline) */
};

struct sensor_meta {           /* one distinct sensor id */
    char id[48];
    char unit[16];
    char device_class[32];
    char icon[48];
    char name[64];
    int internal;              /* id starts with '_' */
    int binary;                /* last step bool, or enum with only ON/OFF targets */
    int slow;                  /* "@slow": changes wait for the regular interval */
    int diag;                  /* "@diag": entity_category diagnostic in the schema */
    int hold_ms;               /* "hold:<ms>": a change to the rest value (0/off/false) only
                                  applies <ms> after the last non-rest value (debounce) */
    int is_enum;               /* last step enum */
    int first_def;             /* index of its first line in map.d */
};

struct map {
    struct sensor_def d[MAP_MAX];
    int nd;
    struct sensor_meta s[MAP_MAX];
    int n;
    int ign;                   /* sensor index of the ignition trigger or -1 */
    int gps[5];                /* lat, lon, acc, speed, heading; -1 if absent */
};

void map_init(struct map *m);
/* Parse one line. Returns 1 if added, 0 for blank/comment, -1 error (message in err). */
int map_add_line(struct map *m, const char *line, char *err, size_t errsz);
/* Resolve special ids. ign_id: configured ignition sensor id or "" for the default. */
void map_finish(struct map *m, const char *ign_id);
int map_load(struct map *m, const char *path, const char *ign_id, char *err, size_t errsz);

/* Does the line's interface/method match this def (interface-short or a dotted FQN suffix)? */
int map_match(const struct sensor_def *d, const struct dsi_line *l);
/* Guard check: 1 holds, 0 not. */
int map_guard(const struct sensor_def *d, const struct dsi_line *l);
/* Extract + transform (guard not checked). 0 with *out set (JT_NULL = unavailable), -1 if the
 * field does not exist. */
int map_apply(const struct sensor_def *d, const struct dsi_line *l, struct value *out);

/* Is this method's payload sensitive (VIN etc.)? Such lines are never mapped. */
int dsi_sensitive_method(const char *m, size_t n);

const char *map_kind(const struct sensor_meta *s);          /* "binary_sensor" | "sensor" */
const char *map_state_class(const struct map *m, const struct sensor_meta *s);
/* Enum targets of the sensor's first line (for device_class enum "options"). Calls fn per option. */
void map_enum_options(const struct map *m, const struct sensor_meta *s,
                      void (*fn)(void *ctx, const char *opt), void *ctx);
/* Interpret a value as on/off: 1, 0, or -1 unknown. */
int value_truth(const struct value *v);

#endif
