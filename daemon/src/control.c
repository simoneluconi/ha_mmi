/* hamib: control socket (Home Assistant pokes the car to push at once). See control.h. */
#include "control.h"
#include "json.h"
#include "log.h"
#include "util.h"
#include "ws.h"
#include "wsc.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define C_WSHDR 14
#define C_RBUF (2 * (CTL_MAX_MSG + C_WSHDR))
#define C_SBUF 1024                  /* pings, pongs (<= 125 bytes each) and the close frame */

struct control {
    struct net *net;
    char host[256], port[8], path[256], token[128];
    int ping_s;
    int state;
    struct wsc w;
    int64_t *open_deadline;
    char abort_reason[32];
    unsigned char rbuf[C_RBUF];
    unsigned char sbuf[C_SBUF];
    int64_t last_rx, last_ping, up_since;
    unsigned pokes;
};

struct control *control_new(struct net *n, const struct control_cfg *cfg)
{
    struct control *c = calloc(1, sizeof *c);
    if (!c)
        return NULL;
    c->net = n;
    scopy(c->host, sizeof c->host, cfg->host, (size_t)-1);
    scopy(c->port, sizeof c->port, cfg->port, (size_t)-1);
    scopy(c->path, sizeof c->path, cfg->path, (size_t)-1);
    scopy(c->token, sizeof c->token, cfg->token, (size_t)-1);
    c->ping_s = cfg->ping_s > 0 ? cfg->ping_s : 45;
    c->w.rbuf = c->rbuf;
    c->w.rcap = sizeof c->rbuf;
    c->w.sbuf = c->sbuf;
    c->w.scap = sizeof c->sbuf;
    c->w.max_msg = CTL_MAX_MSG;
    return c;
}

int control_state(const struct control *c)
{
    return c ? c->state : CTL_OFF;
}

static int64_t dead_after_ms(const struct control *c)
{
    return 2 * (int64_t)c->ping_s * 1000 + 10000;
}

int control_is_poke(const char *msg, size_t n)
{
    struct jv root, t;
    char type[16];
    if (jr_root(msg, n, &root) || jr_type(&root) != '{' || jr_get(&root, "t", &t) ||
        jr_type(&t) != '"' || jr_str(&t, type, sizeof type))
        return 0;
    return strcmp(type, "poke") == 0;
}

int64_t control_backoff_ms(int n, uint32_t rnd)
{
    static const int steps[] = {2, 5, 15, 30, 60};
    int64_t base;
    if (n < 1)
        n = 1;
    if (n > (int)(sizeof steps / sizeof steps[0]))
        n = (int)(sizeof steps / sizeof steps[0]);
    base = (int64_t)steps[n - 1] * 1000;
    return base + (int64_t)(rnd % 1001u) * base / 4000; /* + 0..25 % */
}

int control_open(struct control *c, int64_t *deadline, int *http, char *err, size_t errsz)
{
    *http = 0;
    if (c->state == CTL_UP)
        return 0;
    c->state = CTL_CONNECTING;
    c->open_deadline = deadline;
    c->abort_reason[0] = 0;
    if (wsc_open(&c->w, c->net, c->host, c->port, c->path, c->token, deadline, http, err, errsz))
        goto fail;
    if (c->state != CTL_CONNECTING) { /* aborted meanwhile (ignition off, disabled) */
        wsc_send_close(&c->w, c->abort_reason, 0);
        wsc_drop(&c->w);
        snprintf(err, errsz, "aborted");
        goto fail;
    }
    c->state = CTL_UP;
    c->open_deadline = NULL;
    c->last_rx = c->last_ping = c->up_since = now_ms();
    c->pokes = 0;
    LOGI("control: up (ping every %d s)", c->ping_s);
    return 0;
fail:
    c->state = CTL_OFF;
    c->open_deadline = NULL;
    return -1;
}

void control_close(struct control *c, const char *why, const char *reason)
{
    if (!c || c->state == CTL_OFF)
        return;
    if (c->state == CTL_CONNECTING && c->open_deadline) {
        *c->open_deadline = 0; /* abort the running open */
        c->state = CTL_OFF;
        scopy(c->abort_reason, sizeof c->abort_reason, reason, (size_t)-1);
        LOGI("control: open aborted (%s)", why);
        return;
    }
    /* a dead or broken connection gets the frame, but no wait for a reply */
    wsc_send_close(&c->w, c->w.peer_closed ? NULL : reason,
                   reason && strcmp(reason, CTL_CLOSE_NO_RESPONSE) != 0 &&
                       strcmp(reason, CTL_CLOSE_ERROR) != 0);
    wsc_drop(&c->w);
    c->state = CTL_OFF;
    LOGI("control: closed (%s%s%s%s; up %lld s, %u poke(s))", why, reason ? "; reason \"" : "",
         reason ? reason : "", reason ? "\"" : "", (long long)((now_ms() - c->up_since) / 1000),
         c->pokes);
}

