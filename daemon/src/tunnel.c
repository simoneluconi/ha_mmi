/* hamib: on-demand SSH tunnel over the HA integration. See tunnel.h. */
#include "tunnel.h"
#include "log.h"
#include "util.h"
#include "ws.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

/* Wire limits (docs/PROTOCOL.md, tunnel "Wire contract"): a mux message is op(1) +
 * channel(2) + at most TUNNEL_MAX_DATA (16384) data bytes, so one WebSocket message is at most
 * 16387 bytes. Both directions use the same limit (HA sends full 16384-byte DATA frames on bulk
 * uploads). */
#define T_CH 4
#define T_HDR 3
#define T_DATA TUNNEL_MAX_DATA          /* max data bytes per frame */
#define T_MSG (T_HDR + T_DATA)          /* max WebSocket message (payload) = 16387 */
#define T_WSHDR 14                      /* max WebSocket frame header (masked, 64-bit length) */
#define T_SBUF_HIGH (64 * 1024)         /* stop reading local sockets above this */
#define T_SBUF_CAP (T_SBUF_HIGH + 2 * (T_MSG + T_WSHDR) + 1024)
#define T_RBUF (2 * (T_MSG + T_WSHDR))
#define T_COUT (64 * 1024 + T_DATA)     /* per-channel buffer towards sshd */
#define T_NO_RX_MS 90000
#define T_CLOSE_MS 1000                 /* deliver our close frame: at most this long */

struct chan {
    int used;
    unsigned id;
    int fd;
    int hup;               /* poll reported POLLHUP/POLLERR while it could not be read */
    unsigned char *out;
    size_t olen;
};

struct tunnel {
    struct net *net;
    char host[256], port[8], path[256], token[128];
    int target_port, idle_s, ping_s;
    int state;
    struct tls_conn *c;
    int64_t *open_deadline;
    unsigned char rbuf[T_RBUF];
    size_t rlen;
    unsigned char msg[T_MSG];
    size_t mlen;
    int mop;
    int in_frag;
    int peer_closed;        /* HA sent a close frame: answer it, do not wait for a reply */
    char abort_reason[32];  /* close reason for an open aborted by tunnel_close */
    unsigned char *sbuf;
    size_t slen;
    struct chan ch[T_CH];
    int64_t last_traffic, last_rx, last_ping;
    uint32_t rng;
};

struct tunnel *tunnel_new(struct net *n, const struct tunnel_cfg *cfg)
{
    struct tunnel *t = calloc(1, sizeof *t);
    int i;
    if (!t)
        return NULL;
    t->net = n;
    scopy(t->host, sizeof t->host, cfg->host, (size_t)-1);
    scopy(t->port, sizeof t->port, cfg->port, (size_t)-1);
    scopy(t->path, sizeof t->path, cfg->path, (size_t)-1);
    scopy(t->token, sizeof t->token, cfg->token, (size_t)-1);
    t->target_port = cfg->target_port;
    t->idle_s = cfg->idle_s;
    t->ping_s = cfg->ping_s > 0 ? cfg->ping_s : 30;
    for (i = 0; i < T_CH; i++)
        t->ch[i].fd = -1;
    return t;
}

int tunnel_state(const struct tunnel *t)
{
    return t ? t->state : TUN_OFF;
}

const char *tunnel_state_name(const struct tunnel *t)
{
    static const char *const names[] = {"off", "connecting", "up"};
    return names[tunnel_state(t)];
}

/* xorshift32 for WebSocket masking keys (seeded from the TLS DRBG; masking only defeats
 * proxy cache poisoning, it is not a secrecy mechanism) */
static void mask_key(struct tunnel *t, unsigned char m[4])
{
    uint32_t x = t->rng;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    t->rng = x;
    memcpy(m, &x, 4);
}

static void chan_close(struct tunnel *t, struct chan *c)
{
    if (!c->used)
        return;
    if (c->fd >= 0)
        close(c->fd);
    free(c->out);
    LOGI("tunnel: channel %u closed", c->id);
    memset(c, 0, sizeof *c);
    c->fd = -1;
}

