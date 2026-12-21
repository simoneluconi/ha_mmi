/* hamib: TLS client connections over mbedTLS with hard deadlines. See net.h. */
#define MBEDTLS_ALLOW_PRIVATE_ACCESS /* x509_crt.pk_raw for SPKI pinning */
#include "net.h"
#include "dns.h"
#include "log.h"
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
#include <sys/types.h>
#include <unistd.h>

#include "mbedtls/ctr_drbg.h"
#include "mbedtls/entropy.h"
#include "mbedtls/error.h"
#include "mbedtls/sha256.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"
#include "psa/crypto.h"

/* The clock on the unit reads 1970: certificate dates must not be checked (README, Security). */
#if defined(MBEDTLS_HAVE_TIME_DATE)
#error "MBEDTLS_HAVE_TIME_DATE is defined: wrong mbedTLS config in use (see hamib_mbedtls_config.h)"
#endif
#if defined(MBEDTLS_SSL_SRV_C) || defined(MBEDTLS_KEY_EXCHANGE_RSA_ENABLED)
#error "unexpected mbedTLS features: is the default config being used?"
#endif

#define BIO_CONN_RESET (-0x0050) /* same value as MBEDTLS_ERR_NET_CONN_RESET */

struct net {
    char host[256];
    char port[8];
    char server_ip[64];
    int dns_ttl_s;
    unsigned char pins[4][32];
    int npins;

    mbedtls_entropy_context entropy;
    mbedtls_ctr_drbg_context drbg;
    mbedtls_x509_crt ca;
    mbedtls_ssl_config conf;

    int pin_ok;                /* set by the verify callback during a handshake */
    char err[320];

    const int *pump_fd;
    net_pump_fn pump;
    void *pump_ctx;

    struct sockaddr_storage addr;
    socklen_t addrlen;
    int addr_ok;
    int64_t addr_time;
    char dns_server[128];      /* override list ("" = confstr / resolv.conf / 127.0.0.1) */
    int dns_logged;
};

struct tls_conn {
    struct net *n;
    int fd;
    mbedtls_ssl_context ssl;
    size_t pend_len;           /* length of a write that returned WANT_WRITE (must be repeated) */
    int want_write;
};

static volatile sig_atomic_t g_abort;

void net_abort(void)
{
    g_abort = 1;
}

static void set_err(struct net *n, const char *what, int ret)
{
    char e[120] = "";
    if (ret)
        mbedtls_strerror(ret, e, sizeof e);
    snprintf(n->err, sizeof n->err, "%s%s%s", what, ret ? ": " : "", e);
}

const char *net_error(const struct net *n)
{
    return n->err;
}

void net_forget_addr(struct net *n)
{
    /* expire the cache (resolve again next time) but keep the address as a stale fallback */
    n->addr_time = now_ms() - (int64_t)n->dns_ttl_s * 1000 - 1;
}

void net_set_pump(struct net *n, const int *fd, net_pump_fn fn, void *ctx)
{
    n->pump_fd = fd;
    n->pump = fn;
    n->pump_ctx = ctx;
}

int net_random(struct net *n, unsigned char *buf, size_t len)
{
    return mbedtls_ctr_drbg_random(&n->drbg, buf, len) ? -1 : 0;
}

/* Wait until fd is ready for events, servicing the pump fd meanwhile. 0 ready, -1 timeout. */
static int wait_fd(struct net *n, int fd, short events, int64_t *deadline)
{
    for (;;) {
        struct pollfd p[2];
        int np = 1, rc;
        int64_t left = *deadline - now_ms();
        if (left <= 0 || g_abort) {
            LOGD("wait_fd: giving up (left %lld ms, abort %d)", (long long)left, (int)g_abort);
            return -1;
        }
        if (left > 1000)
            left = 1000;
        p[0].fd = fd;
        p[0].events = events;
        p[0].revents = 0;
        if (n->pump && n->pump_fd && *n->pump_fd >= 0) {
            p[1].fd = *n->pump_fd;
            p[1].events = POLLIN;
            p[1].revents = 0;
            np = 2;
        }
        rc = poll(p, (nfds_t)np, (int)left);
        if (rc < 0) {
            if (errno == EINTR)
                continue;
            LOGW("poll failed: %s", strerror(errno));
            return -1;
        }
        if (np == 2 && p[1].revents)
            n->pump(n->pump_ctx); /* may shorten *deadline */
        if (p[0].revents)
            return 0;
    }
}

