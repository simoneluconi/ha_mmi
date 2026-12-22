/* hamib: RFC 6455 client connection (upgrade, send queue, close). See wsc.h. */
#include "wsc.h"
#include "util.h"
#include "ws.h"

#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#define WSC_CLOSE_MS 1000 /* deliver our close frame (and get the reply): at most this long */

/* xorshift32 for WebSocket masking keys (seeded from the TLS DRBG; masking only defeats
 * proxy cache poisoning, it is not a secrecy mechanism) */
static void mask_key(struct wsc *w, unsigned char m[4])
{
    uint32_t x = w->rng;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    w->rng = x;
    memcpy(m, &x, 4);
}

int wsc_open(struct wsc *w, struct net *n, const char *host, const char *port, const char *path,
             const char *token, int64_t *deadline, int *http, char *err, size_t errsz)
{
    char key[32], accept[64], req[1024], resp[4096], hostport[300];
    unsigned char nonce[16];
    struct tls_conn *c = NULL;
    size_t got = 0, rest;
    char *hdr_end = NULL, *p;
    int k;

    *http = 0;
    w->c = NULL;
    w->rlen = w->slen = 0;
    w->peer_closed = 0;
    if (net_open(n, deadline, &c)) {
        snprintf(err, errsz, "%s", net_error(n));
        goto fail;
    }
    if (net_random(n, nonce, sizeof nonce) || net_random(n, (unsigned char *)&w->rng, sizeof w->rng)) {
        snprintf(err, errsz, "RNG failure");
        goto fail;
    }
    w->rng |= 1;
    b64_encode(nonce, sizeof nonce, key, sizeof key);
    if (strcmp(port, "443") == 0)
        snprintf(hostport, sizeof hostport, "%s", host);
    else
        snprintf(hostport, sizeof hostport, "%s:%s", host, port);
    k = snprintf(req, sizeof req,
                 "GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: hamib/" HAMIB_VERSION "\r\n"
                 "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                 "Sec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\n\r\n",
                 path, hostport, key, token);
    if (k < 0 || (size_t)k >= sizeof req || net_write_all(c, req, (size_t)k, deadline)) {
        snprintf(err, errsz, "upgrade request failed: %s", net_error(n));
        goto fail;
    }
    while (!hdr_end) {
        if (got + 1 >= sizeof resp) {
            snprintf(err, errsz, "upgrade response too large");
            goto fail;
        }
        k = net_read_some(c, resp + got, sizeof resp - got - 1, deadline);
        if (k <= 0) {
            snprintf(err, errsz, "upgrade: %s", k == 0 ? "connection closed" : net_error(n));
            goto fail;
        }
        got += (size_t)k;
        resp[got] = 0;
        hdr_end = strstr(resp, "\r\n\r\n");
    }
    if (strncmp(resp, "HTTP/1.1 101", 12) != 0) {
        *http = strncmp(resp, "HTTP/1.", 7) == 0 ? atoi(resp + 9) : 0;
        snprintf(err, errsz, "upgrade refused: HTTP %d", *http);
        goto fail;
    }
    if (ws_accept(key, accept, sizeof accept)) {
        snprintf(err, errsz, "accept computation failed");
        goto fail;
    }
    /* case-insensitive header search for Sec-WebSocket-Accept */
    for (p = resp; p < hdr_end; p++) {
        if ((*p == '\n') && strncasecmp(p + 1, "Sec-WebSocket-Accept:", 21) == 0) {
            char *v = p + 22;
            while (*v == ' ')
                v++;
            if (strncmp(v, accept, strlen(accept)) == 0)
                break;
            snprintf(err, errsz, "bad Sec-WebSocket-Accept");
            goto fail;
        }
    }
    if (p >= hdr_end) {
        snprintf(err, errsz, "missing Sec-WebSocket-Accept");
        goto fail;
    }
    rest = got - (size_t)(hdr_end + 4 - resp);
    if (rest > w->rcap) {
        snprintf(err, errsz, "too much data after the upgrade");
        goto fail;
    }
    memcpy(w->rbuf, hdr_end + 4, rest);
    w->rlen = rest;
    w->c = c;
    return 0;
fail:
    if (c)
        net_close(c);
    return -1;
}

