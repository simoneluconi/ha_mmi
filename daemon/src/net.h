/*
 * hamib: TLS client connections over mbedTLS with hard deadlines.
 *
 * Connect and handshake are non-blocking and bounded by a monotonic deadline that the
 * caller may shorten while waiting (the "pump" callback services the DSI stream during
 * network waits and can pull the deadline in on ignition-off). DNS uses an own UDP client
 * (see dns.h) bounded by the same deadline; the last good address is cached for dns_ttl_s and
 * reused when DNS fails. Single-threaded.
 */
#ifndef HAMIB_NET_H
#define HAMIB_NET_H

#include <stddef.h>
#include <stdint.h>
#include "http.h"

enum {
    NET_OK = 0,
    NET_ERR_DNS = -1,
    NET_ERR_CONNECT = -2,
    NET_ERR_TLS = -3,      /* handshake failed, including certificate verification */
    NET_ERR_PIN = -4,      /* chain verified but no SPKI pin matched */
    NET_ERR_TIMEOUT = -5,
    NET_ERR_IO = -6,
    NET_ERR_HTTP = -7      /* malformed or oversized response */
};

struct net_opts {
    const char *host;
    const char *port;
    const char *server_ip;     /* "" = use DNS */
    const char *ca_pem;        /* PEM bundle, NUL-terminated */
    size_t ca_len;             /* including the NUL */
    const unsigned char (*pins)[32];
    int npins;
    int dns_ttl_s;
    const char *dns_server;    /* "" = confstr(_CS_RESOLVE) / resolv.conf / 127.0.0.1 */
};

struct net;
struct tls_conn;
typedef void (*net_pump_fn)(void *ctx);

int net_new(struct net **out, const struct net_opts *o, char *err, size_t errsz);
void net_free(struct net *n);
/* While waiting on the network, also poll *fd for input and call fn(ctx) when readable. */
void net_set_pump(struct net *n, const int *fd, net_pump_fn fn, void *ctx);
const char *net_error(const struct net *n);
void net_forget_addr(struct net *n);
/* Async-signal-safe: make every network wait fail immediately (used on SIGTERM). */
void net_abort(void);
/* Random bytes from the TLS DRBG. 0 on success. */
int net_random(struct net *n, unsigned char *buf, size_t len);

/* One-shot: connect, handshake, send head+body, read the whole response, close. */
int net_exchange(struct net *n, const char *head, size_t hlen, const char *body, size_t blen,
                 int64_t *deadline, char *resp, size_t rsz, struct http_resp *r);
/* One request on a reusable connection (HTTP/1.1 keep-alive). *conn may hold a kept
 * connection: it is checked first, and if it fails before any response byte the request is
 * retried once on a new connection. On return *conn is the still-open connection when
 * keepalive is set and the server did not close it, else NULL. */
int net_request(struct net *n, struct tls_conn **conn, int keepalive, const char *head, size_t hlen,
                const char *body, size_t blen, int64_t *deadline, char *resp, size_t rsz,
                struct http_resp *r);

/* Persistent connections (used by the tunnel). */
int net_open(struct net *n, int64_t *deadline, struct tls_conn **out);
void net_close(struct tls_conn *c);               /* best-effort close_notify, never waits */
int net_conn_fd(const struct tls_conn *c);
/* Deadline-bounded blocking helpers. write: 0 or NET_ERR_*. read: >0 bytes, 0 EOF, <0 NET_ERR_*. */
int net_write_all(struct tls_conn *c, const void *buf, size_t len, int64_t *deadline);
int net_read_some(struct tls_conn *c, void *buf, size_t len, int64_t *deadline);
/* Non-blocking. write: bytes accepted (>0), 0 = would block, <0 error.
 * read: >0 bytes, 0 = would block, -1 = EOF, -2 = error. */
int net_write_nb(struct tls_conn *c, const void *buf, size_t len);
int net_read_nb(struct tls_conn *c, void *buf, size_t len);
/* Did the last non-blocking call stop on WANT_WRITE (poll for POLLOUT)? */
int net_wants_write(const struct tls_conn *c);

#endif
