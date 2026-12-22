/*
 * hamib: Audi MHI2 -> Home Assistant (audi_mmi integration) bridge.
 *
 *   hamib [-c CONFIG] [run]        daemon (default)
 *   hamib [-c CONFIG] status       print the status file
 *   hamib [-c CONFIG] enable       set enabled=1 in the settings file
 *   hamib [-c CONFIG] disable      set enabled=0 in the settings file
 *   hamib [-c CONFIG] check        one test push, print the HTTP result (network!)
 *   hamib [-c CONFIG] [-m MAP] parse FILE   offline: run a capture through the map
 *   hamib [-c CONFIG] record [DIR|--stop]   raw tracer recorder for test drives
 *   hamib --version
 *
 * Power rules: no wake locks, no power-manager calls. On ignition-off one final
 * push within final_timeout_s, then no network until ignition is on again.
 */
#include "car.h"
#include "conf.h"
#include "control.h"
#include "extra.h"
#include "http.h"
#include "log.h"
#include "map.h"
#include "net.h"
#include "reboot.h"
#include "record.h"
#include "tunnel.h"
#include "util.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

extern const char hamib_ca_pem[];
extern const size_t hamib_ca_pem_len;

#define LBUF 16384
#define BODY_MAX (64 * 1024)
/* HA queues up to 20 commands: messages of up to 2000 UTF-8 bytes (6000 when \u-escaped)
 * or send_command data of up to 4 KB each, so a full queue is ~85-125 KB of JSON. A response
 * that did not fit failed the push, and HA re-sent the same commands forever. */
#define RESP_MAX (128 * 1024)

enum { ST_OK, ST_OFFLINE, ST_DISABLED, ST_AUTH, ST_ERROR };
static const char *const k_state[] = {"ok", "offline", "disabled", "auth_error", "error"};

struct app {
    struct conf conf;
    struct settings set;
    struct map map;
    struct car car;
    struct net *net;
    char *ca_buf;
    struct tunnel *tun;
    int tun_open_req, tun_close_req, tun_connecting;
    int64_t tun_refused_until;  /* ignore tunnel_open until then (after a refusal/failure) */
    char tun_refused_why[64];
    char tun_open_id[CMD_ID_MAX], tun_close_id[CMD_ID_MAX];

    /* reboot_mmi: accepted, waiting until HA has the result, then the reboot */
    int reboot_pending;
    int reboot_kick;           /* a reboot_mmi result was added: deliver it promptly */
    char reboot_id[CMD_ID_MAX];
    int64_t reboot_next_try, reboot_deadline;
    struct reboot_mark reboot_last; /* in memory, for a reboot_path that cannot be written */

    /* control socket: HA pokes, the daemon pushes at once (ignition on only) */
    struct control *ctl;
    int ctl_fails;             /* consecutive failed opens / short-lived connections */
    int64_t ctl_retry_at;      /* no open attempt before this */
    int ctl_long_wait;         /* ctl_retry_at is the 10 min wait after a 404/400/401/403 */
    int ctl_last_http;         /* HTTP status of the last refused upgrade (log it once) */
    int64_t ctl_up_at;
    int poke_pending;          /* a poke arrived: push now (CTL_POKE_GAP_MS after the last push) */
    int last_new_cmds;         /* new commands in the last push response */

    int dsi_fd;
    char lbuf[LBUF];
    size_t llen;
    int ldiscard;
    int64_t dsi_next_try;
    int dsi_backoff_s;

    struct tls_conn *conn;     /* kept-alive HTTPS connection (ignition on only) */
    int64_t conn_last_use;
    int64_t last_line_ms;      /* last line from the DSI stream (ignition_unknown=infer) */
    int64_t dsi_connected_at;
    int64_t off_confirm_at;    /* unconfirmed ignition-off (startup grace), 0 = none */
    int ever_on;               /* the ignition was on at some point in this boot */
    int last_net_rc;           /* NET_ERR_* of the last failed push */
    int64_t final_next_try;    /* final push: next attempt (network retries) */
    int final_attempts;
    int64_t final_retry_until; /* final push: give up and park after this */

    int64_t next_push_at;      /* regular interval: slow changes, heartbeat base */
    int64_t hold_until;        /* first_push_delay after start / ignition on */
    int64_t fast_due;          /* coalesced push for fast changes, 0 = none */
    int64_t last_push_try;
    int64_t backoff_until;
    int net_backoff_s;
    int parked;
    int final_pending;
    int64_t final_deadline;
    int ign_on_pending;
    int64_t *cur_deadline;

    int state;
    unsigned last_ok_s;
    char last_error[160];
    int status_dirty;
    int64_t status_written;
    int64_t next_settings_check;
    int64_t next_state_save;

    /* location file of the HMI module (when the map has no _gps_* ids) */
    struct loc_src loc_src;
    int64_t next_file_check;   /* location and extra file: a stat every 2 s */
    int64_t loc_clock;         /* last new ts, or ignition on / start if later (staleness) */
    int loc_last_rc;           /* last loc_check result, to log each problem once */

    /* extra file of the HMI module (AdBlue) */
    struct loc_src extra_src;
    struct extra_map extra;    /* sensor index of each adblue_* id */
    int extra_last_rc;         /* last extra_check result, to log each problem once */
    int extra_state;           /* for the status file: 0 none, EXTRA_ON, EXTRA_PAUSED */
    int extra_why, extra_code; /* last XW_* outcome (not XW_PAUSED), logged on change */
    int engine_why;            /* last EW_* applied (engine_running), logged on change */

    /* awake reporting: pushes while the MMI runs with the ignition off (parked) */
    int awake_on;              /* active now (see awake_block) */
    int64_t awake_since;       /* first active in this ignition-off period (awake_max_s), 0 = not yet */
    int awake_capped;          /* awake_max_s reached: no more until the ignition is on */
    int awake_announced;       /* the last accepted push said "awake": true */
    int sleep_push_due;        /* send one "awake": false push */
    int awake_push;            /* the push in flight is an awake push: a shutdown signal aborts it */
    int awake_aborted;         /* ... and one did */
    int pwr_sid;               /* sensor index of mmi_power_state, -1 = none in the map */
    unsigned pwr_seen;         /* its seen counter when last checked (values of this run only) */
    int pwr_stop;              /* the last power state of this run says the MMI goes down */
    char pwr_last[32];         /* the last value logged */

    char body[BODY_MAX];
    char resp[RESP_MAX];
};

static volatile sig_atomic_t g_stop;

static void on_signal(int sig)
{
    (void)sig;
    g_stop = 1;
    net_abort();
}

/* ---------------- status file ---------------- */

static int effective_interval(const struct app *a)
{
    if (a->set.interval_s > 0)
        return a->set.interval_s;
    if (a->car.interval_s_server > 0)
        return a->car.interval_s_server;
    return a->conf.interval_s;
}

/* Location source and state for the status file. */
static const char *location_state(const struct app *a)
{
    if (!a->set.send_location)
        return "off";
    if (car_map_has_gps(&a->car))
        return "map";
    if (!a->conf.location_path[0])
        return "off";
    if (!a->car.loc.have)
        return "none";
    return a->car.loc.stale ? "stale" : "ok";
}

/* Extra file state for the status file. */
static const char *extra_state(const struct app *a)
{
    if (!a->conf.extra_path[0])
        return "off";
    return a->extra_state == EXTRA_ON ? "ok" : a->extra_state == EXTRA_PAUSED ? "paused" : "none";
}

/* The control socket may stay open: control=1 in the config, enabled, ignition definitely on,
 * not parked and no final push running. */
static int control_keep(const struct app *a)
{
    return a->ctl && a->conf.control && a->set.enabled && a->car.ignition == 1 && !a->parked &&
           !a->final_pending;
}

/* Control socket state for the status file: off (not wanted now), up, down (wanted, not up:
 * connecting, waiting for the next attempt, or Home Assistant does not offer it). */
static const char *control_status(const struct app *a)
{
    if (!control_keep(a))
        return "off";
    return control_state(a->ctl) == CTL_UP ? "up" : "down";
}

/* ---------------- awake reporting ---------------- */

/* Why awake reporting is not active now (AW_ACTIVE = it is). It runs only after a definite
 * ignition off and its final push (parked), with enabled=1 and awake_reporting=1, while the DSI
 * stream is connected (the HMI runs), while the last power state seen in this run does not say
 * that the MMI goes down, and for at most awake_max_s per ignition-off period. */
enum { AW_ACTIVE, AW_NOT_PARKED, AW_DISABLED, AW_SETTING, AW_STREAM, AW_POWER, AW_LIMIT };
static const char *const k_awake_why[] = {
    "active", "ignition not off, or not parked", "disabled (enabled=0)", "awake_reporting=0",
    "DSI stream closed (the HMI is not running)", "the MMI power state says it goes down",
    "awake_max_s reached"};

static int awake_block(const struct app *a)
{
    if (!a->parked || a->final_pending || a->car.ignition != 0)
        return AW_NOT_PARKED;
    if (!a->set.enabled)
        return AW_DISABLED;
    if (!a->set.awake_reporting)
        return AW_SETTING;
    if (a->dsi_fd < 0)
        return AW_STREAM;
    if (a->pwr_stop)
        return AW_POWER;
    if (a->awake_capped)
        return AW_LIMIT;
    return AW_ACTIVE;
}

/* Awake state for the status file: on, stopped (ignition off, awake_reporting=1, but blocked:
 * stream closed, power state, awake_max_s), off (not in that mode). */
static const char *awake_status(const struct app *a)
{
    int b;
    if (a->awake_on)
        return "on";
    b = awake_block(a);
    return b == AW_STREAM || b == AW_POWER || b == AW_LIMIT ? "stopped" : "off";
}