/* ---------------- DNS ----------------
 * Own UDP A-record client: the static QNX libsocket resolver does not see the unit's
 * nameserver (confstr(_CS_RESOLVE), no /etc/resolv.conf). 2 s per try, 3 tries per server,
 * always bounded by the caller's deadline. Result cached for dns_ttl_s; a stale address is
 * reused when DNS fails. */

/* one query to one server. 0 = address, 1 = negative answer, -1 = no answer in time */
static int dns_query(struct net *n, const struct sockaddr_in *srv, int64_t *deadline,
                     struct in_addr *out)
{
    unsigned char q[300], r[1500];
    unsigned short idr;
    int fd, len, fl, rc = -1;
    int64_t end = now_ms() + 2000;
    if (net_random(n, (unsigned char *)&idr, sizeof idr))
        idr = (unsigned short)now_ms();
    len = dns_build_query(q, sizeof q, idr, n->host);
    if (len < 0)
        return 1;
    fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0)
        return -1;
    fl = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, fl | O_NONBLOCK);
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    if (connect(fd, (const struct sockaddr *)srv, sizeof *srv) != 0 || send(fd, q, (size_t)len, 0) != len) {
        close(fd);
        return -1;
    }
    for (;;) {
        int64_t slice = *deadline < end ? *deadline : end; /* *deadline may be pulled in */
        ssize_t k;
        if (now_ms() >= slice)
            break;
        if (slice > now_ms() + 200)
            slice = now_ms() + 200;
        if (wait_fd(n, fd, POLLIN, &slice))
            continue;
        k = recv(fd, r, sizeof r, 0);
        if (k <= 0)
            continue; /* ICMP port unreachable etc.: wait for the try to end */
        rc = dns_parse_answer(r, (size_t)k, idr, out, NULL);
        if (rc >= 0)
            break;
    }
    close(fd);
    return rc;
}

static void set_addr(struct net *n, struct in_addr a)
{
    struct sockaddr_in *sin = (struct sockaddr_in *)&n->addr;
    memset(&n->addr, 0, sizeof n->addr);
    sin->sin_family = AF_INET;
    sin->sin_port = htons((unsigned short)atoi(n->port));
    sin->sin_addr = a;
    n->addrlen = sizeof *sin;
}

static int resolve(struct net *n, int64_t *deadline)
{
    struct sockaddr_in srv[DNS_MAX_SERVERS];
    struct in_addr a;
    int ns, attempt, i, negative = 0;
    if (n->server_ip[0]) {
        if (inet_pton(AF_INET, n->server_ip, &a) != 1) {
            snprintf(n->err, sizeof n->err, "bad server_ip %s", n->server_ip);
            return NET_ERR_DNS;
        }
        set_addr(n, a);
        return NET_OK;
    }
    if (n->addr_ok && now_ms() - n->addr_time < (int64_t)n->dns_ttl_s * 1000)
        return NET_OK;
    if (inet_pton(AF_INET, n->host, &a) == 1 || dns_hosts_lookup("/etc/hosts", n->host, &a) == 0) {
        set_addr(n, a);
        n->addr_ok = 1;
        n->addr_time = now_ms();
        return NET_OK;
    }
    ns = n->dns_server[0] ? dns_parse_servers(n->dns_server, srv, DNS_MAX_SERVERS)
                          : dns_system_servers(srv, DNS_MAX_SERVERS);
    if (!n->dns_logged++) {
        char list[128] = "";
        for (i = 0; i < ns; i++) {
            char ip[INET_ADDRSTRLEN];
            inet_ntop(AF_INET, &srv[i].sin_addr, ip, sizeof ip);
            snprintf(list + strlen(list), sizeof list - strlen(list), "%s%s:%u", i ? " " : "", ip,
                     ntohs(srv[i].sin_port));
        }
        LOGI("DNS servers: %s", list);
    }
    for (attempt = 0; attempt < 3 && !negative; attempt++) {
        for (i = 0; i < ns; i++) {
            int r;
            if (now_ms() >= *deadline)
                goto fail;
            r = dns_query(n, &srv[i], deadline, &a);
            if (r == 0) {
                set_addr(n, a);
                n->addr_ok = 1;
                n->addr_time = now_ms();
                return NET_OK;
            }
            if (r == 1) {
                negative = 1;
                break;
            }
        }
    }
fail:
    if (n->addr_ok) {
        LOGW("DNS lookup of %s failed, using the cached address", n->host);
        n->addr_time = now_ms(); /* do not hammer DNS: retry after dns_ttl_s */
        return NET_OK;
    }
    snprintf(n->err, sizeof n->err, "DNS lookup of %.200s %s", n->host,
             negative ? "failed (no such host)" : "failed (no answer)");
    return now_ms() >= *deadline ? NET_ERR_TIMEOUT : NET_ERR_DNS;
}

