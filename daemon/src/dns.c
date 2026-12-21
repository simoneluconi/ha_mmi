/* hamib: minimal DNS A-record client helpers. See dns.h. */
#include "dns.h"
#include "util.h"

#include <sys/types.h>
#include <sys/socket.h> /* AF_INET on QNX */
#include <arpa/inet.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int parse_ipv4_port(const char *tok, struct sockaddr_in *sa)
{
    char ip[32];
    const char *colon = strchr(tok, ':');
    long port = 53;
    size_t n = colon ? (size_t)(colon - tok) : strlen(tok);
    if (n == 0 || n >= sizeof ip)
        return -1;
    memcpy(ip, tok, n);
    ip[n] = 0;
    if (colon) {
        char *end;
        port = strtol(colon + 1, &end, 10);
        if (*end || port <= 0 || port > 65535)
            return -1;
    }
    memset(sa, 0, sizeof *sa);
    sa->sin_family = AF_INET;
    sa->sin_port = htons((unsigned short)port);
    return inet_pton(AF_INET, ip, &sa->sin_addr) == 1 ? 0 : -1;
}

int dns_parse_servers(const char *text, struct sockaddr_in *out, int max)
{
    char buf[1024], *tok, *save = NULL, *p;
    int n = 0;
    scopy(buf, sizeof buf, text, (size_t)-1);
    for (p = buf; *p; p++)
        if (*p == '_')
            *p = ' ';
    for (tok = strtok_r(buf, " \t\r\n,;", &save); tok && n < max; tok = strtok_r(NULL, " \t\r\n,;", &save)) {
        int i, dup = 0;
        if (tok[0] == '#') { /* resolv.conf comment: skip to end of line */
            tok = strtok_r(NULL, "\n", &save);
            if (!tok)
                break;
            continue;
        }
        if (parse_ipv4_port(tok, &out[n]))
            continue;
        for (i = 0; i < n; i++)
            if (out[i].sin_addr.s_addr == out[n].sin_addr.s_addr && out[i].sin_port == out[n].sin_port)
                dup = 1;
        if (!dup)
            n++;
    }
    return n;
}

int dns_system_servers(struct sockaddr_in *out, int max)
{
    int n = 0;
#ifdef _CS_RESOLVE
    {
        char buf[512];
        size_t len = confstr(_CS_RESOLVE, buf, sizeof buf);
        if (len > 0 && len <= sizeof buf)
            n = dns_parse_servers(buf, out, max);
    }
#endif
    if (n == 0) {
        char *txt = read_file("/etc/resolv.conf", 4096, NULL);
        if (txt) {
            /* keep only "nameserver" lines */
            char sel[1024] = "", *line, *save = NULL;
            for (line = strtok_r(txt, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
                char *l = trim(line);
                if (strncmp(l, "nameserver", 10) == 0 && strlen(sel) + strlen(l) + 2 < sizeof sel) {
                    strcat(sel, l + 10);
                    strcat(sel, " ");
                }
            }
            n = dns_parse_servers(sel, out, max);
            free(txt);
        }
    }
    if (n == 0 && max > 0)
        n = dns_parse_servers("127.0.0.1", out, max);
    return n;
}

int dns_hosts_lookup(const char *path, const char *name, struct in_addr *out)
{
    char *txt = read_file(path, 64 * 1024, NULL), *line, *save = NULL;
    int found = -1;
    if (!txt)
        return -1;
    for (line = strtok_r(txt, "\n", &save); line && found; line = strtok_r(NULL, "\n", &save)) {
        char *hash = strchr(line, '#'), *tok, *s2 = NULL;
        struct in_addr a;
        if (hash)
            *hash = 0;
        tok = strtok_r(line, " \t\r", &s2);
        if (!tok || inet_pton(AF_INET, tok, &a) != 1)
            continue;
        while ((tok = strtok_r(NULL, " \t\r", &s2)) != NULL) {
            if (strcasecmp(tok, name) == 0) {
                *out = a;
                found = 0;
                break;
            }
        }
    }
    free(txt);
    return found;
}

int dns_build_query(unsigned char *buf, size_t sz, unsigned id, const char *name)
{
    size_t o = 12, nl = strlen(name);
    const char *p = name;
    if (nl == 0 || nl > 253 || sz < 12 + nl + 2 + 4)
        return -1;
    memset(buf, 0, 12);
    buf[0] = (unsigned char)(id >> 8);
    buf[1] = (unsigned char)id;
    buf[2] = 0x01; /* RD */
    buf[5] = 1;    /* QDCOUNT */
    while (*p) {
        const char *dot = strchr(p, '.');
        size_t l = dot ? (size_t)(dot - p) : strlen(p);
        if (l == 0 || l > 63)
            return dot && !dot[1] && l == 0 ? -1 : (l == 0 ? -1 : -1);
        buf[o++] = (unsigned char)l;
        memcpy(buf + o, p, l);
        o += l;
        p += l;
        if (*p == '.')
            p++;
    }
    buf[o++] = 0;
    buf[o++] = 0;
    buf[o++] = 1; /* QTYPE A */
    buf[o++] = 0;
    buf[o++] = 1; /* QCLASS IN */
    return (int)o;
}

/* skip a (possibly compressed) name; returns the offset after it or -1 */
static long skip_name(const unsigned char *b, size_t n, size_t o)
{
    int hops = 0;
    while (o < n) {
        unsigned char l = b[o];
        if (l == 0)
            return (long)o + 1;
        if ((l & 0xC0) == 0xC0)
            return o + 1 < n ? (long)o + 2 : -1;
        if (l & 0xC0)
            return -1;
        o += (size_t)l + 1;
        if (++hops > 128)
            return -1;
    }
    return -1;
}

int dns_parse_answer(const unsigned char *b, size_t n, unsigned id, struct in_addr *addr,
                     unsigned *ttl)
{
    unsigned qd, an, i;
    long o;
    if (n < 12 || ((unsigned)b[0] << 8 | b[1]) != (id & 0xffff))
        return -1;
    if (!(b[2] & 0x80))
        return -1; /* not a response */
    if (b[2] & 0x02)
        return -1; /* truncated: no TCP fallback, treat as no answer from this server */
    qd = (unsigned)b[4] << 8 | b[5];
    an = (unsigned)b[6] << 8 | b[7];
    if ((b[3] & 0x0f) != 0)
        return 1; /* NXDOMAIN, SERVFAIL, REFUSED ... */
    o = 12;
    for (i = 0; i < qd; i++) {
        o = skip_name(b, n, (size_t)o);
        if (o < 0 || (size_t)o + 4 > n)
            return -1;
        o += 4;
    }
    for (i = 0; i < an; i++) {
        unsigned type, klass, rdlen;
        o = skip_name(b, n, (size_t)o);
        if (o < 0 || (size_t)o + 10 > n)
            return -1;
        type = (unsigned)b[o] << 8 | b[o + 1];
        klass = (unsigned)b[o + 2] << 8 | b[o + 3];
        rdlen = (unsigned)b[o + 8] << 8 | b[o + 9];
        if ((size_t)o + 10 + rdlen > n)
            return -1;
        if (type == 1 && klass == 1 && rdlen == 4) {
            memcpy(&addr->s_addr, b + o + 10, 4);
            if (ttl)
                *ttl = (unsigned)b[o + 4] << 24 | (unsigned)b[o + 5] << 16 | (unsigned)b[o + 6] << 8 | b[o + 7];
            return 0;
        }
        o += 10 + (long)rdlen;
    }
    return 1;
}