/* Called at every loop round: start/stop awake reporting, the awake_max_s cap, and the one
 * "going to sleep" push when Home Assistant was told that reports follow. */
static void awake_update(struct app *a, int64_t now)
{
    int b = awake_block(a), on;
    if (b == AW_ACTIVE && a->awake_since &&
        now - a->awake_since >= (int64_t)a->conf.awake_max_s * 1000) {
        a->awake_capped = 1;
        b = AW_LIMIT;
    }
    on = b == AW_ACTIVE;
    /* Home Assistant expects more reports: tell it that none follow (not when disabled, and
     * not after the stream closed: the HMI is gone, the unit may be shutting down) */
    if (!on && a->awake_announced && (b == AW_SETTING || b == AW_POWER || b == AW_LIMIT))
        a->sleep_push_due = 1;
    if (on == a->awake_on)
        return;
    a->awake_on = on;
    a->status_dirty = 1;
    if (on) {
        if (!a->awake_since)
            a->awake_since = now;
        LOGI("awake reporting: the MMI runs with the ignition off; pushes on change at least %d s "
             "apart, a heartbeat every %d s, at most %d s in all; no control socket, no tunnel",
             a->conf.awake_min_gap_s, a->conf.awake_heartbeat_s, a->conf.awake_max_s);
    } else {
        LOGI("awake reporting stopped: %s", k_awake_why[b]);
    }
}

/* A shutdown signal (stream closed, power state): an awake push in flight is cut short. */
static void awake_abort_push(struct app *a, const char *why)
{
    if (!a->awake_push || !a->cur_deadline)
        return;
    *a->cur_deadline = now_ms();
    a->awake_aborted = 1;
    a->awake_announced = 0; /* and no "going to sleep" push after it */
    LOGI("awake reporting: %s: push in flight aborted", why);
}

static void set_state(struct app *a, int st, const char *err)
{
    if (a->state != st)
        a->status_dirty = 1;
    a->state = st;
    if (err && strcmp(err, a->last_error) != 0) {
        scopy(a->last_error, sizeof a->last_error, err, (size_t)-1);
        sanitize(a->last_error);
        a->status_dirty = 1;
    }
}

static void status_write(struct app *a, int force)
{
    char buf[1024];
    int n;
    int64_t now = now_ms();
    if (!a->conf.status_path[0] || (!a->status_dirty && !force))
        return;
    if (!force && now - a->status_written < 2000)
        return;
    n = snprintf(buf, sizeof buf,
                 "state=%s\nlast_push_ok=%u\nlast_error=%s\npending_cmds=%d\nignition=%d\n"
                 "version=%s\nenabled=%d\nsend_location=%d\nshow_popups=%d\ninterval_s=%d\n"
                 "parked=%d\ndsi_connected=%d\nboot=%u\nseq=%u\nuptime=%u\ntunnel=%s\n"
                 "tunnel_allowed=%d\nignition_known=%d\nconnection=%s\nlocation=%s\nextra=%s\n"
                 "control=%s\nawake_reporting=%d\nawake=%s\n",
                 k_state[a->state], a->last_ok_s, a->last_error, a->car.nres,
                 a->car.ignition == 1, HAMIB_VERSION, a->set.enabled, a->set.send_location,
                 a->set.show_popups, effective_interval(a), a->parked, a->dsi_fd >= 0,
                 a->car.boot, a->car.seq, uptime_s(),
                 a->tun_connecting ? "connecting" : tunnel_state_name(a->tun), a->set.tunnel_allowed,
                 a->car.ignition >= 0, a->conn ? "kept" : "none", location_state(a), extra_state(a),
                 control_status(a), a->set.awake_reporting, awake_status(a));
    if (n > 0 && write_file_atomic(a->conf.status_path, buf, (size_t)n) == 0) {
        a->status_dirty = 0;
        a->status_written = now;
    }
}

/* ---------------- DSI stream ---------------- */

static void dsi_close(struct app *a)
{
    if (a->dsi_fd >= 0) {
        close(a->dsi_fd);
        a->dsi_fd = -1;
        a->status_dirty = 1;
    }
    a->llen = 0;
    a->ldiscard = 0;
}

static void dsi_schedule_retry(struct app *a)
{
    a->dsi_backoff_s = a->dsi_backoff_s ? a->dsi_backoff_s * 2 : 1;
    if (a->dsi_backoff_s > 60)
        a->dsi_backoff_s = 60;
    a->dsi_next_try = now_ms() + (int64_t)a->dsi_backoff_s * 1000;
}

static void dsi_connect(struct app *a)
{
    struct sockaddr_in sin;
    int fd = socket(AF_INET, SOCK_STREAM, 0), fl;
    if (fd < 0) {
        dsi_schedule_retry(a);
        return;
    }
    memset(&sin, 0, sizeof sin);
    sin.sin_family = AF_INET;
    sin.sin_port = htons((unsigned short)a->conf.dsi_port);
    if (inet_pton(AF_INET, a->conf.dsi_host, &sin.sin_addr) != 1 ||
        connect(fd, (struct sockaddr *)&sin, sizeof sin) != 0) {
        LOGD("DSI %s:%d: %s", a->conf.dsi_host, a->conf.dsi_port, strerror(errno));
        close(fd);
        dsi_schedule_retry(a);
        if (a->dsi_backoff_s == 60)
            LOGW("DSI stream %s:%d unavailable, retrying every 60 s", a->conf.dsi_host, a->conf.dsi_port);
        return;
    }
    fl = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, fl | O_NONBLOCK);
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    a->dsi_fd = fd;
    a->dsi_connected_at = now_ms();
    a->status_dirty = 1;
    LOGI("DSI stream connected (%s:%d)", a->conf.dsi_host, a->conf.dsi_port);
}

static void engine_off_at_ignition_off(struct app *a);

/* A confirmed switch-off: close the tunnel, engine_running off, schedule the one final push. */
static void ignition_off_now(struct app *a)
{
    int64_t now = now_ms();
    a->status_dirty = 1;
    if (tunnel_state(a->tun) != TUN_OFF)
        tunnel_close(a->tun, "ignition off", TUN_CLOSE_IGNITION_OFF);
    control_close(a->ctl, "ignition off", CTL_CLOSE_IGNITION_OFF);
    a->poke_pending = 0;
    engine_off_at_ignition_off(a);
    if (a->parked || a->final_pending)
        return;
    a->final_pending = 1;
    a->final_deadline = now + (int64_t)a->conf.final_timeout_s * 1000;
    a->final_next_try = now;
    a->final_attempts = 0;
    /* network retries (DNS/connect, e.g. LTE not up yet right after boot): until
     * max(final_timeout_s, 60 s) after the switch-off, never more than 90 s */
    a->final_retry_until = now + (a->conf.final_timeout_s > 60 ? a->conf.final_timeout_s : 60) * 1000LL;
    if (a->final_retry_until > now + 90000)
        a->final_retry_until = now + 90000;
    if (a->cur_deadline && *a->cur_deadline > a->final_deadline)
        *a->cur_deadline = a->final_deadline; /* a push is running: pull its deadline in */
    LOGI("ignition off: final push within %d s", a->conf.final_timeout_s);
}

/* prev = ignition state before this update (-1 unknown). */
static void on_ignition(struct app *a, int prev)
{
    int64_t now = now_ms();
    a->status_dirty = 1;
    if (a->car.ignition == 0) {
        /* Startup grace: an "off" as the very first value, or right after (re)connecting to
         * the stream, may be an initial/stale notification (seen on the car: off, then on
         * 0.4 s later). It only counts if it is still off after ignition_grace_ms. */
        if (a->conf.ignition_grace_ms > 0 &&
            (prev < 0 || now - a->dsi_connected_at < a->conf.ignition_grace_ms)) {
            if (!a->off_confirm_at) {
                a->off_confirm_at = now + a->conf.ignition_grace_ms;
                LOGI("ignition off %s: waiting %d ms for confirmation",
                     prev < 0 ? "as the first value" : "right after connecting",
                     a->conf.ignition_grace_ms);
            }
            return;
        }
        ignition_off_now(a);
    } else {
        if (a->off_confirm_at) {
            LOGI("ignition on again within the grace window: the off is ignored");
            a->off_confirm_at = 0;
        }
        LOGI("ignition on%s", a->parked ? ": leaving parked mode" : "");
        a->ever_on = 1;
        a->tun_refused_until = 0; /* a refusal for "ignition off" no longer applies */
        if (!a->ctl_long_wait) { /* a new drive: the control socket starts afresh */
            a->ctl_fails = 0;
            a->ctl_retry_at = 0;
        }
        if (a->parked || a->final_pending) {
            a->parked = 0;
            a->final_pending = 0;
        }
        a->ign_on_pending = 1;
        a->awake_since = 0; /* the next ignition-off period has its own awake_max_s */
        a->awake_capped = 0;
        a->sleep_push_due = 0;
        a->loc_clock = now; /* staleness counts ignition-on time only */
        a->hold_until = now + (int64_t)a->conf.first_push_delay_s * 1000;
        if (a->state != ST_AUTH) { /* a new drive: forget network backoff, keep the 401 pause */
            a->backoff_until = 0;
            a->net_backoff_s = 0;
        }
    }
}

/* The stream delivered mmi_power_state (changed or not). Every change is logged (the power
 * sequence around a shutdown is what the car test looks at). A value that says the MMI goes
 * down stops awake reporting and aborts an awake push in flight; another value lets it run
 * again; null (invalid) changes nothing. Values restored from state.dat never count. */