/* ---------------- TLS plumbing ---------------- */

static int bio_send(void *ctx, const unsigned char *buf, size_t len)
{
    struct tls_conn *c = ctx;
    ssize_t r = send(c->fd, buf, len, 0);
    if (r < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
            return MBEDTLS_ERR_SSL_WANT_WRITE;
        return BIO_CONN_RESET;
    }
    return (int)r;
}

static int bio_recv(void *ctx, unsigned char *buf, size_t len)
{
    struct tls_conn *c = ctx;
    ssize_t r = recv(c->fd, buf, len, 0);
    if (r < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
            return MBEDTLS_ERR_SSL_WANT_READ;
        return BIO_CONN_RESET;
    }
    return (int)r;
}

static int verify_cb(void *ctx, mbedtls_x509_crt *crt, int depth, uint32_t *flags)
{
    struct net *n = ctx;
    unsigned char h[32];
    int i;
    (void)depth;
    (void)flags;
    if (!n->npins)
        return 0;
    if (mbedtls_sha256(crt->pk_raw.p, crt->pk_raw.len, h, 0) != 0)
        return 0;
    for (i = 0; i < n->npins; i++)
        if (memcmp(h, n->pins[i], 32) == 0)
            n->pin_ok = 1;
    return 0;
}

static int tls_wait(struct tls_conn *c, int ret, int64_t *deadline)
{
    if (ret == MBEDTLS_ERR_SSL_WANT_READ)
        return wait_fd(c->n, c->fd, POLLIN, deadline);
    if (ret == MBEDTLS_ERR_SSL_WANT_WRITE)
        return wait_fd(c->n, c->fd, POLLOUT, deadline);
    return 1; /* not a retry code */
}

static int do_connect(struct net *n, struct tls_conn *c, int64_t *deadline)
{
    int fl, soerr = 0;
    socklen_t sl = sizeof soerr;
    c->fd = socket(n->addr.ss_family, SOCK_STREAM, 0);
    if (c->fd < 0) {
        snprintf(n->err, sizeof n->err, "socket: %s", strerror(errno));
        return NET_ERR_CONNECT;
    }
    fl = fcntl(c->fd, F_GETFL, 0);
    fcntl(c->fd, F_SETFL, fl | O_NONBLOCK);
    fcntl(c->fd, F_SETFD, FD_CLOEXEC);
    if (connect(c->fd, (struct sockaddr *)&n->addr, n->addrlen) == 0)
        return NET_OK;
    if (errno != EINPROGRESS && errno != EINTR) {
        snprintf(n->err, sizeof n->err, "connect: %s", strerror(errno));
        return NET_ERR_CONNECT;
    }
    if (wait_fd(n, c->fd, POLLOUT, deadline)) {
        snprintf(n->err, sizeof n->err, "connect timed out");
        return NET_ERR_TIMEOUT;
    }
    if (getsockopt(c->fd, SOL_SOCKET, SO_ERROR, &soerr, &sl) != 0 || soerr != 0) {
        snprintf(n->err, sizeof n->err, "connect: %s", strerror(soerr ? soerr : errno));
        return NET_ERR_CONNECT;
    }
    return NET_OK;
}

static void conn_teardown(struct tls_conn *c)
{
    mbedtls_ssl_close_notify(&c->ssl); /* one best-effort attempt, never wait */
    mbedtls_ssl_free(&c->ssl);
    if (c->fd >= 0)
        close(c->fd);
    c->fd = -1;
}