static int flush_ws(struct tunnel *t);

/* Wait (bounded by end) until the WebSocket connection can make progress. 0 = go on. */
static int wait_conn(struct tunnel *t, int64_t end)
{
    struct pollfd p;
    int64_t left = end - now_ms();
    if (left <= 0)
        return -1;
    p.fd = net_conn_fd(t->c);
    p.events = net_wants_write(t->c) ? POLLOUT : POLLIN;
    p.revents = 0;
    return poll(&p, 1, (int)left) > 0 ? 0 : -1;
}

/* Send our close frame: status 1000 + reason (HA turns its switch off on the reasons listed
 * in tunnel.h). It goes behind whatever is still queued, so the queue is flushed first; then,
 * unless HA closed first, wait for HA's close reply so that closing the TCP connection does
 * not race the frame. Everything together is bounded by T_CLOSE_MS. */
static void send_close(struct tunnel *t, const char *reason, int wait_reply)
{
    unsigned char pl[2 + 123], m[4];
    size_t rn = reason ? strlen(reason) : 0;
    int64_t end = now_ms() + T_CLOSE_MS;
    int n;
    if (!t->sbuf)
        return;
    if (rn > sizeof pl - 2)
        rn = sizeof pl - 2;
    pl[0] = 0x03; /* 1000: normal closure */
    pl[1] = 0xe8;
    if (rn)
        memcpy(pl + 2, reason, rn);
    mask_key(t, m);
    n = ws_encode(t->sbuf + t->slen, T_SBUF_CAP - t->slen, WS_CLOSE, NULL, 0, pl, 2 + rn, m);
    if (n < 0)
        return;
    t->slen += (size_t)n;
    while (t->slen > 0) {
        if (flush_ws(t))
            return;
        if (t->slen && wait_conn(t, end)) {
            LOGD("tunnel: close frame not delivered within %d ms", T_CLOSE_MS);
            return;
        }
    }
    if (!wait_reply)
        return;
    for (;;) {
        size_t off = 0;
        int done = 0, r;
        for (;;) { /* skip whatever HA still sent, up to its close frame */
            int fin, op;
            unsigned char *p;
            size_t pn;
            int k = ws_decode(t->rbuf + off, t->rlen - off, T_MSG, &fin, &op, &p, &pn);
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
        memmove(t->rbuf, t->rbuf + off, t->rlen - off);
        t->rlen -= off;
        if (done || t->rlen == sizeof t->rbuf)
            return;
        r = net_read_nb(t->c, t->rbuf + t->rlen, sizeof t->rbuf - t->rlen);
        if (r < 0)
            return;
        if (r > 0)
            t->rlen += (size_t)r;
        else if (wait_conn(t, end))
            return;
    }
}

void tunnel_close(struct tunnel *t, const char *why, const char *reason)
{
    int i;
    if (!t || t->state == TUN_OFF)
        return;
    if (t->state == TUN_CONNECTING && t->open_deadline) {
        *t->open_deadline = 0; /* abort the running open */
        t->state = TUN_OFF;
        scopy(t->abort_reason, sizeof t->abort_reason, reason, (size_t)-1);
        LOGI("tunnel: open aborted (%s)", why);
        return;
    }
    if (t->c) {
        send_close(t, t->peer_closed ? NULL : reason, !t->peer_closed);
        net_close(t->c);
        t->c = NULL;
    }
    for (i = 0; i < T_CH; i++)
        chan_close(t, &t->ch[i]);
    free(t->sbuf);
    t->sbuf = NULL;
    t->slen = t->rlen = t->mlen = 0;
    t->in_frag = 0;
    t->peer_closed = 0;
    t->state = TUN_OFF;
    if (reason && reason[0])
        LOGI("tunnel: closed (%s; reason \"%s\")", why, reason);
    else
        LOGI("tunnel: closed (%s)", why);
}

static int flush_ws(struct tunnel *t)
{
    while (t->slen > 0) {
        int w = net_write_nb(t->c, t->sbuf, t->slen);
        if (w == 0)
            return 0;
        if (w < 0)
            return -1;
        memmove(t->sbuf, t->sbuf + w, t->slen - (size_t)w);
        t->slen -= (size_t)w;
    }
    return 0;
}

static int ws_send(struct tunnel *t, int opcode, int op, unsigned id, const unsigned char *p, size_t n)
{
    unsigned char hdr[3], m[4];
    int len;
    if (!t->sbuf)
        return -1;
    hdr[0] = (unsigned char)op;
    hdr[1] = (unsigned char)(id >> 8);
    hdr[2] = (unsigned char)id;
    mask_key(t, m);
    len = ws_encode(t->sbuf + t->slen, T_SBUF_CAP - t->slen, opcode, hdr, op ? 3 : 0, p, n, m);
    if (len < 0) {
        LOGW("tunnel: send buffer full");
        return -1;
    }
    t->slen += (size_t)len;
    return flush_ws(t);
}

static int mux_send(struct tunnel *t, int op, unsigned id, const void *p, size_t n)
{
    return ws_send(t, WS_BIN, op, id, p, n);
}

static struct chan *find_chan(struct tunnel *t, unsigned id)
{
    int i;
    for (i = 0; i < T_CH; i++)
        if (t->ch[i].used && t->ch[i].id == id)
            return &t->ch[i];
    return NULL;
}

static int local_connect(int port)
{
    struct sockaddr_in sin;
    int fd = socket(AF_INET, SOCK_STREAM, 0), fl;
    if (fd < 0)
        return -1;
    memset(&sin, 0, sizeof sin);
    sin.sin_family = AF_INET;
    sin.sin_port = htons((unsigned short)port);
    sin.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(fd, (struct sockaddr *)&sin, sizeof sin) != 0) {
        close(fd);
        return -1;
    }
    fl = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, fl | O_NONBLOCK);
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    return fd;
}