static void power_state_seen(struct app *a)
{
    const struct value *v = &a->car.st[a->pwr_sid].v;
    const char *name = v->t == JT_STR || v->t == JT_NUM ? v->s : "null";
    int stop = a->pwr_stop;
    a->pwr_seen = a->car.st[a->pwr_sid].seen;
    if (v->t == JT_STR || v->t == JT_NUM)
        stop = v->t == JT_STR && car_power_state_stops(v->s);
    if (strcmp(name, a->pwr_last) != 0) { /* each listener gets the update: log a change once */
        LOGI("MMI power state %s (ignition %d)%s", name, a->car.ignition,
             stop ? ": the MMI goes down" : "");
        scopy(a->pwr_last, sizeof a->pwr_last, name, (size_t)-1);
    }
    if (stop == a->pwr_stop)
        return;
    a->pwr_stop = stop;
    a->status_dirty = 1;
    if (stop)
        awake_abort_push(a, "the MMI power state says it goes down");
}

static void handle_line(struct app *a, const char *line, size_t len)
{
    int prev = a->car.ignition;
    int64_t now = now_ms();
    int f;
    a->car.now_ms = now; /* clock for hold:<ms> */
    f = car_line(&a->car, line, len);
    if (len)
        a->last_line_ms = now;
    /* event-driven: the first fast change opens a coalescing window; later changes ride along */
    if ((f & CAR_FAST) && !a->fast_due)
        a->fast_due = now + a->conf.coalesce_ms;
    if (f & CAR_IGNITION) {
        /* diagnosis aid: which tracer line flipped the ignition (the trigger is ClampSignal) */
        LOGI("ignition %d -> %d from: %.*s", prev, a->car.ignition, (int)(len > 200 ? 200 : len), line);
        on_ignition(a, prev);
    }
    if (a->pwr_sid >= 0 && a->car.st[a->pwr_sid].seen != a->pwr_seen)
        power_state_seen(a);
}

