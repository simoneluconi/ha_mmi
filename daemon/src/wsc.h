/*
 * hamib: RFC 6455 client connection over a hamib TLS connection, shared by the SSH tunnel
 * (tunnel.c) and the control socket (control.c).
 *
 * The upgrade is blocking and bounded by a deadline (as every hamib network wait: the net pump
 * keeps reading the DSI stream meanwhile). After it everything is non-blocking: frames are
 * encoded (masked) into the caller's send buffer and flushed as far as the socket takes them;
 * the caller reads into its receive buffer and decodes with ws_decode(). Buffers belong to the
 * caller. Single-threaded.
 */
#ifndef HAMIB_WSC_H
#define HAMIB_WSC_H

#include <stddef.h>
#include <stdint.h>
#include "net.h"

struct wsc {
    struct tls_conn *c;        /* NULL = not connected */
    uint32_t rng;              /* masking keys (xorshift32 seeded from the TLS DRBG) */
    unsigned char *rbuf;       /* received bytes not parsed yet */
    size_t rcap, rlen;
    unsigned char *sbuf;       /* encoded frames not written yet */
    size_t scap, slen;
    size_t max_msg;            /* largest frame payload accepted (ws_decode limit) */
    int peer_closed;           /* the server sent a close frame: answer it, do not wait */
};

/* Connect and upgrade: GET path with Upgrade: websocket and Authorization: Bearer token,
 * 101 and Sec-WebSocket-Accept verified. rbuf/rcap/sbuf/scap/max_msg must be set. Bytes that
 * follow the 101 response land in rbuf. 0 = up. -1 = failed: err says why, *http is the HTTP
 * status of a refused upgrade (0 = no HTTP answer: DNS, connect, TLS, timeout). */
int wsc_open(struct wsc *w, struct net *n, const char *host, const char *port, const char *path,
             const char *token, int64_t *deadline, int *http, char *err, size_t errsz);
/* Write what is queued, as far as the socket takes it. 0, or -1 on a write error. */
int wsc_flush(struct wsc *w);
/* Queue one frame (FIN, masked; hdr is prepended to the payload) and flush.
 * 0, -1 = write error, -2 = the send buffer is full. */
int wsc_send(struct wsc *w, int opcode, const unsigned char *hdr, size_t hlen,
             const unsigned char *p, size_t n);
/* Read what is available into rbuf. >0 bytes, 0 = nothing now (or rbuf full),
 * -1 = closed by the server, -2 = error. */
int wsc_read(struct wsc *w);
/* Send a close frame (status 1000 + reason, NULL = none) behind what is queued; then, if
 * wait_reply and the server did not close first, wait for its close frame. At most 1 s in all. */
void wsc_send_close(struct wsc *w, const char *reason, int wait_reply);
/* Drop the connection (TLS close_notify, never waits) and the buffered bytes. */
void wsc_drop(struct wsc *w);

#endif