int net_open(struct net *n, int64_t *deadline, struct tls_conn **out)
{
    struct tls_conn *c = calloc(1, sizeof *c);
    int ret, rc;
    *out = NULL;
    if (!c) {
        snprintf(n->err, sizeof n->err, "out of memory");
        return NET_ERR_IO;
    }
    c->n = n;
    c->fd = -1;
    n->err[0] = 0;
    n->pin_ok = 0;
    mbedtls_ssl_init(&c->ssl);
    rc = resolve(n, deadline);
    if (rc)
        goto fail;
    rc = do_connect(n, c, deadline);
    if (rc) {
        net_forget_addr(n);
        goto fail;
    }
    if ((ret = mbedtls_ssl_setup(&c->ssl, &n->conf)) != 0 ||
        (ret = mbedtls_ssl_set_hostname(&c->ssl, n->host)) != 0) {
        set_err(n, "ssl setup", ret);
        rc = NET_ERR_TLS;
        goto fail;
    }
    mbedtls_ssl_set_bio(&c->ssl, c, bio_send, bio_recv, NULL);
    while ((ret = mbedtls_ssl_handshake(&c->ssl)) != 0) {
        int w = tls_wait(c, ret, deadline);
        if (w == 0)
            continue;
        if (w < 0) {
            snprintf(n->err, sizeof n->err, "TLS handshake timed out");
            rc = NET_ERR_TIMEOUT;
        } else {
            uint32_t vr = mbedtls_ssl_get_verify_result(&c->ssl);
            if (vr != 0 && vr != (uint32_t)-1) {
                char info[200];
                mbedtls_x509_crt_verify_info(info, sizeof info, "", vr);
                sanitize(info);
                snprintf(n->err, sizeof n->err, "certificate rejected: %s", trim(info));
                rc = NET_ERR_TLS;
            } else if (ret == MBEDTLS_ERR_SSL_CONN_EOF || ret == BIO_CONN_RESET) {
                set_err(n, "connection closed during the TLS handshake", 0);
                rc = NET_ERR_IO; /* a network problem, not a TLS one */
            } else {
                set_err(n, "TLS handshake", ret);
                rc = NET_ERR_TLS;
            }
        }
        goto fail;
    }
    if (n->npins && !n->pin_ok) {
        snprintf(n->err, sizeof n->err, "no SPKI pin matched the server chain");
        rc = NET_ERR_PIN;
        goto fail;
    }
    LOGD("TLS ok: %s %s", mbedtls_ssl_get_version(&c->ssl), mbedtls_ssl_get_ciphersuite(&c->ssl));
    *out = c;
    return NET_OK;
fail:
    conn_teardown(c);
    free(c);
    return rc;
}

void net_close(struct tls_conn *c)
{
    if (!c)
        return;
    conn_teardown(c);
    free(c);
}

int net_conn_fd(const struct tls_conn *c)
{
    return c->fd;
}

int net_wants_write(const struct tls_conn *c)
{
    return c->want_write;
}

int net_write_nb(struct tls_conn *c, const void *buf, size_t len)
{
    int ret;
    if (c->pend_len) {
        if (len < c->pend_len)
            return -1;
        len = c->pend_len; /* mbedTLS: repeat the call that returned WANT_WRITE */
    }
    ret = mbedtls_ssl_write(&c->ssl, buf, len);
    if (ret > 0) {
        c->pend_len = 0;
        c->want_write = 0;
        return ret;
    }
    if (ret == MBEDTLS_ERR_SSL_WANT_WRITE || ret == MBEDTLS_ERR_SSL_WANT_READ) {
        c->pend_len = len;
        c->want_write = ret == MBEDTLS_ERR_SSL_WANT_WRITE;
        return 0;
    }
    set_err(c->n, "send", ret);
    return -1;
}

int net_read_nb(struct tls_conn *c, void *buf, size_t len)
{
    for (;;) {
        int ret = mbedtls_ssl_read(&c->ssl, buf, len);
        if (ret > 0)
            return ret;
        if (ret == 0 || ret == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY || ret == BIO_CONN_RESET)
            return -1;
        if (ret == MBEDTLS_ERR_SSL_RECEIVED_NEW_SESSION_TICKET)
            continue;
        if (ret == MBEDTLS_ERR_SSL_WANT_READ || ret == MBEDTLS_ERR_SSL_WANT_WRITE) {
            c->want_write = ret == MBEDTLS_ERR_SSL_WANT_WRITE;
            return 0;
        }
        set_err(c->n, "receive", ret);
        return -2;
    }
}