/* Read what is available (bounded per call), split into lines. */
static void dsi_read(struct app *a)
{
    int rounds;
    for (rounds = 0; rounds < 16 && a->dsi_fd >= 0; rounds++) {
        ssize_t r = read(a->dsi_fd, a->lbuf + a->llen, sizeof a->lbuf - a->llen);
        size_t start = 0, i;
        if (r == 0 || (r < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
            LOGW("DSI stream closed");
            dsi_close(a);
            awake_abort_push(a, "DSI stream closed");
            a->dsi_backoff_s = 0;
            dsi_schedule_retry(a);
            return;
        }
        if (r < 0)
            return;
        a->dsi_backoff_s = 0;
        for (i = a->llen; i < a->llen + (size_t)r; i++) {
            if (a->lbuf[i] != '\n')
                continue;
            if (!a->ldiscard) {
                size_t n = i - start;
                if (n && a->lbuf[start + n - 1] == '\r')
                    n--;
                handle_line(a, a->lbuf + start, n);
            }
            a->ldiscard = 0;
            start = i + 1;
        }
        a->llen += (size_t)r;
        if (start) {
            memmove(a->lbuf, a->lbuf + start, a->llen - start);
            a->llen -= start;
        }
        if (a->llen == sizeof a->lbuf) { /* over-long line: drop it */
            a->llen = 0;
            a->ldiscard = 1;
        }
        if ((size_t)r < 4096)
            return;
    }
}

static void pump(void *ctx)
{
    dsi_read(ctx);
}

/* ---------------- location file ---------------- */

/* Poll the HMI module's location file (a stat; a read only when it changed). A new ts is a new
 * position: it is pending like a @slow value (interval push, or rides along). Coordinates are
 * never logged. */
static void location_check(struct app *a, int64_t now)
{
    struct loc_fix f;
    int rc;
    if (!a->conf.location_path[0] || car_map_has_gps(&a->car))
        return;
    if (!a->set.send_location) {
        if (a->car.loc.have) {
            LOGI("send_location=0: location dropped, %s ignored", a->conf.location_path);
            a->status_dirty = 1;
        }
        car_clear_location(&a->car);
        loc_src_reset(&a->loc_src); /* read afresh once it is switched on again */
        a->loc_last_rc = LOC_MISSING;
        return;
    }
    rc = loc_check(&a->loc_src, a->conf.location_path, &f);
    if (rc == LOC_OK) {
        int first = !a->car.loc.have, was_stale = a->car.loc.stale;
        if (car_set_location(&a->car, &f)) {
            a->loc_clock = now;
            a->status_dirty = 1;
            if (first)
                LOGI("location: position from %s (ts %s)", a->conf.location_path, f.ts);
            else if (was_stale)
                LOGI("location: updated again (ts %s)", f.ts);
            else
                LOGD("location: new position (ts %s)", f.ts);
        }
    } else if (rc != LOC_UNCHANGED && rc != a->loc_last_rc) {
        if (rc == LOC_MISSING || rc == LOC_TRUNCATED || rc == LOC_EMPTY)
            LOGD("location file %s: %s", a->conf.location_path, loc_error(rc));
        else
            LOGW("location file %s ignored: %s", a->conf.location_path, loc_error(rc));
    }
    if (rc != LOC_UNCHANGED)
        a->loc_last_rc = rc;
    if (a->car.loc.have && !a->car.loc.stale && a->conf.location_stale_s > 0 && a->car.ignition != 0 &&
        now - a->loc_clock >= (int64_t)a->conf.location_stale_s * 1000) {
        a->car.loc.stale = 1;
        a->status_dirty = 1;
        LOGW("location: no new position for %d s with the ignition on (ts %s): stale, not repeated "
             "in full pushes until it changes", a->conf.location_stale_s, a->car.loc.fix.ts);
    }
}

/* ---------------- extra file (AdBlue, engine_running) ---------------- */

/* engine_running = off at a confirmed ignition off (no engine runs without terminal 15; the
 * module stops sampling then), so the final push carries it. */
static void engine_off_at_ignition_off(struct app *a)
{
    struct value v;
    int sid = a->extra.sid[XS_ENGINE];
    if (!a->conf.extra_path[0] || sid < 0)
        return;
    v.t = JT_BOOL;
    scopy(v.s, sizeof v.s, "false", (size_t)-1);
    if (car_set(&a->car, sid, &v) & CAR_CHANGED)
        LOGI("extra: engine stopped (ignition off)");
    a->engine_why = EW_STOPPED;
}

/* Poll the HMI module's extra file (a stat; a read only when it changed). The adblue_* sensors
 * are @slow: a change waits for the regular interval or rides along, it never opens a
 * coalescing window. A missing file and extra_state=paused keep the last values (the car still
 * has its AdBlue with the ignition off). engine_running is applied only with the ignition on
 * (off is set at ignition off) and is not @slow: a change opens the coalescing window like a
 * tracer value. Only states and codes are logged, never values (the engine's on/off is a state). */
static void extra_file_check(struct app *a)
{
    struct extra_data d;
    struct extra_out o;
    int rc, i, st = a->extra_state;
    if (!a->conf.extra_path[0])
        return;
    rc = extra_check(&a->extra_src, a->conf.extra_path, &d);
    if (rc == EXTRA_OK) {
        int n = 0, f;
        extra_eval(&d, &o);
        for (i = 0; i < XS_ADBLUE_N; i++)
            if (o.set[i] && a->extra.sid[i] >= 0 && (car_set(&a->car, a->extra.sid[i], &o.v[i]) & CAR_CHANGED))
                n++;
        if (o.set[XS_ENGINE] && a->extra.sid[XS_ENGINE] >= 0 && a->car.ignition == 1) {
            a->car.now_ms = now_ms();
            f = car_set(&a->car, a->extra.sid[XS_ENGINE], &o.v[XS_ENGINE]);
            if ((f & CAR_FAST) && !a->fast_due)
                a->fast_due = a->car.now_ms + a->conf.coalesce_ms;
            if (o.engine != a->engine_why) {
                LOGI("extra: engine %s", extra_engine_why(o.engine));
                a->engine_why = o.engine;
            }
        }
        st = d.state;
        /* the outcome, once per change (paused: the state line below says it) */
        if (o.why != XW_PAUSED && (o.why != a->extra_why || o.code != a->extra_code)) {
            if (o.why == XW_VIEW_INVALID || o.why == XW_NOT_ACCESSIBLE || o.why == XW_INVALID)
                LOGI("extra: AdBlue %s=%d", extra_why(o.why), o.code);
            else
                LOGI("extra: AdBlue %s", extra_why(o.why));
            a->extra_why = o.why;
            a->extra_code = o.code;
        }
        if (n)
            LOGD("extra: %d AdBlue value(s) changed", n);
    } else if (rc != EXTRA_UNCHANGED) {
        if (rc != a->extra_last_rc) {
            if (rc == EXTRA_MISSING || rc == EXTRA_TRUNCATED || rc == EXTRA_EMPTY)
                LOGD("extra file %s: %s", a->conf.extra_path, extra_error(rc));
            else
                LOGW("extra file %s ignored: %s", a->conf.extra_path, extra_error(rc));
        }
        if (rc != EXTRA_TRUNCATED && rc != EXTRA_EMPTY) /* being written: keep the state */
            st = 0;
    }
    if (rc != EXTRA_UNCHANGED)
        a->extra_last_rc = rc;
    if (st != a->extra_state) {
        LOGI("extra file %s: %s", a->conf.extra_path, st == EXTRA_ON ? "extra_state=on"
                                                     : st == EXTRA_PAUSED ? "extra_state=paused"
                                                                          : "no usable file, last values kept");
        a->extra_state = st;
        a->status_dirty = 1;
    }
}

/* ---------------- push ---------------- */

enum { PUSH_OK = 0, PUSH_AUTH = 1, PUSH_HTTP = 2, PUSH_NET = 3, PUSH_BUILD = 4 };

/* awake = CAR_AWAKE_*: the body's "awake" key (none with the ignition on and with
 * awake_reporting=0). Pushes while parked (awake reporting) are cut short by a shutdown signal. */
static int do_push(struct app *a, const char *event, int full, int64_t *deadline, int awake)
{
    static struct push_snap snap;
    char head[1024];
    struct http_resp r;
    int len, hlen, rc, n, keep, reused = a->conn != NULL;
    int64_t t0 = now_ms();

    a->last_new_cmds = 0;
    /* ignition_unknown=infer: report "on" while the stream is alive and the sensor unseen */
    a->car.ignition_assume_on = a->conf.ignition_infer && a->last_line_ms &&
                                t0 - a->last_line_ms < 60000;
    /* keep the connection only while driving; the ignition-off push always closes it, and so
     * does every push with the ignition off (awake reporting: one connection per push) */
    keep = a->conf.keepalive && a->car.ignition != 0 && strcmp(event, "ignition_off") != 0;
    a->car.awake_field = awake;
    len = car_build_push(&a->car, event, full, a->set.send_location, uptime_s(), a->body,
                         sizeof a->body, &snap);
    a->car.awake_field = CAR_AWAKE_NONE;
    if (len < 0) {
        LOGE("push body larger than %d bytes", BODY_MAX);
        set_state(a, ST_ERROR, "push body too large");
        return PUSH_BUILD;
    }
    if (a->conf.dry_run) {
        LOGI("dry-run %s: %.900s", event, a->body);
        car_push_ok(&a->car, &snap);
        set_state(a, ST_OK, "");
        a->last_ok_s = uptime_s();
        a->awake_announced = awake == CAR_AWAKE_TRUE;
        return PUSH_OK;
    }
    hlen = http_request_head(head, sizeof head, a->conf.host, a->conf.port, a->conf.path,
                             a->conf.car_token, (size_t)len, keep);
    if (hlen < 0)
        return PUSH_BUILD;
    a->cur_deadline = deadline;
    a->awake_push = a->parked && awake != CAR_AWAKE_NONE; /* not the final push */
    a->awake_aborted = 0;
    rc = net_request(a->net, &a->conn, keep, head, (size_t)hlen, a->body, (size_t)len, deadline,
                     a->resp, sizeof a->resp, &r);
    a->cur_deadline = NULL;
    a->awake_push = 0;
    a->conn_last_use = now_ms();
    if (!a->conn != !reused)
        a->status_dirty = 1;
    if (rc != NET_OK) {
        char e[200];
        snprintf(e, sizeof e, "%s", net_error(a->net));
        LOGW("push %s (seq %u) failed: %s", event, a->car.seq, e);
        set_state(a, (rc == NET_ERR_TLS || rc == NET_ERR_PIN) ? ST_ERROR : ST_OFFLINE, e);
        a->last_net_rc = rc;
        return PUSH_NET;
    }
    if (r.status == 401 || r.status == 403) {
        char e[80];
        snprintf(e, sizeof e, "HTTP %d: car_token rejected", r.status);
        LOGE("push %s: %s; pausing pushes for 10 min", event, e);
        set_state(a, ST_AUTH, e);
        net_close(a->conn);
        a->conn = NULL;
        return PUSH_AUTH;
    }
    if (r.status < 200 || r.status > 299) {
        char e[200];
        snprintf(e, sizeof e, "HTTP %d: %.120s", r.status, a->resp + r.body_off);
        sanitize(e);
        LOGW("push %s failed: %s", event, e);
        set_state(a, ST_ERROR, e);
        return PUSH_HTTP;
    }
    car_push_ok(&a->car, &snap);
    a->awake_announced = awake == CAR_AWAKE_TRUE && !a->awake_aborted;
    n = car_handle_response(&a->car, a->resp + r.body_off, r.body_len, uptime_s());
    if (n < 0)
        LOGW("push %s: response is not valid JSON", event);
    a->last_new_cmds = n > 0 ? n : 0;
    LOGI("push %s seq %u ok (%d bytes, %lld ms, %s connection)%s", event, a->car.seq, len,
         (long long)(now_ms() - t0), reused && a->conn ? "kept" : "new", n > 0 ? ", new commands" : "");
    a->last_ok_s = uptime_s();
    set_state(a, ST_OK, "");
    a->status_dirty = 1;
    return PUSH_OK;
}

static void after_push(struct app *a, int rc)
{
    int64_t now = now_ms();
    if (rc == PUSH_OK) {
        a->net_backoff_s = 0;
        a->backoff_until = 0;
    } else if (rc == PUSH_AUTH) {
        a->backoff_until = now + 600 * 1000;
    } else {
        a->net_backoff_s = a->net_backoff_s ? a->net_backoff_s * 2 : 15;
        if (a->net_backoff_s > 300)
            a->net_backoff_s = 300;
        a->backoff_until = now + (int64_t)a->net_backoff_s * 1000;
    }
}

/* ---------------- reboot_mmi ---------------- */

static void save_state(struct app *a);

/* Decide at reception: every guard that fails is the command's result (ok=false). */
static void reboot_command(struct app *a, const char *id, const struct cmd_info *ci)
{
    char why[96];
    const char *no = NULL;
    struct reboot_mark m;
    unsigned wait = 0;
    if (!a->conf.reboot_path[0] || reboot_mark_load(a->conf.reboot_path, &m) != 0)
        m = a->reboot_last;
    if (a->reboot_pending)
        no = "reboot already in progress";
    else if ((no = reboot_stale(ci->age_s, ci->ttl_s, why, sizeof why)) != NULL)
        ;
    else if (a->car.ignition == 0 || a->parked || a->final_pending)
        no = "ignition off";
    else if (reboot_preflight(reboot_root(), why, sizeof why))
        no = why;
    else if ((wait = reboot_wait_s(&m, a->car.boot, uptime_s())) > 0) {
        snprintf(why, sizeof why, "rate limited: one reboot per %d min, retry in %u s",
                 REBOOT_MIN_GAP_S / 60, wait);
        no = why;
    }
    a->reboot_kick = 1;
    if (no) {
        LOGW("reboot_mmi %s refused: %s", id, no);
        car_add_result(&a->car, id, 0, no);
        return;
    }
    LOGI("reboot_mmi %s accepted (queued %d s ago in Home Assistant): the MMI reboots once "
         "Home Assistant has the result", id, ci->age_s);
    car_add_result(&a->car, id, 1, "rebooting");
    scopy(a->reboot_id, sizeof a->reboot_id, id, (size_t)-1);
    a->reboot_pending = 1;
    a->reboot_next_try = now_ms();
    a->reboot_deadline = a->reboot_next_try + REBOOT_ACK_WINDOW_S * 1000LL;
    a->status_dirty = 1;
}

/* No reboot after all: the result (if still pending) says why. */
static void reboot_cancel(struct app *a, const char *why)
{
    struct cmd_res *r = car_find_result(&a->car, a->reboot_id);
    a->reboot_pending = 0;
    LOGW("reboot_mmi %s cancelled: %s", a->reboot_id, why);
    if (r) {
        char msg[64];
        snprintf(msg, sizeof msg, "cancelled: %s", why);
        r->ok = 0;
        scopy(r->msg, sizeof r->msg, msg, (size_t)-1);
    }
    if (!a->fast_due)
        a->fast_due = now_ms() + a->conf.coalesce_ms;
    a->status_dirty = 1;
}

/* Home Assistant has the result: record it for the rate limit, close the tunnel and the
 * connection, save the state, sync and run the fixed reboot command. */
static void reboot_go(struct app *a)
{
    char why[128], err[160];
    const char *root = reboot_root();
    a->reboot_pending = 0;
    /* a flash or backup may have started since the command arrived */
    if (reboot_preflight(root, why, sizeof why)) {
        LOGW("reboot_mmi %s: not rebooting after all: %s", a->reboot_id, why);
        return;
    }
    a->reboot_last.valid = 1;
    a->reboot_last.boot = a->car.boot;
    a->reboot_last.uptime_s = uptime_s();
    scopy(a->reboot_last.id, sizeof a->reboot_last.id, a->reboot_id, (size_t)-1);
    if (a->conf.reboot_path[0] &&
        reboot_mark_save(a->conf.reboot_path, a->car.boot, a->reboot_last.uptime_s, a->reboot_id))
        LOGW("cannot write %s: the reboot rate limit does not survive the reboot", a->conf.reboot_path);
    LOGI("rebooting the MMI for Home Assistant (reboot_mmi %s): %s %s %s %s %s", a->reboot_id,
         reboot_argv[0], reboot_argv[1], reboot_argv[2], reboot_argv[3], reboot_argv[4]);
    if (tunnel_state(a->tun) != TUN_OFF)
        tunnel_close(a->tun, "rebooting the MMI", TUN_CLOSE_SHUTDOWN);
    control_close(a->ctl, "rebooting the MMI", CTL_CLOSE_SHUTDOWN);
    a->ctl_retry_at = now_ms() + 600000; /* not reopened while the unit goes down */
    a->ctl_long_wait = 1;
    net_close(a->conn);
    a->conn = NULL;
    save_state(a);
    a->status_dirty = 1;
    status_write(a, 1);
    if (reboot_exec(root, err, sizeof err))
        LOGE("reboot_mmi %s: %s", a->reboot_id, err);
    else
        LOGI("reboot command started: the unit restarts in about a minute");
}

/* An accepted reboot waits until Home Assistant has the result: a push now, retried every 3 s
 * for at most REBOOT_ACK_WINDOW_S; no result delivered = no reboot. */
static void reboot_step(struct app *a)
{
    int64_t now = now_ms(), dl;
    int rc;
    if (a->car.ignition == 0 || a->parked || a->final_pending) {
        reboot_cancel(a, "ignition off");
        return;
    }
    if (car_find_result(&a->car, a->reboot_id)) {
        if (now >= a->reboot_deadline) {
            reboot_cancel(a, "result not delivered in time");
            return;
        }
        dl = now + (int64_t)a->conf.net_timeout_s * 1000;
        if (dl > a->reboot_deadline)
            dl = a->reboot_deadline;
        rc = do_push(a, "update", 0, &dl, CAR_AWAKE_NONE);
        a->last_push_try = now;
        if (rc == PUSH_OK || rc == PUSH_AUTH)
            after_push(a, rc); /* network failures: no backoff, this retry has its own pace */
        if (rc == PUSH_AUTH) {
            reboot_cancel(a, "car_token rejected");
            return;
        }
        if (car_find_result(&a->car, a->reboot_id)) {
            a->reboot_next_try = now_ms() + 3000;
            return;
        }
    }
    reboot_go(a);
}

/* ---------------- tunnel commands ---------------- */

static int cmd_hook(void *ctx, const char *id, const char *type, const struct cmd_info *ci)
{
    struct app *a = ctx;
    if (strcmp(type, "reboot_mmi") == 0) {
        reboot_command(a, id, ci);
        return 0;
    }
    if (strcmp(type, "tunnel_open") == 0) {
        if (a->tun_refused_until && now_ms() < a->tun_refused_until) {
            /* refused/failed less than 60 s ago: no new attempt; the ack rides on the next
             * normal push (results never trigger a push by themselves) */
            LOGD("tunnel_open %s ignored (refused recently: %s)", id, a->tun_refused_why);
            car_add_result(&a->car, id, 0, a->tun_refused_why);
            return 0;
        }
        if (a->tun_open_req && strcmp(a->tun_open_id, id) != 0)
            car_add_result(&a->car, a->tun_open_id, 0, "superseded");
        scopy(a->tun_open_id, sizeof a->tun_open_id, id, (size_t)-1);
        a->tun_open_req = 1;
        return 0;
    }
    if (strcmp(type, "tunnel_close") == 0) {
        if (a->tun_close_req && strcmp(a->tun_close_id, id) != 0)
            car_add_result(&a->car, a->tun_close_id, 1, "");
        scopy(a->tun_close_id, sizeof a->tun_close_id, id, (size_t)-1);
        a->tun_close_req = 1;
        return 0;
    }
    return -1;
}

/* A real tunnel state change: deliver the ack promptly (plain refusals wait for a push). */
static void tunnel_changed(struct app *a)
{
    if (!a->fast_due)
        a->fast_due = now_ms() + a->conf.coalesce_ms;
    a->status_dirty = 1;
}

static void tunnel_refused(struct app *a, const char *why)
{
    LOGI("tunnel_open refused: %s (further tunnel_open ignored for 60 s)", why);
    car_add_result(&a->car, a->tun_open_id, 0, why);
    scopy(a->tun_refused_why, sizeof a->tun_refused_why, why, (size_t)-1);
    a->tun_refused_until = now_ms() + 60000;
}

static void tunnel_requests(struct app *a)
{
    int64_t now = now_ms();
    if (a->tun_close_req) {
        int was_on = tunnel_state(a->tun) != TUN_OFF;
        a->tun_close_req = 0;
        LOGI("tunnel_close %s", a->tun_close_id);
        tunnel_close(a->tun, "closed by HA", TUN_CLOSE_REQUESTED);
        car_add_result(&a->car, a->tun_close_id, 1, "");
        a->tun_refused_until = 0; /* the switch was cycled: a new open may follow */
        if (was_on)
            tunnel_changed(a);
    }
    if (a->tun_open_req && !a->reboot_pending) { /* not right before a reboot */
        const char *why = NULL;
        a->tun_open_req = 0;
        LOGI("tunnel_open %s", a->tun_open_id);
        if (!a->tun)
            why = "tunnel not available";
        else if (!a->set.enabled)
            why = "disabled";
        else if (!a->set.tunnel_allowed)
            why = "tunnel_allowed=0";
        else if (a->car.ignition == 0 || a->parked || a->final_pending)
            why = "ignition off"; /* only a definite off refuses */
        else if (a->car.ignition < 0 && !(a->last_line_ms && now - a->last_line_ms < 60000))
            why = "ignition unknown and no data from the car";
        if (why) {
            tunnel_refused(a, why);
        } else if (tunnel_state(a->tun) == TUN_UP) {
            car_add_result(&a->car, a->tun_open_id, 1, "already up");
        } else {
            char err[200] = "";
            int64_t dl = now + (int64_t)a->conf.tunnel_open_timeout_s * 1000;
            int rc;
            if (a->car.ignition < 0)
                LOGI("tunnel_open with the ignition unknown (stream alive): allowed");
            a->tun_connecting = 1;
            status_write(a, 1);
            rc = tunnel_open(a->tun, &dl, err, sizeof err);
            a->tun_connecting = 0;
            if (rc == 0) {
                car_add_result(&a->car, a->tun_open_id, 1, "");
                a->tun_refused_until = 0;
                tunnel_changed(a);
            } else {
                tunnel_refused(a, err);
            }
        }
        a->status_dirty = 1;
    }
}

/* ---------------- control socket ---------------- */

static uint32_t rnd32(struct app *a)
{
    uint32_t r = 0;
    if (net_random(a->net, (unsigned char *)&r, sizeof r))
        r = (uint32_t)now_ms();
    return r;
}

/* May a new control connection be opened now? Only while it may stay open, after the
 * startup / ignition_on push went through and while pushes work (state ok: no attempts on a
 * network that is down, none during the 401 pause), never while a reboot waits. */
static int control_may_open(const struct app *a, int64_t now)
{
    return control_keep(a) && control_state(a->ctl) == CTL_OFF && a->car.startup_done &&
           !a->ign_on_pending && !a->reboot_pending && a->state == ST_OK && now >= a->ctl_retry_at &&
           now >= a->backoff_until;
}

static void control_retry(struct app *a, int64_t delay_ms, int long_wait)
{
    a->ctl_retry_at = now_ms() + delay_ms;
    a->ctl_long_wait = long_wait;
    a->status_dirty = 1;
}

/* Open the control socket (blocking, bounded; an ignition off aborts it). A refusal by Home
 * Assistant (404/400: an integration without the control socket; 401/403) waits 10 minutes,
 * anything else backs off 2, 5, 15, 30, 60 s with jitter. */
static void control_connect(struct app *a)
{
    char err[200] = "";
    int http = 0;
    int64_t dl = now_ms() + (int64_t)(a->conf.net_timeout_s < 10 ? a->conf.net_timeout_s : 10) * 1000;
    a->status_dirty = 1;
    if (control_open(a->ctl, &dl, &http, err, sizeof err) == 0) {
        a->ctl_up_at = now_ms();
        a->ctl_long_wait = 0;
        a->ctl_last_http = 0;
        return;
    }
    if (http == 404 || http == 400 || http == 405 || http == 401 || http == 403) {
        if (http != a->ctl_last_http) {
            if (http == 401 || http == 403)
                LOGW("control: refused, HTTP %d (car_token rejected); commands arrive with the next "
                     "push; next try in 10 min", http);
            else
                LOGI("control: not offered by Home Assistant (HTTP %d: ha_mmi older than 0.2.3, or a "
                     "proxy without WebSocket upgrades); commands arrive with the next push; next try "
                     "in 10 min", http);
        } else {
            LOGD("control: still refused (HTTP %d); next try in 10 min", http);
        }
        a->ctl_last_http = http;
        control_retry(a, 600000, 1);
        return;
    }
    a->ctl_fails++;
    {
        int64_t d = control_backoff_ms(a->ctl_fails, rnd32(a));
        LOGI("control: open failed: %s; next try in %lld.%lld s", err, (long long)(d / 1000),
             (long long)(d % 1000 / 100));
        control_retry(a, d, 0);
    }
}

/* The control connection ended (HA closed it, no pong, error): reconnect with backoff. A
 * connection that lasted a minute counts as good: the next attempt waits the first step. */
static void control_down(struct app *a)
{
    int64_t d;
    if (now_ms() - a->ctl_up_at >= 60000)
        a->ctl_fails = 0;
    a->ctl_fails++;
    d = control_backoff_ms(a->ctl_fails, rnd32(a));
    LOGI("control: reconnect in %lld.%lld s", (long long)(d / 1000), (long long)(d % 1000 / 100));
    control_retry(a, d, 0);
}

static void save_state(struct app *a)
{
    if (a->conf.state_path[0] && car_state_save(&a->car, a->conf.state_path))
        LOGW("cannot write state file %s", a->conf.state_path);
    a->next_state_save = now_ms() + (int64_t)a->conf.state_save_s * 1000;
}

static unsigned random_boot(void)
{
    unsigned v = 0;
    int fd = open("/dev/urandom", O_RDONLY);
    if (fd >= 0) {
        if (read(fd, &v, sizeof v) != (ssize_t)sizeof v)
            v = 0;
        close(fd);
    }
    if (!v)
        v = (unsigned)now_ms() ^ ((unsigned)getpid() << 16);
    return (v & 0x3fffffffu) | 1u;
}

/* ---------------- setup ---------------- */

static int load_common(struct app *a, const char *cfg, int need_conf)
{
    char err[300];
    conf_defaults(&a->conf);
    if (access(cfg, R_OK) == 0) {
        if (conf_load(&a->conf, cfg, err, sizeof err)) {
            fprintf(stderr, "hamib: %s\n", err);
            return -1;
        }
    } else if (need_conf) {
        fprintf(stderr, "hamib: cannot read config %s\n", cfg);
        return -1;
    }
    return 0;
}

static int setup_net(struct app *a)
{
    struct net_opts o;
    char err[300];
    memset(&o, 0, sizeof o);
    o.host = a->conf.host;
    o.port = a->conf.port;
    o.server_ip = a->conf.server_ip;
    o.pins = (const unsigned char(*)[32])a->conf.pins;
    o.npins = a->conf.npins;
    o.dns_ttl_s = a->conf.dns_ttl_s;
    o.dns_server = a->conf.dns_server;
    if (a->conf.ca_file[0]) {
        size_t len;
        a->ca_buf = read_file(a->conf.ca_file, 256 * 1024, &len);
        if (!a->ca_buf) {
            LOGE("cannot read ca_file %s", a->conf.ca_file);
            return -1;
        }
        o.ca_pem = a->ca_buf;
        o.ca_len = len + 1;
    } else {
        o.ca_pem = hamib_ca_pem;
        o.ca_len = hamib_ca_pem_len;
    }
    if (net_new(&a->net, &o, err, sizeof err)) {
        LOGE("TLS init: %s", err);
        return -1;
    }
    net_set_pump(a->net, &a->dsi_fd, pump, a);
    {
        struct tunnel_cfg tc;
        memset(&tc, 0, sizeof tc);
        tc.host = a->conf.host;
        tc.port = a->conf.port;
        tc.path = a->conf.tunnel_path;
        tc.token = a->conf.car_token;
        tc.target_port = a->conf.tunnel_target_port;
        tc.idle_s = a->conf.tunnel_idle_s;
        tc.ping_s = 30;
        a->tun = tunnel_new(a->net, &tc);
    }
    {
        struct control_cfg cc;
        memset(&cc, 0, sizeof cc);
        cc.host = a->conf.host;
        cc.port = a->conf.port;
        cc.path = a->conf.control_path;
        cc.token = a->conf.car_token;
        cc.ping_s = a->conf.control_ping_s;
        a->ctl = control_new(a->net, &cc);
    }
    return 0;
}

static int setup_run(struct app *a, const char *cfg)
{
    char err[300];
    if (load_common(a, cfg, 1))
        return -1;
    if (conf_finish(&a->conf, err, sizeof err)) {
        fprintf(stderr, "hamib: %s\n", err);
        return -1;
    }
    log_open(a->conf.log_path, a->conf.log_max, a->conf.log_level);
    if (map_load(&a->map, a->conf.map_path, a->conf.ignition_sensor, err, sizeof err)) {
        LOGE("%s", err);
        fprintf(stderr, "hamib: %s\n", err);
        return -1;
    }
    if (a->conf.extra_path[0]) { /* before the state file: it holds their last values */
        int i;
        if (extra_add_sensors(&a->map, &a->extra, err, sizeof err) < 0)
            LOGW("extra: sensor not added: %s", err);
        for (i = 0; i < XS_N; i++) {
            char id[48];
            if (a->extra.sid[i] < 0 && extra_sensor_id(i, id, sizeof id) == 0)
                LOGI("extra: %s is not set from %s (the map defines it, or no room)", id,
                     a->conf.extra_path);
        }
    } else {
        int i;
        for (i = 0; i < XS_N; i++)
            a->extra.sid[i] = -1;
    }
    car_init(&a->car, &a->map);
    {   /* the power state that tells awake reporting the MMI goes down */
        int i;
        a->pwr_sid = -1;
        for (i = 0; i < a->map.n; i++)
            if (strcmp(a->map.s[i].id, "mmi_power_state") == 0)
                a->pwr_sid = i;
    }
    a->car.cmd_hook = cmd_hook;
    a->car.cmd_ctx = a;
    scopy(a->car.car_id, sizeof a->car.car_id, a->conf.car_id, (size_t)-1);
    scopy(a->car.messages_path, sizeof a->car.messages_path, a->conf.messages_path, (size_t)-1);
    a->car.messages_keep = a->conf.messages_keep;
    if (a->map.ign < 0)
        LOGW("map has no ignition sensor: no final push on ignition-off, no tunnel");
    else
        LOGI("ignition trigger: sensor '%s'", a->map.s[a->map.ign].id);
    if (a->conf.state_path[0] && car_state_load(&a->car, a->conf.state_path) == 0)
        a->car.boot++;
    else
        a->car.boot = random_boot();
    if (a->conf.state_path[0])
        save_state(a); /* persist the boot counter now */
    {
        struct reboot_mark m;
        if (a->conf.reboot_path[0] && reboot_mark_load(a->conf.reboot_path, &m) == 0 &&
            m.boot + 1 == a->car.boot)
            LOGI("the previous run ended with a reboot of the MMI for Home Assistant (reboot_mmi %s)", m.id);
    }
    settings_defaults(&a->set);
    settings_check(&a->set, a->conf.settings_path);
    if (!a->conf.dry_run && setup_net(a))
        return -1;
    return 0;
}

/* ---------------- daemon ---------------- */

#define NEVER INT64_MAX

/* When should the next push start? NEVER if nothing is due.
 *  - startup / ignition_on: after first_push_delay_s (hold_until);
 *  - fast changes (non-@slow sensors, command results): at the end of the coalescing window;
 *  - slow changes and location: at the regular interval;
 *  - heartbeat: heartbeat_s after the last push.
 * Always at least min_gap_ms after the previous push start, after hold_until and after any
 * network/401 backoff. Never while parked.
 * A poke from Home Assistant (control socket) asks for a push at once: only CTL_POKE_GAP_MS
 * after the previous push start (not min_gap_ms), still after hold_until and any backoff.
 * Pokes that arrive before it starts are one push.
 * Parked with awake reporting active (the MMI runs with the ignition off): the same, with
 * awake_min_gap_s instead of min_gap_ms and awake_heartbeat_s instead of heartbeat_s; no
 * pokes (no control socket); the startup push (a boot with the ignition off) after
 * first_push_delay_s. Parked otherwise: never. */
static int64_t awake_push_time(struct app *a)
{
    int64_t t = NEVER, gate, hb;
    if (!a->car.startup_done)
        t = a->hold_until;
    if (a->fast_due && a->fast_due < t)
        t = a->fast_due;
    if (a->next_push_at < t && car_has_changes(&a->car, a->set.send_location))
        t = a->next_push_at;
    hb = a->last_push_try + (int64_t)a->conf.awake_heartbeat_s * 1000;
    if (hb < t)
        t = hb;
    gate = a->last_push_try + (int64_t)a->conf.awake_min_gap_s * 1000;
    if (a->hold_until > gate)
        gate = a->hold_until;
    if (a->backoff_until > gate)
        gate = a->backoff_until;
    return t < gate ? gate : t;
}

static int64_t push_time(struct app *a)
{
    int64_t t = NEVER, gate, poke = NEVER;
    if (a->final_pending) /* the final push has its own schedule */
        return NEVER;
    if (a->parked)
        return a->awake_on ? awake_push_time(a) : NEVER;
    if (a->reboot_pending) /* so has the push that delivers the reboot_mmi result */
        return NEVER;
    if (!a->car.startup_done || a->ign_on_pending)
        t = a->hold_until;
    if (a->fast_due && a->fast_due < t)
        t = a->fast_due;
    if (a->next_push_at < t && car_has_changes(&a->car, a->set.send_location))
        t = a->next_push_at;
    if (a->conf.heartbeat_s > 0) {
        int64_t hb = a->last_push_try + (int64_t)a->conf.heartbeat_s * 1000;
        if (hb < t)
            t = hb;
    }
    if (a->poke_pending) {
        poke = a->last_push_try + CTL_POKE_GAP_MS;
        if (a->hold_until > poke)
            poke = a->hold_until;
        if (a->backoff_until > poke)
            poke = a->backoff_until;
    }
    if (t == NEVER)
        return poke;
    gate = a->last_push_try + a->conf.min_gap_ms;
    if (a->hold_until > gate)
        gate = a->hold_until;
    if (a->backoff_until > gate)
        gate = a->backoff_until;
    if (t < gate)
        t = gate;
    return poke < t ? poke : t;
}

static int run(struct app *a)
{
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sa.sa_handler = SIG_IGN;
    sigaction(SIGPIPE, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    a->dsi_fd = -1;
    a->state = ST_OFFLINE;
    scopy(a->last_error, sizeof a->last_error, "no push yet", (size_t)-1);
    a->hold_until = a->next_push_at = now_ms() + (int64_t)a->conf.first_push_delay_s * 1000;
    a->loc_clock = now_ms();
    a->loc_last_rc = -1;
    a->extra_last_rc = -1;
    a->extra_why = -1;
    a->engine_why = -1;
    a->status_dirty = 1;
    LOGI("hamib %s started: %d sensors, boot %u, push to %s:%s%s%s", HAMIB_VERSION, a->map.n,
         a->car.boot, a->conf.host, a->conf.port, a->conf.dry_run ? " (dry run)" : "",
         a->set.enabled ? "" : " (disabled by settings)");
    if (car_map_has_gps(&a->car))
        LOGI("location: from the map (_gps_* ids); %s is not read", a->conf.location_path[0] ?
             a->conf.location_path : "the location file");
    else if (a->conf.location_path[0])
        LOGI("location: from %s (when send_location=1)", a->conf.location_path);
    if (a->conf.extra_path[0])
        LOGI("extra: AdBlue sensors from %s", a->conf.extra_path);
    if (a->set.awake_reporting && a->pwr_sid < 0)
        LOGW("awake reporting: the map has no mmi_power_state; only a closed DSI stream and "
             "awake_max_s stop it");

    while (!g_stop) {
        int64_t now = now_ms(), wake;
        int timeout;
        struct pollfd pf[8];

        if (now >= a->next_settings_check) {
            int was = a->set.enabled;
            if (settings_check(&a->set, a->conf.settings_path)) {
                LOGI("settings: enabled=%d send_location=%d interval_s=%d show_popups=%d tunnel_allowed=%d "
                     "awake_reporting=%d",
                     a->set.enabled, a->set.send_location, a->set.interval_s, a->set.show_popups,
                     a->set.tunnel_allowed, a->set.awake_reporting);
                a->status_dirty = 1;
                if (!a->set.enabled || !a->set.tunnel_allowed)
                    tunnel_close(a->tun, "disabled by settings", TUN_CLOSE_DISABLED);
                if (!a->set.enabled) {
                    control_close(a->ctl, "disabled by settings", CTL_CLOSE_DISABLED);
                    a->poke_pending = 0;
                }
                if (was && !a->set.enabled) {
                    dsi_close(a);
                    a->final_pending = 0;
                    net_close(a->conn);
                    a->conn = NULL;
                } else if (!was && a->set.enabled) {
                    a->dsi_next_try = 0;
                    a->dsi_backoff_s = 0;
                    a->hold_until = now + (int64_t)a->conf.first_push_delay_s * 1000;
                }
            }
            a->next_settings_check = now + 1000;
        }

        if (!a->set.enabled) {
            set_state(a, ST_DISABLED, "disabled by settings");
            awake_update(a, now); /* stopped (no push: disabled means no network) */
            status_write(a, 0);
            poll(NULL, 0, 1000);
            continue;
        }
        if (a->state == ST_DISABLED)
            set_state(a, a->last_ok_s ? ST_OK : ST_OFFLINE, "");

        if (now >= a->next_file_check) { /* a stat every 2 s, a read only on change */
            location_check(a, now);
            extra_file_check(a);
            a->next_file_check = now + 2000;
        }

        if (a->dsi_fd < 0 && now >= a->dsi_next_try)
            dsi_connect(a);

        { /* hold:<ms> debounce: rest values whose hold expired (e.g. blinker stopped) */
            int hf;
            a->car.now_ms = now;
            hf = car_tick(&a->car);
            if ((hf & CAR_FAST) && !a->fast_due)
                a->fast_due = now + a->conf.coalesce_ms;
        }

        if (a->off_confirm_at && now >= a->off_confirm_at) {
            a->off_confirm_at = 0;
            if (a->car.ignition == 0) {
                LOGI("ignition off confirmed after the grace window");
                ignition_off_now(a);
            }
        }

        if (a->reboot_pending && now >= a->reboot_next_try) {
            reboot_step(a);
            continue;
        }

        if (a->final_pending && now >= a->final_next_try) {
            /* first attempt: the final_timeout_s window; network retries: net_timeout_s each,
             * never beyond final_retry_until */
            int64_t dl = a->final_attempts == 0 ? a->final_deadline
                                                : now + (int64_t)a->conf.net_timeout_s * 1000;
            int rc = -1;
            if (dl > a->final_retry_until)
                dl = a->final_retry_until;
            if (!a->ever_on && !a->last_ok_s)
                LOGI("ignition off, never on and nothing pushed in this boot: no final push "
                     "(nothing changed since the last switch-off)");
            else if (a->state == ST_AUTH && now < a->backoff_until)
                LOGW("ignition off during the 401 pause: no final push");
            else if (now < dl) {
                if (a->final_attempts == 0) {
                    location_check(a, now); /* the parking position, if the module just wrote it */
                    extra_file_check(a);
                }
                a->final_attempts++;
                /* "awake": true when awake reporting will follow (else no key: the old body) */
                rc = do_push(a, "ignition_off", 1, &dl,
                             a->set.awake_reporting && !a->pwr_stop && a->dsi_fd >= 0
                                 ? CAR_AWAKE_TRUE : CAR_AWAKE_NONE);
            } else
                LOGW("ignition-off window passed before the final push could start");
            if (rc == PUSH_NET && a->last_net_rc != NET_ERR_TLS && a->last_net_rc != NET_ERR_PIN &&
                a->car.ignition == 0 && now_ms() + 1000 < a->final_retry_until) {
                /* DNS/connect/timeout (e.g. LTE not up yet after boot): retry, bounded */
                a->final_next_try = now_ms() + 5000;
                LOGW("final push failed on the network: retrying in 5 s (gives up %lld s from now)",
                     (long long)((a->final_retry_until - now_ms()) / 1000));
                a->last_push_try = now;
                a->status_dirty = 1;
                continue;
            }
            if (rc != PUSH_OK && rc != -1)
                after_push(a, rc);
            a->last_push_try = now;
            a->final_pending = 0;
            /* The ignition may have come back while the final push was in flight (the pump
             * handled it): re-check the current value instead of parking blindly. */
            if (a->car.ignition == 1) {
                LOGI("ignition back on during the final push: not parking");
                a->parked = 0;
                a->ign_on_pending = 1;
                a->status_dirty = 1;
                continue;
            }
            a->parked = 1;
            a->fast_due = 0;
            a->reboot_kick = 0; /* a refusal rides on the ignition_on push */
            net_close(a->conn); /* normally already closed by the ignition_off push */
            a->conn = NULL;
            tunnel_close(a->tun, "ignition off", TUN_CLOSE_IGNITION_OFF);
            tunnel_requests(a); /* refuses any tunnel_open: ignition is off */
            a->last_push_try = now;
            save_state(a);
            if (a->set.awake_reporting)
                LOGI("parked: no control socket and no tunnel until ignition on; awake reporting "
                     "while the MMI runs");
            else
                LOGI("parked: no network activity until ignition on");
            a->status_dirty = 1;
            status_write(a, 1);
            continue;
        }

        awake_update(a, now);
        if (a->sleep_push_due) {
            /* one "awake": false push: no more reports follow. Only when pushes work (no DNS
             * or connect waits on a network that is down), one attempt, 3 s at most. */
            int64_t dl = now + 3000;
            a->sleep_push_due = 0;
            a->awake_announced = 0;
            if (a->parked && a->state == ST_OK && now >= a->backoff_until && a->car.startup_done) {
                int rc;
                LOGI("awake reporting: telling Home Assistant that no more reports follow");
                rc = do_push(a, "update", 0, &dl, CAR_AWAKE_FALSE);
                if (rc != PUSH_OK)
                    after_push(a, rc);
                a->last_push_try = now;
                a->fast_due = 0;
                continue;
            }
        }

        if (now >= push_time(a)) {
            /* parked: awake reporting (push_time is NEVER otherwise) */
            int awake = a->parked;
            const char *ev = !a->car.startup_done ? "startup"
                             : awake               ? "update"
                             : a->ign_on_pending  ? "ignition_on"
                                                  : "update";
            int64_t dl = now + (int64_t)(awake && a->conf.net_timeout_s > 10 ? 10 : a->conf.net_timeout_s) * 1000;
            int poked = a->poke_pending, rc;
            a->poke_pending = 0; /* every response carries all pending commands */
            if (poked)
                LOGD("push for a poke");
            rc = do_push(a, ev, !a->car.startup_done, &dl, awake ? CAR_AWAKE_TRUE : CAR_AWAKE_NONE);
            after_push(a, rc);
            if (rc == PUSH_OK)
                a->ign_on_pending = 0;
            a->last_push_try = now;
            a->next_push_at = now + (int64_t)effective_interval(a) * 1000;
            /* changes that arrived during the push (or a failed push) open a new window */
            a->fast_due = car_has_fast_changes(&a->car) ? now_ms() + a->conf.coalesce_ms : 0;
            /* a poke brought new commands: their acks/results follow promptly, once (that push
             * is no poke push, so this cannot chain) */
            if (poked && rc == PUSH_OK && a->last_new_cmds > 0 && a->car.nres && !a->fast_due)
                a->fast_due = now_ms() + a->conf.coalesce_ms;
            if (a->reboot_kick) {
                /* a reboot_mmi refusal goes out promptly: HA drops the command on the ack, so
                 * this cannot loop (an accepted one is delivered by reboot_step) */
                a->reboot_kick = 0;
                if (!a->reboot_pending && !a->fast_due)
                    a->fast_due = now_ms() + a->conf.coalesce_ms;
            }
            tunnel_requests(a); /* after fast_due: a real tunnel change may schedule a push */
            continue; /* re-evaluate: ignition may have gone off meanwhile */
        }

        /* control socket: closed whenever it may not stay open (the usual causes, ignition off
         * and disabled, close it right where they happen); opened when allowed */
        if (control_state(a->ctl) != CTL_OFF && !control_keep(a)) {
            control_close(a->ctl, "not allowed now", a->set.enabled ? CTL_CLOSE_IGNITION_OFF : CTL_CLOSE_DISABLED);
            a->status_dirty = 1;
        }
        if (control_may_open(a, now)) {
            control_connect(a);
            continue; /* re-evaluate: the open took time */
        }

        /* idle kept-alive connection: close it (the server would after ~65 s anyway) */
        if (a->conn && now - a->conn_last_use >= (int64_t)a->conf.keepalive_idle_s * 1000) {
            LOGD("closing idle HTTPS connection");
            net_close(a->conn);
            a->conn = NULL;
            a->status_dirty = 1;
        }

        if (a->conf.state_path[0] && a->conf.state_save_s > 0 && now >= a->next_state_save &&
            a->car.changed_since_save)
            save_state(a);
        status_write(a, 0);

        /* sleep until the next thing to do (max 1 s for the settings check) */
        wake = now + 1000;
        {
            int64_t t = push_time(a);
            if (t < wake)
                wake = t;
            if (a->conn && a->conn_last_use + (int64_t)a->conf.keepalive_idle_s * 1000 < wake)
                wake = a->conn_last_use + (int64_t)a->conf.keepalive_idle_s * 1000;
            if (a->off_confirm_at && a->off_confirm_at < wake)
                wake = a->off_confirm_at;
            if (a->final_pending && a->final_next_try < wake)
                wake = a->final_next_try;
            if (a->reboot_pending && a->reboot_next_try < wake)
                wake = a->reboot_next_try;
            {
                int64_t h = car_next_hold(&a->car);
                if (h && h < wake)
                    wake = h;
            }
        }
        if (a->dsi_fd < 0 && a->dsi_next_try < wake)
            wake = a->dsi_next_try;
        if (a->status_dirty && a->status_written + 2000 < wake)
            wake = a->status_written + 2000;
        {
            int tt = tunnel_timeout_ms(a->tun);
            if (tt >= 0 && now + tt < wake)
                wake = now + tt;
            tt = control_timeout_ms(a->ctl);
            if (tt >= 0 && now + tt < wake)
                wake = now + tt;
            if (control_keep(a) && control_state(a->ctl) == CTL_OFF && a->ctl_retry_at > now &&
                a->ctl_retry_at < wake)
                wake = a->ctl_retry_at;
        }
        timeout = (int)(wake - now);
        if (timeout < 0)
            timeout = 0;
        {
            int np = 0, nt, nc, rc, tun_state = tunnel_state(a->tun);
            if (a->dsi_fd >= 0) {
                pf[0].fd = a->dsi_fd;
                pf[0].events = POLLIN;
                pf[0].revents = 0;
                np = 1;
            }
            /* the control socket's entry first: tunnel_pollfds wants up to 5 entries */
            nc = control_pollfd(a->ctl, pf + np);
            nt = tunnel_pollfds(a->tun, pf + np + nc, (int)(sizeof pf / sizeof pf[0]) - np - nc);
            rc = poll(np + nc + nt ? pf : NULL, (nfds_t)(np + nc + nt), timeout);
            if (rc > 0 && np && pf[0].revents)
                dsi_read(a);
            if (nc && control_state(a->ctl) == CTL_UP) {
                int ev = control_service(a->ctl, pf + np);
                if (ev & CTL_EV_POKE) {
                    LOGI("control: poke from Home Assistant%s", a->poke_pending ? " (one push pending)" : "");
                    if (!a->parked && !a->final_pending)
                        a->poke_pending = 1;
                }
                if (ev & CTL_EV_DOWN)
                    control_down(a);
            }
            if (nt && tunnel_state(a->tun) == TUN_UP)
                tunnel_service(a->tun, pf + np + nc, nt);
            if (tunnel_state(a->tun) != tun_state)
                a->status_dirty = 1;
        }
    }

    LOGI("stopping");
    net_close(a->conn);
    a->conn = NULL;
    tunnel_close(a->tun, "daemon stopping", TUN_CLOSE_SHUTDOWN);
    control_close(a->ctl, "daemon stopping", CTL_CLOSE_SHUTDOWN);
    save_state(a);
    status_write(a, 1);
    dsi_close(a);
    net_free(a->net);
    return 0;
}

/* ---------------- CLI helpers ---------------- */

static int cmd_status(struct app *a)
{
    char *s = read_file(a->conf.status_path, 8192, NULL);
    if (!s) {
        fprintf(stderr, "hamib: no status file at %s (daemon not running?)\n", a->conf.status_path);
        return 1;
    }
    fputs(s, stdout);
    free(s);
    return 0;
}

static int cmd_enable(struct app *a, int on)
{
    if (settings_write_key(a->conf.settings_path, "enabled", on ? "1" : "0")) {
        fprintf(stderr, "hamib: cannot write %s\n", a->conf.settings_path);
        return 1;
    }
    printf("enabled=%d (%s)\n", on, a->conf.settings_path);
    return 0;
}

static int cmd_parse(struct app *a, const char *mapfile, const char *capture)
{
    char err[300], line[LBUF];
    FILE *f;
    int i;
    struct push_snap *snap;
    if (map_load(&a->map, mapfile ? mapfile : a->conf.map_path, a->conf.ignition_sensor, err, sizeof err)) {
        fprintf(stderr, "hamib: %s\n", err);
        return 1;
    }
    car_init(&a->car, &a->map);
    scopy(a->car.car_id, sizeof a->car.car_id, a->conf.car_id, (size_t)-1);
    f = fopen(capture, "rb");
    if (!f) {
        fprintf(stderr, "hamib: cannot open %s\n", capture);
        return 1;
    }
    while (fgets(line, sizeof line, f)) {
        size_t n = strlen(line);
        int fl;
        while (n && (line[n - 1] == '\n' || line[n - 1] == '\r'))
            line[--n] = 0;
        {   /* offline: the tracer timestamps are the clock (hold:<ms>) */
            struct dsi_line l;
            if (dsi_parse_line(line, n, &l) == 0) {
                a->car.now_ms = l.ms;
                car_tick(&a->car);
            }
        }
        fl = car_line(&a->car, line, n);
        if (fl & CAR_IGNITION) {
            struct dsi_line l;
            long ms = dsi_parse_line(line, n, &l) == 0 ? l.ms : -1;
            printf("ignition %s at %ld ms\n", a->car.ignition ? "on" : "off", ms);
        }
    }
    a->car.now_ms += 600000; /* end of capture: let pending holds expire */
    car_tick(&a->car);
    fclose(f);
    printf("lines %ld, malformed %ld\n", a->car.lines_seen, a->car.lines_bad);
    for (i = 0; i < a->map.n; i++) {
        const struct sstate *s = &a->car.st[i];
        printf("sensor %s = %s%s%s\n", a->map.s[i].id,
               s->v.t == JT_NONE ? "(no data)" : s->v.t == JT_NULL ? "null" : s->v.s,
               a->map.s[i].unit[0] ? " " : "", a->map.s[i].unit);
    }
    snap = malloc(sizeof *snap);
    if (snap && car_build_push(&a->car, "startup", 1, 1, 0, a->body, sizeof a->body, snap) > 0)
        printf("body %s\n", a->body);
    free(snap);
    return 0;
}

static int cmd_check(struct app *a)
{
    char err[300], head[1024];
    struct http_resp r;
    int64_t dl;
    int rc, len;
    if (conf_finish(&a->conf, err, sizeof err)) {
        fprintf(stderr, "hamib: %s\n", err);
        return 1;
    }
    log_open("-", 0, a->conf.log_level);
    map_init(&a->map);
    car_init(&a->car, &a->map);
    scopy(a->car.car_id, sizeof a->car.car_id, a->conf.car_id, (size_t)-1);
    a->car.boot = 0; /* boot 0: never newer than a real daemon boot */
    a->car.startup_done = 1;
    a->dsi_fd = -1;
    if (setup_net(a))
        return 1;
    {
        struct push_snap *snap = malloc(sizeof *snap);
        len = snap ? car_build_push(&a->car, "update", 0, 0, uptime_s(), a->body, sizeof a->body, snap) : -1;
        free(snap);
    }
    if (len < 0)
        return 1;
    http_request_head(head, sizeof head, a->conf.host, a->conf.port, a->conf.path, a->conf.car_token,
                      (size_t)len, 0);
    dl = now_ms() + (int64_t)a->conf.net_timeout_s * 1000;
    rc = net_exchange(a->net, head, strlen(head), a->body, (size_t)len, &dl, a->resp, sizeof a->resp, &r);
    if (rc != NET_OK) {
        printf("FAIL %s\n", net_error(a->net));
        return 2;
    }
    printf("HTTP %d\n%s\n", r.status, a->resp + r.body_off);
    return r.status >= 200 && r.status < 300 ? 0 : 3;
}

static void usage(void)
{
    fprintf(stderr,
            "usage: hamib [-c CONFIG] [run|status|enable|disable|check]\n"
            "       hamib [-c CONFIG] [-m MAP] parse CAPTURE\n"
            "       hamib [-c CONFIG] record [DIR]     raw tracer recorder (default rec_dir)\n"
            "       hamib [-c CONFIG] record --stop\n"
            "       hamib --version\n"
            "default CONFIG: " HAMIB_DIR "/hamib.conf\n");
}

int main(int argc, char **argv)
{
    static struct app app; /* large buffers: keep off the stack */
    const char *cfg = HAMIB_DIR "/hamib.conf", *mapfile = NULL, *cmd = "run";
    int i;

    for (i = 1; i < argc; i++) {
        if (strcmp(argv[i], "-c") == 0 && i + 1 < argc) {
            cfg = argv[++i];
        } else if (strcmp(argv[i], "-m") == 0 && i + 1 < argc) {
            mapfile = argv[++i];
        } else if (strcmp(argv[i], "--version") == 0 || strcmp(argv[i], "-V") == 0) {
            printf("hamib %s\n", HAMIB_VERSION);
            return 0;
        } else if (argv[i][0] == '-') {
            usage();
            return 2;
        } else {
            cmd = argv[i];
            break;
        }
    }
    app.dsi_fd = -1;

    if (strcmp(cmd, "run") == 0) {
        if (setup_run(&app, cfg))
            return 1;
        return run(&app);
    }
    if (strcmp(cmd, "parse") == 0) {
        if (i + 1 >= argc) {
            usage();
            return 2;
        }
        if (load_common(&app, cfg, 0))
            return 1;
        return cmd_parse(&app, mapfile, argv[i + 1]);
    }
    if (load_common(&app, cfg, strcmp(cmd, "check") == 0))
        return 1;
    if (strcmp(cmd, "record") == 0) {
        const char *arg = i + 1 < argc ? argv[i + 1] : NULL;
        if (arg && strcmp(arg, "--stop") == 0)
            return record_stop(&app.conf);
        return record_main(&app.conf, arg);
    }
    if (strcmp(cmd, "status") == 0)
        return cmd_status(&app);
    if (strcmp(cmd, "enable") == 0)
        return cmd_enable(&app, 1);
    if (strcmp(cmd, "disable") == 0)
        return cmd_enable(&app, 0);
    if (strcmp(cmd, "check") == 0)
        return cmd_check(&app);
    usage();
    return 2;
}