int control_pollfd(struct control *c, struct pollfd *p)
{
    if (!c || c->state != CTL_UP)
        return 0;
    p->fd = net_conn_fd(c->w.c);
    p->events = POLLIN;
    if (c->w.slen)
        p->events |= net_wants_write(c->w.c) ? POLLOUT : POLLIN;
    p->revents = 0;
    return 1;
}

int control_timeout_ms(const struct control *c)
{
    int64_t now = now_ms(), next;
    if (!c || c->state != CTL_UP)
        return -1;
    next = c->last_ping + (int64_t)c->ping_s * 1000;
    if (c->last_rx + dead_after_ms(c) < next)
        next = c->last_rx + dead_after_ms(c);
    return next <= now ? 0 : (int)(next - now);
}

/* Parse the complete frames in rbuf. Returns CTL_EV_POKE if a poke arrived; *bad = 1 on a
 * protocol error or HA's close frame. */
static int parse(struct control *c, int *bad)
{
    size_t off = 0;
    int ev = 0;
    while (off < c->w.rlen) {
        int fin, op;
        unsigned char *pl;
        size_t pn;
        int k = ws_decode(c->w.rbuf + off, c->w.rlen - off, CTL_MAX_MSG, &fin, &op, &pl, &pn);
        if (k == 0)
            break;
        if (k < 0) {
            LOGW("control: WebSocket protocol error (bad frame or larger than %d bytes)", CTL_MAX_MSG);
            *bad = 1;
            break;
        }
        off += (size_t)k;
        c->last_rx = now_ms();
        if (op == WS_PING) {
            wsc_send(&c->w, WS_PONG, NULL, 0, pl, pn);
        } else if (op == WS_CLOSE) {
            char why[64] = "";
            if (pn > 2) {
                scopy(why, sizeof why, (const char *)pl + 2, pn - 2);
                sanitize(why);
            }
            LOGI("control: Home Assistant closed the WebSocket (%u %s)",
                 pn >= 2 ? ((unsigned)pl[0] << 8) | pl[1] : 1005u, why);
            c->w.peer_closed = 1;
            *bad = 1;
            break;
        } else if (op == WS_TEXT && fin) {
            if (control_is_poke((const char *)pl, pn)) {
                c->pokes++;
                ev |= CTL_EV_POKE;
            } else {
                LOGD("control: message ignored (%u bytes)", (unsigned)pn);
            }
        } else if (op != WS_PONG) {
            LOGD("control: frame ignored (opcode %d%s)", op, fin ? "" : ", fragment");
        }
    }
    if (off) {
        memmove(c->w.rbuf, c->w.rbuf + off, c->w.rlen - off);
        c->w.rlen -= off;
    }
    return ev;
}

int control_service(struct control *c, const struct pollfd *p)
{
    int64_t now;
    int ev = 0, bad = 0, rounds;
    (void)p;
    if (!c || c->state != CTL_UP)
        return 0;
    /* read until the socket has nothing more (mbedTLS may hold decrypted bytes) */
    for (rounds = 0; rounds < 8 && !bad; rounds++) {
        int r = wsc_read(&c->w);
        ev |= parse(c, &bad);
        if (r < 0 && !bad) {
            LOGI("control: connection %s", r == -1 ? "closed by Home Assistant" : "error");
            bad = 2;
        }
        if (r == 0)
            break;
    }
    if (!bad && wsc_flush(&c->w))
        bad = 2;
    if (bad) {
        control_close(c, "connection ended", bad == 2 ? CTL_CLOSE_ERROR : NULL);
        return ev | CTL_EV_DOWN;
    }
    now = now_ms();
    if (now - c->last_rx >= dead_after_ms(c)) {
        LOGW("control: nothing from Home Assistant for %lld s (no pong): dead",
             (long long)((now - c->last_rx) / 1000));
        control_close(c, "no pong", CTL_CLOSE_NO_RESPONSE);
        return ev | CTL_EV_DOWN;
    }
    if (now - c->last_ping >= (int64_t)c->ping_s * 1000) {
        c->last_ping = now;
        if (wsc_send(&c->w, WS_PING, NULL, 0, (const unsigned char *)"hamib", 5)) {
            control_close(c, "write error", CTL_CLOSE_ERROR);
            return ev | CTL_EV_DOWN;
        }
    }
    return ev;
}