static int chan_flush(struct chan *c)
{
    while (c->olen > 0) {
        ssize_t w = write(c->fd, c->out, c->olen);
        if (w < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
                return 0;
            return -1;
        }
        memmove(c->out, c->out + w, c->olen - (size_t)w);
        c->olen -= (size_t)w;
    }
    return 0;
}

static void on_mux(struct tunnel *t, const unsigned char *p, size_t n)
{
    unsigned id;
    struct chan *c;
    int i;
    if (n < 3)
        return;
    id = ((unsigned)p[1] << 8) | p[2];
    c = find_chan(t, id);
    switch (p[0]) {
    case MUX_OPEN:
        if (c) {
            mux_send(t, MUX_OPEN_FAIL, id, "channel in use", 14);
            return;
        }
        for (i = 0; i < T_CH && t->ch[i].used; i++)
            ;
        if (i == T_CH) {
            mux_send(t, MUX_OPEN_FAIL, id, "too many channels", 17);
            return;
        }
        c = &t->ch[i];
        c->fd = local_connect(t->target_port);
        c->out = c->fd >= 0 ? malloc(T_COUT) : NULL;
        if (c->fd < 0 || !c->out) {
            if (c->fd >= 0)
                close(c->fd);
            c->fd = -1;
            LOGW("tunnel: channel %u: cannot connect to 127.0.0.1:%d", id, t->target_port);
            mux_send(t, MUX_OPEN_FAIL, id, "connect failed", 14);
            return;
        }
        c->used = 1;
        c->id = id;
        c->olen = 0;
        t->last_traffic = now_ms();
        LOGI("tunnel: channel %u open -> 127.0.0.1:%d", id, t->target_port);
        mux_send(t, MUX_OPEN_OK, id, NULL, 0);
        return;
    case MUX_DATA:
        if (!c) {
            mux_send(t, MUX_CLOSE, id, NULL, 0);
            return;
        }
        if (c->olen + (n - 3) > T_COUT) {
            LOGW("tunnel: channel %u overflow", id);
            mux_send(t, MUX_CLOSE, id, NULL, 0);
            chan_close(t, c);
            return;
        }
        memcpy(c->out + c->olen, p + 3, n - 3);
        c->olen += n - 3;
        t->last_traffic = now_ms();
        if (chan_flush(c)) {
            mux_send(t, MUX_CLOSE, id, NULL, 0);
            chan_close(t, c);
        }
        return;
    case MUX_CLOSE:
        if (c)
            chan_close(t, c);
        return;
    default:
        return;
    }
}