int net_write_all(struct tls_conn *c, const void *buf, size_t len, int64_t *deadline)
{
    size_t off = 0;
    while (off < len) {
        int r = net_write_nb(c, (const unsigned char *)buf + off, len - off);
        if (r > 0) {
            off += (size_t)r;
            continue;
        }
        if (r < 0)
            return NET_ERR_IO;
        if (wait_fd(c->n, c->fd, c->want_write ? POLLOUT : POLLIN, deadline)) {
            snprintf(c->n->err, sizeof c->n->err, "send timed out");
            return NET_ERR_TIMEOUT;
        }
    }
    return NET_OK;
}

int net_read_some(struct tls_conn *c, void *buf, size_t len, int64_t *deadline)
{
    for (;;) {
        int r = net_read_nb(c, buf, len);
        if (r > 0)
            return r;
        if (r == -1)
            return 0;
        if (r < 0)
            return NET_ERR_IO;
        if (wait_fd(c->n, c->fd, c->want_write ? POLLOUT : POLLIN, deadline)) {
            snprintf(c->n->err, sizeof c->n->err, "response timed out");
            return NET_ERR_TIMEOUT;
        }
    }
}

/* Is an idle kept-alive connection still usable? Consumes post-handshake records (TLS 1.3
 * NewSessionTicket); anything else readable (EOF, close_notify, stray data) means "dead". */
static int conn_usable(struct tls_conn *c)
{
    struct pollfd p;
    unsigned char scratch[64];
    p.fd = c->fd;
    p.events = POLLIN;
    p.revents = 0;
    if (poll(&p, 1, 0) <= 0)
        return 1;
    if (p.revents & (POLLERR | POLLHUP | POLLNVAL))
        return 0;
    return net_read_nb(c, scratch, sizeof scratch) == 0;
}

/* one attempt on an open connection; *got = response bytes received */
static int request_once(struct tls_conn *c, const char *head, size_t hlen, const char *body,
                        size_t blen, int64_t *deadline, char *resp, size_t rsz, struct http_resp *r,
                        size_t *got)
{
    struct net *n = c->n;
    int rc;
    *got = 0;
    if ((rc = net_write_all(c, head, hlen, deadline)) != NET_OK ||
        (rc = net_write_all(c, body, blen, deadline)) != NET_OK)
        return rc;
    for (;;) {
        int k, eof = 0, pr;
        if (*got + 1 >= rsz) {
            snprintf(n->err, sizeof n->err, "response larger than %lu bytes", (unsigned long)rsz);
            return NET_ERR_HTTP;
        }
        k = net_read_some(c, resp + *got, rsz - *got - 1, deadline);
        if (k < 0)
            return k;
        if (k == 0)
            eof = 1;
        *got += (size_t)k;
        resp[*got] = 0;
        pr = http_parse(resp, *got, eof, r);
        if (pr == 1) {
            if (eof)
                r->conn_close = 1;
            resp[r->body_off + r->body_len] = 0;
            return NET_OK;
        }
        if (pr < 0 || eof) {
            snprintf(n->err, sizeof n->err, *got ? "malformed HTTP response" : "connection closed without a response");
            return *got ? NET_ERR_HTTP : NET_ERR_IO;
        }
    }
}

int net_request(struct net *n, struct tls_conn **conn, int keepalive, const char *head, size_t hlen,
                const char *body, size_t blen, int64_t *deadline, char *resp, size_t rsz,
                struct http_resp *r)
{
    int attempt, rc = NET_ERR_IO;
    if (*conn && !conn_usable(*conn)) {
        LOGD("kept-alive connection was closed by the server");
        net_close(*conn);
        *conn = NULL;
    }
    for (attempt = 0; attempt < 2; attempt++) {
        int reused = *conn != NULL;
        size_t got = 0;
        if (!*conn) {
            rc = net_open(n, deadline, conn);
            if (rc)
                return rc;
        }
        rc = request_once(*conn, head, hlen, body, blen, deadline, resp, rsz, r, &got);
        if (rc == NET_OK) {
            if (!keepalive || r->conn_close) {
                net_close(*conn);
                *conn = NULL;
            }
            return NET_OK;
        }
        net_close(*conn);
        *conn = NULL;
        /* a reused connection that died before answering: retry once on a new one */
        if (!reused || got > 0 || rc == NET_ERR_TIMEOUT || now_ms() >= *deadline)
            break;
        LOGD("kept-alive connection failed (%s), reconnecting", n->err);
    }
    return rc;
}