int wsc_flush(struct wsc *w)
{
    while (w->slen > 0) {
        int k = net_write_nb(w->c, w->sbuf, w->slen);
        if (k == 0)
            return 0;
        if (k < 0)
            return -1;
        memmove(w->sbuf, w->sbuf + k, w->slen - (size_t)k);
        w->slen -= (size_t)k;
    }
    return 0;
}

int wsc_send(struct wsc *w, int opcode, const unsigned char *hdr, size_t hlen,
             const unsigned char *p, size_t n)
{
    unsigned char m[4];
    int len;
    if (!w->c || !w->sbuf)
        return -1;
    mask_key(w, m);
    len = ws_encode(w->sbuf + w->slen, w->scap - w->slen, opcode, hdr, hlen, p, n, m);
    if (len < 0)
        return -2;
    w->slen += (size_t)len;
    return wsc_flush(w);
}

int wsc_read(struct wsc *w)
{
    int r;
    if (w->rlen >= w->rcap)
        return 0;
    r = net_read_nb(w->c, w->rbuf + w->rlen, w->rcap - w->rlen);
    if (r > 0)
        w->rlen += (size_t)r;
    return r;
}

/* Wait (bounded by end) until the connection can make progress. 0 = go on. */
static int wait_conn(struct wsc *w, int64_t end)
{
    struct pollfd p;
    int64_t left = end - now_ms();
    if (left <= 0)
        return -1;
    p.fd = net_conn_fd(w->c);
    p.events = net_wants_write(w->c) ? POLLOUT : POLLIN;
    p.revents = 0;
    return poll(&p, 1, (int)left) > 0 ? 0 : -1;
}

void wsc_send_close(struct wsc *w, const char *reason, int wait_reply)
{
    unsigned char pl[2 + 123];
    size_t rn = reason ? strlen(reason) : 0;
    int64_t end = now_ms() + WSC_CLOSE_MS;
    if (!w->c || !w->sbuf)
        return;
    if (rn > sizeof pl - 2)
        rn = sizeof pl - 2;
    pl[0] = 0x03; /* 1000: normal closure */
    pl[1] = 0xe8;
    if (rn)
        memcpy(pl + 2, reason, rn);
    if (wsc_send(w, WS_CLOSE, NULL, 0, pl, 2 + rn) == -2)
        return;
    while (w->slen > 0) { /* behind whatever is still queued */
        if (wsc_flush(w))
            return;
        if (w->slen && wait_conn(w, end))
            return;
    }
    if (!wait_reply || w->peer_closed)
        return;
    /* wait for the server's close reply, so that closing the TCP connection does not race
     * our frame; skip whatever the server still sends before it */
    for (;;) {
        size_t off = 0;
        int done = 0, r;
        for (;;) {
            int fin, op;
            unsigned char *p;
            size_t pn;
            int k = ws_decode(w->rbuf + off, w->rlen - off, w->max_msg, &fin, &op, &p, &pn);
            if (k <= 0) {
                done = k < 0;
                break;
            }
            off += (size_t)k;
            if (op == WS_CLOSE) {
                done = 1;
                break;
            }
        }
        memmove(w->rbuf, w->rbuf + off, w->rlen - off);
        w->rlen -= off;
        if (done || w->rlen == w->rcap)
            return;
        r = wsc_read(w);
        if (r < 0)
            return;
        if (r == 0 && wait_conn(w, end))
            return;
    }
}

void wsc_drop(struct wsc *w)
{
    if (w->c)
        net_close(w->c);
    w->c = NULL;
    w->rlen = w->slen = 0;
    w->peer_closed = 0;
}