static int backpressured(const struct tunnel *t)
{
    int i;
    for (i = 0; i < T_CH; i++)
        if (t->ch[i].used && t->ch[i].olen > T_COUT - T_DATA)
            return 1;
    return 0;
}

/* Parse complete frames in rbuf. -1 = close the tunnel. */
static int parse_frames(struct tunnel *t)
{
    size_t off = 0;
    int rc = 0;
    while (off < t->rlen && !backpressured(t)) {
        int fin, op;
        unsigned char *pl;
        size_t pn;
        int k = ws_decode(t->rbuf + off, t->rlen - off, T_MSG, &fin, &op, &pl, &pn);
        if (k == 0)
            break;
        if (k < 0) {
            LOGW("tunnel: WebSocket protocol error (bad frame or larger than %d bytes)", T_MSG);
            rc = -1;
            break;
        }
        off += (size_t)k;
        t->last_rx = now_ms();
        if (op == WS_PING) {
            ws_send(t, WS_PONG, 0, 0, pl, pn);
        } else if (op == WS_PONG) {
            /* last_rx updated */
        } else if (op == WS_CLOSE) {
            char why[64] = "";
            if (pn > 2) {
                scopy(why, sizeof why, (const char *)pl + 2, pn - 2);
                sanitize(why);
            }
            LOGI("tunnel: server closed the WebSocket (%u %s)",
                 pn >= 2 ? ((unsigned)pl[0] << 8) | pl[1] : 1005u, why);
            t->peer_closed = 1;
            rc = -1;
            break;
        } else if (op == WS_BIN || op == WS_TEXT || op == WS_CONT) {
            if (op != WS_CONT) {
                t->mop = op;
                t->mlen = 0;
                t->in_frag = 1;
            } else if (!t->in_frag) {
                rc = -1;
                break;
            }
            if (t->mlen + pn > sizeof t->msg) {
                LOGW("tunnel: message larger than %d bytes", T_MSG);
                rc = -1;
                break;
            }
            memcpy(t->msg + t->mlen, pl, pn);
            t->mlen += pn;
            if (fin) {
                t->in_frag = 0;
                if (t->mop == WS_BIN)
                    on_mux(t, t->msg, t->mlen);
                t->mlen = 0;
            }
        }
        if (t->state != TUN_UP)
            return -1;
    }
    if (off) {
        memmove(t->rbuf, t->rbuf + off, t->rlen - off);
        t->rlen -= off;
    }
    return rc;
}

static int read_ws(struct tunnel *t)
{
    int rounds;
    for (rounds = 0; rounds < 8; rounds++) {
        int r;
        if (parse_frames(t))
            return -1;
        if (backpressured(t) || t->rlen == sizeof t->rbuf)
            return 0;
        r = net_read_nb(t->c, t->rbuf + t->rlen, sizeof t->rbuf - t->rlen);
        if (r == 0)
            return 0;
        if (r < 0) {
            LOGI("tunnel: WebSocket connection %s", r == -1 ? "closed by server" : "error");
            return -1;
        }
        t->rlen += (size_t)r;
    }
    return parse_frames(t);
}