int net_exchange(struct net *n, const char *head, size_t hlen, const char *body, size_t blen,
                 int64_t *deadline, char *resp, size_t rsz, struct http_resp *r)
{
    struct tls_conn *c = NULL;
    return net_request(n, &c, 0, head, hlen, body, blen, deadline, resp, rsz, r);
}

int net_new(struct net **out, const struct net_opts *o, char *err, size_t errsz)
{
    struct net *n = calloc(1, sizeof *n);
    int ret;
    psa_status_t ps;
    if (!n) {
        snprintf(err, errsz, "out of memory");
        return -1;
    }
    scopy(n->host, sizeof n->host, o->host, (size_t)-1);
    scopy(n->port, sizeof n->port, o->port, (size_t)-1);
    scopy(n->server_ip, sizeof n->server_ip, o->server_ip ? o->server_ip : "", (size_t)-1);
    n->dns_ttl_s = o->dns_ttl_s;
    n->npins = o->npins > 4 ? 4 : o->npins;
    if (n->npins)
        memcpy(n->pins, o->pins, (size_t)n->npins * 32);
    scopy(n->dns_server, sizeof n->dns_server, o->dns_server ? o->dns_server : "", (size_t)-1);

    ps = psa_crypto_init();
    if (ps != PSA_SUCCESS) {
        snprintf(err, errsz, "psa_crypto_init failed (%d): no entropy source? check /dev/urandom", (int)ps);
        return -1;
    }
    mbedtls_entropy_init(&n->entropy);
    mbedtls_ctr_drbg_init(&n->drbg);
    ret = mbedtls_ctr_drbg_seed(&n->drbg, mbedtls_entropy_func, &n->entropy,
                                (const unsigned char *)"hamib", 5);
    if (ret) {
        char e[100];
        mbedtls_strerror(ret, e, sizeof e);
        snprintf(err, errsz, "RNG seed failed: %s (check /dev/urandom)", e);
        return -1;
    }
    mbedtls_x509_crt_init(&n->ca);
    ret = mbedtls_x509_crt_parse(&n->ca, (const unsigned char *)o->ca_pem, o->ca_len);
    if (ret < 0 || n->ca.version == 0) {
        char e[100];
        mbedtls_strerror(ret, e, sizeof e);
        snprintf(err, errsz, "CA bundle: %s", e);
        return -1;
    }
    if (ret > 0)
        LOGW("CA bundle: %d certificate(s) could not be parsed", ret);

    mbedtls_ssl_config_init(&n->conf);
    ret = mbedtls_ssl_config_defaults(&n->conf, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM,
                                      MBEDTLS_SSL_PRESET_DEFAULT);
    if (ret) {
        snprintf(err, errsz, "ssl config failed (-0x%04x)", -ret);
        return -1;
    }
    mbedtls_ssl_conf_authmode(&n->conf, MBEDTLS_SSL_VERIFY_REQUIRED);
    mbedtls_ssl_conf_ca_chain(&n->conf, &n->ca, NULL);
    mbedtls_ssl_conf_rng(&n->conf, mbedtls_ctr_drbg_random, &n->drbg);
    mbedtls_ssl_conf_verify(&n->conf, verify_cb, n);
    mbedtls_ssl_conf_min_tls_version(&n->conf, MBEDTLS_SSL_VERSION_TLS1_2);
    *out = n;
    return 0;
}

void net_free(struct net *n)
{
    if (!n)
        return;
    mbedtls_ssl_config_free(&n->conf);
    mbedtls_x509_crt_free(&n->ca);
    mbedtls_ctr_drbg_free(&n->drbg);
    mbedtls_entropy_free(&n->entropy);
    free(n);
}
