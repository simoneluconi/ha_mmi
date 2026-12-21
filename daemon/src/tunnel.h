/*
 * hamib: on-demand SSH tunnel over the HA integration (ha_mmi protocol v1.1).
 *
 * One WebSocket (wss://<host>/api/ha_mmi/tunnel, Bearer car_token) carries up to 4
 * multiplexed TCP channels to 127.0.0.1:<target_port> (sshd). Binary frames:
 *   op(1) | channel id (2, big endian) | payload
 * ops: 0x01 OPEN (HA->car), 0x02 DATA, 0x03 CLOSE, 0x04 OPEN_OK, 0x05 OPEN_FAIL (car->HA).
 * At most TUNNEL_MAX_DATA data bytes per frame (a WebSocket message is at most 3 + 16384).
 * Runs inside the daemon's poll loop: no threads, bounded buffers, TCP backpressure.
 * Torn down on ignition-off, WebSocket error, idle timeout or a tunnel_close command.
 */
#ifndef HAMIB_TUNNEL_H
#define HAMIB_TUNNEL_H

/* <stddef.h> before <poll.h>: on QNX 6.5 poll.h marks size_t as defined without the typedef */
#include <stddef.h>
#include <stdint.h>
#include "net.h"
#include <poll.h>

enum { TUN_OFF = 0, TUN_CONNECTING = 1, TUN_UP = 2 };

#define TUNNEL_MAX_DATA 16384

/* Reason in the WebSocket close frame (status 1000), docs/PROTOCOL.md "Wire contract". On the
 * first four (hamib ends the tunnel on purpose) Home Assistant turns the tunnel switch off
 * instead of offering tunnel_open again; on the others the switch stays on and HA re-offers
 * the tunnel with the next push response. */
#define TUN_CLOSE_IDLE "idle"                 /* tunnel_idle_s without channel traffic */
#define TUN_CLOSE_IGNITION_OFF "ignition_off" /* definite ignition off */
#define TUN_CLOSE_REQUESTED "tunnel_close"    /* tunnel_close command from HA */
#define TUN_CLOSE_DISABLED "disabled"         /* enabled=0 or tunnel_allowed=0 in settings */
#define TUN_CLOSE_SHUTDOWN "shutdown"         /* daemon stopping (SIGTERM) */
#define TUN_CLOSE_NO_RESPONSE "no_response"   /* nothing from HA for 90 s */
#define TUN_CLOSE_ERROR "error"               /* WebSocket protocol or write error */

struct tunnel_cfg {
    const char *host;          /* Host header */
    const char *port;
    const char *path;          /* e.g. /api/audi_mmi/tunnel */
    const char *token;
    int target_port;           /* local TCP port for OPEN (22) */
    int idle_s;                /* close after this long without channel traffic */
    int ping_s;                /* WebSocket ping interval */
};

struct tunnel;

struct tunnel *tunnel_new(struct net *n, const struct tunnel_cfg *cfg);
/* Open the WebSocket (blocking, bounded by *deadline). 0 on success, else -1 with err. */
int tunnel_open(struct tunnel *t, int64_t *deadline, char *err, size_t errsz);
/* Close the tunnel. why: for the log. reason: one of TUN_CLOSE_* for HA, or NULL. Sends the
 * close frame after what is still queued and waits for HA's reply: at most ~1 s. */
void tunnel_close(struct tunnel *t, const char *why, const char *reason);
int tunnel_state(const struct tunnel *t);
const char *tunnel_state_name(const struct tunnel *t);
/* Fill pollfds (returns how many; max 5). */
int tunnel_pollfds(struct tunnel *t, struct pollfd *p, int max);
/* Handle poll results for the fds returned by tunnel_pollfds, plus timers. */
void tunnel_service(struct tunnel *t, const struct pollfd *p, int np);
/* Milliseconds until the next timer (ping/idle), or -1 if off. */
int tunnel_timeout_ms(const struct tunnel *t);

#endif
