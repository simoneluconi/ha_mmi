/*
 * hamib: control socket (ha_mmi protocol v1.2).
 *
 * A WebSocket (wss://<host>/api/ha_mmi/control, Bearer car_token) that the daemon keeps open
 * while the ignition is on. Home Assistant sends one tiny text message when it queues a
 * command for the car:
 *   {"t":"poke"}
 * and the daemon answers with an immediate push (the commands, acks and results keep riding
 * on the HTTPS push and its response). Nothing else travels on it: a poke carries no data and
 * the daemon sends nothing but pings, pongs and its close frame. Other text messages are
 * ignored (forward compatible). The daemon pings every ping_s; nothing from Home Assistant for
 * 2 * ping_s + 10 s = dead (closed with "no_response", reconnected by the caller).
 *
 * Runs in the daemon's poll loop: no threads, small fixed buffers. Opening, the reconnect
 * backoff and the ignition rules are the caller's (main.c).
 */
#ifndef HAMIB_CONTROL_H
#define HAMIB_CONTROL_H

/* <stddef.h> before <poll.h>: on QNX 6.5 poll.h marks size_t as defined without the typedef */
#include <stddef.h>
#include <stdint.h>
#include "net.h"
#include <poll.h>

enum { CTL_OFF = 0, CTL_CONNECTING = 1, CTL_UP = 2 };

/* control_service() result flags */
enum { CTL_EV_POKE = 1, CTL_EV_DOWN = 2 };

/* reason in the daemon's close frame (status 1000); informational for Home Assistant */
#define CTL_CLOSE_IGNITION_OFF "ignition_off"
#define CTL_CLOSE_DISABLED "disabled"
#define CTL_CLOSE_SHUTDOWN "shutdown"
#define CTL_CLOSE_NO_RESPONSE "no_response"
#define CTL_CLOSE_ERROR "error"

#define CTL_MAX_MSG 1024         /* largest message accepted from Home Assistant */
#define CTL_POKE_GAP_MS 500      /* a poke push starts at least this long after the last push */

struct control_cfg {
    const char *host;            /* Host header / SNI (as the push) */
    const char *port;
    const char *path;            /* /api/ha_mmi/control */
    const char *token;
    int ping_s;                  /* ping interval (45 s) */
};

struct control;

struct control *control_new(struct net *n, const struct control_cfg *cfg);
/* Open (blocking, bounded by *deadline; control_close() from the net pump aborts it).
 * 0 = up. -1: err says why, *http = the HTTP status of a refused upgrade, 0 if none. */
int control_open(struct control *c, int64_t *deadline, int *http, char *err, size_t errsz);
/* Close with a close frame (reason: CTL_CLOSE_*, NULL = none). Bounded (~1 s). */
void control_close(struct control *c, const char *why, const char *reason);
int control_state(const struct control *c);
/* The poll entry while up (returns 1), else 0. */
int control_pollfd(struct control *c, struct pollfd *p);
/* Read what arrived, answer pings, send the own ping, check liveness. CTL_EV_* flags;
 * CTL_EV_DOWN: the connection ended (already closed and logged). */
int control_service(struct control *c, const struct pollfd *p);
/* Milliseconds until the next ping or the liveness deadline, -1 if not up. */
int control_timeout_ms(const struct control *c);

/* Pure helpers (unit-tested). */
/* Is this text message a poke ({"t":"poke"})? 1 yes, 0 no (other type or not JSON). */
int control_is_poke(const char *msg, size_t n);
/* Reconnect delay after the n-th consecutive failure (n >= 1): 2, 5, 15, 30, then 60 s, plus a
 * jitter of 0..25 % taken from rnd. */
int64_t control_backoff_ms(int n, uint32_t rnd);

#endif
