/*
 * hamib: car state (latest value per sensor), push body builder for the
 * audi_mmi protocol v1, response/command handling and state persistence.
 * Pure logic, no network: unit-tested on the host.
 */
#ifndef HAMIB_CAR_H
#define HAMIB_CAR_H

#include <stddef.h>
#include <stdint.h>
#include "location.h"
#include "map.h"

#define MAX_RES 32          /* pending acks/results (HA queues at most 20 commands) */
#define DONE_RING 64        /* recently executed command ids */
#define CMD_ID_MAX 64
/* message text: HA allows 500 characters, i.e. at most 2000 UTF-8 bytes (+ NUL) */
#define MSG_TEXT_MAX (2000 + 1)
/* one messages.log line: "<uptime> <id> <text>" (+ NUL) */
#define MSG_LINE_MAX (MSG_TEXT_MAX + CMD_ID_MAX + 16)

struct sstate {
    struct value v;
    unsigned ver;            /* bumps on every change */
    unsigned sent_ver;       /* ver last delivered to HA */
    unsigned seen;           /* bumps on every value applied in this run, changed or not (not
                                persisted: tells values of this run from restored ones) */
    /* hold:<ms> debounce */
    int64_t last_active_ms;  /* last time a non-rest value was seen */
    int has_held;            /* a rest value waits until held_until */
    struct value held;
    int64_t held_until;
};

struct cmd_res {
    char id[CMD_ID_MAX];
    int ok;
    char msg[64];
};

/* Position from the HMI module's location file (used when the map has no _gps_* ids). */
struct car_loc {
    int have;                /* a usable fix is stored */
    struct loc_fix fix;
    unsigned ver;            /* bumps on every new fix (new ts) */
    unsigned sent_ver;       /* ver last delivered to HA */
    int stale;               /* set by the daemon: ts unchanged too long with the ignition on;
                                a stale fix is not repeated in full pushes */
};

/* Numeric fields of a command for the hook: -1 when missing or not a non-negative number. */
struct cmd_info {
    int age_s;               /* seconds since Home Assistant queued it */
    int ttl_s;               /* seconds it stays queued */
};

struct car {
    const struct map *map;
    char car_id[64];
    struct sstate st[MAP_MAX];
    struct car_loc loc;     /* location file (not persisted: the file outlives a daemon restart) */
    int ignition;           /* -1 unknown, 0 off, 1 on */
    int ignition_assume_on; /* report "ignition": true while unknown (ignition_unknown=infer) */
    int awake_field;        /* the next body's "awake": CAR_AWAKE_* (none = no key at all) */
    int64_t now_ms;         /* clock for hold:<ms>, set by the caller (monotonic ms) */
    unsigned boot;
    unsigned seq;
    int startup_done;        /* a "startup" push (with schema) was accepted */
    struct cmd_res res[MAX_RES];
    int nres;
    char done[DONE_RING][CMD_ID_MAX];
    int done_pos;
    int interval_s_server;   /* from the last response, 0 = none */
    int changed_since_save;
    /* message output */
    char messages_path[256];
    int messages_keep;
    long lines_seen, lines_bad;
    /* Other command types (tunnel_open, tunnel_close, reboot_mmi): return 0 to accept (the
     * caller reports the outcome with car_add_result), -1 for "unsupported". */
    int (*cmd_hook)(void *ctx, const char *id, const char *type, const struct cmd_info *ci);
    void *cmd_ctx;
};

struct push_snap {
    unsigned ver[MAP_MAX];
    unsigned char inc[MAP_MAX];
    int nres;
    int startup;
    int loc_inc;             /* the push carries the location file's fix ... */
    unsigned loc_ver;        /* ... with this ver */
};

enum { CAR_CHANGED = 1, CAR_IGNITION = 2, CAR_FAST = 4 /* a change of a non-@slow sensor */ };

/* "awake" in the push body: left out (every push with the ignition on or unknown, and every
 * push with awake_reporting=0), true (the car keeps reporting while the MMI runs with the
 * ignition off), false (it stops reporting now). */
enum { CAR_AWAKE_NONE = 0, CAR_AWAKE_TRUE = 1, CAR_AWAKE_FALSE = 2 };

/* Does this mmi_power_state value (the map's POWERSTATE_* enum target) say that the MMI goes
 * down? off, critical_temperature, standby_power_save. Awake reporting stops on it. */
int car_power_state_stops(const char *state);

void car_init(struct car *c, const struct map *m);
/* Parse and apply one raw line (without CR/LF). Returns CAR_* flags. */
int car_line(struct car *c, const char *line, size_t len);
int car_feed(struct car *c, const struct dsi_line *l);
/* Set one sensor from another source (the extra file): the same rules as a map value (version
 * counter, @slow, hold). Returns CAR_* flags. */
int car_set(struct car *c, int sid, const struct value *v);
/* Apply held rest values whose hold expired at c->now_ms. Returns CAR_* flags. */
int car_tick(struct car *c);
/* Earliest pending hold deadline, or 0 if none. */
int64_t car_next_hold(const struct car *c);
/* Does the map define _gps_* ids? Then the map is the location source, not the file. */
int car_map_has_gps(const struct car *c);
/* Store a fix from the location file. Returns 1 if it is new (ts changed), else 0. */
int car_set_location(struct car *c, const struct loc_fix *f);
/* Drop the stored fix (send_location=0): nothing pending, nothing in full pushes. */
void car_clear_location(struct car *c);
/* Something worth pushing (changed public sensors, location, pending acks)? */
int car_has_changes(const struct car *c, int send_location);
/* Something that should go out promptly (non-@slow sensor changes; not command results)? */
int car_has_fast_changes(const struct car *c);
/* Build the request body. full = send every known value. Returns length or -1. */
int car_build_push(struct car *c, const char *event, int full, int send_location, unsigned uptime,
                   char *buf, size_t sz, struct push_snap *snap);
/* The push was accepted (HTTP 2xx): mark values as sent, drop delivered acks. */
void car_push_ok(struct car *c, const struct push_snap *snap);
/* Handle a response body. Returns the number of new commands, or -1 on bad JSON. */
int car_handle_response(struct car *c, const char *body, size_t n, unsigned uptime);
/* Queue a command result for the next push (deferred commands). */
void car_add_result(struct car *c, const char *id, int ok, const char *msg);
/* The result for id that is still waiting for delivery, or NULL (delivered or never added). */
struct cmd_res *car_find_result(struct car *c, const char *id);

int car_state_save(struct car *c, const char *path);
int car_state_load(struct car *c, const char *path);

/* Append a line to a file keeping only the last `keep` lines (atomic rewrite). */
int messages_append(const char *path, int keep, const char *line);

#endif