int tunnel_open(struct tunnel *t, int64_t *deadline, char *err, size_t errsz)
{
    char key[32], accept[64], req[1024], resp[4096], hostport[300];
    unsigned char nonce[16];
    struct tls_conn *c = NULL;
    size_t got = 0;
    char *hdr_end = NULL, *p;
    int rc, n, i;

    if (t->state == TUN_UP)
        return 0;
    t->state = TUN_CONNECTING;
    t->open_deadline = deadline;
    t->abort_reason[0] = 0;
    rc = net_open(t->net, deadline, &c);
    if (rc) {
        snprintf(err, errsz, "%s", net_error(t->net));
        goto fail;
    }
    if (net_random(t->net, nonce, sizeof nonce) ||
        net_random(t->net, (unsigned char *)&t->rng, sizeof t->rng)) {
        snprintf(err, errsz, "RNG failure");
        goto fail;
    }
    t->rng |= 1;
    b64_encode(nonce, sizeof nonce, key, sizeof key);
    if (strcmp(t->port, "443") == 0)
        snprintf(hostport, sizeof hostport, "%s", t->host);
    else
        snprintf(hostport, sizeof hostport, "%s:%s", t->host, t->port);
    n = snprintf(req, sizeof req,
                 "GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: hamib/" HAMIB_VERSION "\r\n"
                 "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                 "Sec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\n\r\n",
                 t->path, hostport, key, t->token);
    if (n < 0 || (size_t)n >= sizeof req || net_write_all(c, req, (size_t)n, deadline)) {
        snprintf(err, errsz, "upgrade request failed: %s", net_error(t->net));
        goto fail;
    }
    while (!hdr_end) {
        int k;
        if (got + 1 >= sizeof resp) {
            snprintf(err, errsz, "upgrade response too large");
            goto fail;
        }
        k = net_read_some(c, resp + got, sizeof resp - got - 1, deadline);
        if (k <= 0) {
            snprintf(err, errsz, "upgrade: %s", k == 0 ? "connection closed" : net_error(t->net));
            goto fail;
        }
        got += (size_t)k;
        resp[got] = 0;
        hdr_end = strstr(resp, "\r\n\r\n");
    }
    if (strncmp(resp, "HTTP/1.1 101", 12) != 0) {
        int st = atoi(resp + 9);
        snprintf(err, errsz, "upgrade refused: HTTP %d", st);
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
    if (t->state != TUN_CONNECTING) { /* aborted meanwhile (ignition off) */
        /* HA has the WebSocket up already: tell it why it goes away */
        unsigned char f[2 + 4 + 2 + sizeof t->abort_reason], pl[2 + sizeof t->abort_reason], m[4];
        size_t rn = strlen(t->abort_reason);
        int64_t dl = now_ms() + T_CLOSE_MS;
        pl[0] = 0x03;
        pl[1] = 0xe8;
        memcpy(pl + 2, t->abort_reason, rn);
        mask_key(t, m);
        n = ws_encode(f, sizeof f, WS_CLOSE, NULL, 0, pl, 2 + rn, m);
        if (n > 0)
            net_write_all(c, f, (size_t)n, &dl);
        snprintf(err, errsz, "aborted");
        goto fail;
    }
    t->sbuf = malloc(T_SBUF_CAP);
    if (!t->sbuf) {
        snprintf(err, errsz, "out of memory");
        goto fail;
    }
    t->c = c;
    t->slen = 0;
    t->rlen = got - (size_t)(hdr_end + 4 - resp);
    memcpy(t->rbuf, hdr_end + 4, t->rlen);
    t->state = TUN_UP;
    t->open_deadline = NULL;
    t->last_traffic = t->last_rx = t->last_ping = now_ms();
    for (i = 0; i < T_CH; i++)
        t->ch[i].fd = -1;
    LOGI("tunnel: up (wss://%s%s)", hostport, t->path);
    if (read_ws(t))
        tunnel_close(t, "error after upgrade", TUN_CLOSE_ERROR);
    return t->state == TUN_UP ? 0 : -1;
fail:
    if (c)
        net_close(c);
    t->state = TUN_OFF;
    t->open_deadline = NULL;
    LOGW("tunnel: open failed: %s", err);
    return -1;
}

int tunnel_pollfds(struct tunnel *t, struct pollfd *p, int max)
{
    int n = 0, i;
    if (!t || t->state != TUN_UP || max < 1 + T_CH)
        return 0;
    p[n].fd = net_conn_fd(t->c);
    p[n].events = (short)((backpressured(t) ? 0 : POLLIN) | (t->slen && net_wants_write(t->c) ? POLLOUT : 0));
    if (t->slen && !net_wants_write(t->c))
        p[n].events |= POLLIN; /* TLS wants to read before it can write */
    p[n].revents = 0;
    n++;
    for (i = 0; i < T_CH; i++) {
        struct chan *c = &t->ch[i];
        if (!c->used)
            continue;
        /* Above high water a channel is not read. poll() reports POLLHUP/POLLERR whatever
         * the events, so a hung-up channel (or one with nothing to write) stays out of the
         * set until the buffer drains; else poll() returns at once, forever (busy loop). */
        if (t->slen >= T_SBUF_HIGH && (c->hup || !c->olen))
            continue;
        p[n].fd = c->fd;
        p[n].events = (short)((t->slen < T_SBUF_HIGH ? POLLIN : 0) | (c->olen ? POLLOUT : 0));
        p[n].revents = 0;
        n++;
    }
    return n;
}

int tunnel_timeout_ms(const struct tunnel *t)
{
    int64_t now = now_ms(), next;
    if (!t || t->state != TUN_UP)
        return -1;
    next = t->last_ping + (int64_t)t->ping_s * 1000;
    if (t->last_traffic + (int64_t)t->idle_s * 1000 < next)
        next = t->last_traffic + (int64_t)t->idle_s * 1000;
    return next <= now ? 0 : (int)(next - now);
}

void tunnel_service(struct tunnel *t, const struct pollfd *p, int np)
{
    int64_t now = now_ms();
    int i, k;
    if (!t || t->state != TUN_UP)
        return;

    /* WebSocket side: read whenever not backpressured (mbedTLS may hold decrypted bytes) */
    if (read_ws(t) || t->state != TUN_UP) {
        tunnel_close(t, "websocket closed", TUN_CLOSE_ERROR); /* (no reason if HA closed) */
        return;
    }
    if (flush_ws(t)) {
        tunnel_close(t, "websocket write error", TUN_CLOSE_ERROR);
        return;
    }

    /* local channels */
    for (k = 1; k < np; k++) {
        struct chan *c = NULL;
        for (i = 0; i < T_CH; i++)
            if (t->ch[i].used && t->ch[i].fd == p[k].fd)
                c = &t->ch[i];
        if (!c)
            continue;
        if ((p[k].revents & POLLOUT) && chan_flush(c)) {
            mux_send(t, MUX_CLOSE, c->id, NULL, 0);
            chan_close(t, c);
            continue;
        }
        if ((p[k].revents & (POLLHUP | POLLERR | POLLNVAL)) && t->slen >= T_SBUF_HIGH) {
            /* cannot read it now (and so not see its EOF/error): park it until the WebSocket
             * send buffer drains (tunnel_pollfds leaves it out); the data still queued in
             * the socket is read and the channel closed then */
            if (!c->hup)
                LOGD("tunnel: channel %u hung up while the send buffer is full", c->id);
            c->hup = 1;
            continue;
        }
        if ((p[k].revents & (POLLIN | POLLHUP | POLLERR | POLLNVAL)) && t->slen < T_SBUF_HIGH) {
            unsigned char buf[T_DATA];
            ssize_t r = read(c->fd, buf, sizeof buf);
            if (r > 0) {
                t->last_traffic = now;
                if (mux_send(t, MUX_DATA, c->id, buf, (size_t)r)) {
                    tunnel_close(t, "websocket write error", TUN_CLOSE_ERROR);
                    return;
                }
            } else if (r == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
                mux_send(t, MUX_CLOSE, c->id, NULL, 0);
                chan_close(t, c);
            }
        }
    }

    /* timers */
    if (now - t->last_traffic >= (int64_t)t->idle_s * 1000) {
        tunnel_close(t, "idle timeout", TUN_CLOSE_IDLE);
        return;
    }
    if (now - t->last_rx >= T_NO_RX_MS) {
        tunnel_close(t, "server not responding", TUN_CLOSE_NO_RESPONSE);
        return;
    }
    if (now - t->last_ping >= (int64_t)t->ping_s * 1000) {
        t->last_ping = now;
        if (ws_send(t, WS_PING, 0, 0, (const unsigned char *)"hamib", 5)) {
            tunnel_close(t, "websocket write error", TUN_CLOSE_ERROR);
            return;
        }
    }
}
