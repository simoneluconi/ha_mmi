/* hamib: minimal HTTP/1.1 request formatting and response parsing. */
#include "http.h"
#include "util.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

int http_request_head(char *buf, size_t sz, const char *host, const char *port, const char *path,
                      const char *bearer, size_t body_len, int keepalive)
{
    char hostport[300];
    int n;
    if (strcmp(port, "443") == 0)
        snprintf(hostport, sizeof hostport, "%s", host);
    else
        snprintf(hostport, sizeof hostport, "%s:%s", host, port);
    n = snprintf(buf, sz,
                 "POST %s HTTP/1.1\r\n"
                 "Host: %s\r\n"
                 "User-Agent: hamib/" HAMIB_VERSION "\r\n"
                 "Authorization: Bearer %s\r\n"
                 "Content-Type: application/json\r\n"
                 "Accept: application/json\r\n"
                 "Content-Length: %lu\r\n"
                 "Connection: %s\r\n"
                 "\r\n",
                 path, hostport, bearer, (unsigned long)body_len, keepalive ? "keep-alive" : "close");
    return (n < 0 || (size_t)n >= sz) ? -1 : n;
}

static const char *find_crlf(const char *p, const char *e)
{
    for (; p + 1 < e; p++)
        if (p[0] == '\r' && p[1] == '\n')
            return p;
    return NULL;
}

/* case-insensitive header lookup within the head; returns value start or NULL */
static const char *header(const char *head, const char *end, const char *name, size_t *vlen)
{
    size_t nl = strlen(name);
    const char *p = find_crlf(head, end);
    while (p && p + 2 < end) {
        const char *line = p + 2, *le = find_crlf(line, end);
        if (!le || le == line)
            break;
        if ((size_t)(le - line) > nl && line[nl] == ':') {
            size_t i;
            for (i = 0; i < nl; i++)
                if (tolower((unsigned char)line[i]) != tolower((unsigned char)name[i]))
                    break;
            if (i == nl) {
                const char *v = line + nl + 1;
                while (v < le && (*v == ' ' || *v == '\t'))
                    v++;
                *vlen = (size_t)(le - v);
                return v;
            }
        }
        p = le;
    }
    return NULL;
}

int http_parse(char *buf, size_t len, int eof, struct http_resp *r)
{
    const char *end = buf + len, *hdr_end = NULL, *v;
    size_t i, vlen, body;
    memset(r, 0, sizeof *r);
    for (i = 0; i + 3 < len; i++) {
        if (memcmp(buf + i, "\r\n\r\n", 4) == 0) {
            hdr_end = buf + i;
            break;
        }
    }
    if (!hdr_end)
        return eof ? -1 : 0;
    if (len < 12 || memcmp(buf, "HTTP/1.", 7) != 0 || buf[8] != ' ')
        return -1;
    r->status = atoi(buf + 9);
    if (r->status < 100 || r->status > 599)
        return -1;
    body = (size_t)(hdr_end - buf) + 4;
    r->body_off = body;
    v = header(buf, hdr_end + 2, "Connection", &vlen);
    if (buf[7] == '0') /* HTTP/1.0: close unless keep-alive */
        r->conn_close = !(v && vlen >= 10 && strncasecmp(v, "keep-alive", 10) == 0);
    else
        r->conn_close = v && vlen >= 5 && strncasecmp(v, "close", 5) == 0;

    v = header(buf, hdr_end + 2, "Transfer-Encoding", &vlen);
    if (v && vlen >= 7 && strncmp(v, "chunked", 7) == 0) {
        /* pass 1: check that every chunk is there; pass 2: decode in place */
        int pass;
        for (pass = 0; pass < 2; pass++) {
            size_t rd = body, wr = body;
            for (;;) {
                const char *le = find_crlf(buf + rd, end);
                unsigned long csz;
                if (!le)
                    return eof ? -1 : 0;
                if (!isxdigit((unsigned char)buf[rd]))
                    return -1;
                csz = strtoul(buf + rd, NULL, 16);
                rd = (size_t)(le - buf) + 2;
                if (csz == 0) {
                    /* trailers (ignored) end with an empty line */
                    const char *te = rd + 2 <= len && memcmp(buf + rd, "\r\n", 2) == 0
                                         ? buf + rd
                                         : NULL;
                    if (!te) {
                        size_t k;
                        for (k = rd; k + 3 < len; k++)
                            if (memcmp(buf + k, "\r\n\r\n", 4) == 0) {
                                te = buf + k + 2;
                                break;
                            }
                    }
                    if (!te)
                        return eof ? -1 : 0;
                    r->body_len = wr - body;
                    r->total = (size_t)(te - buf) + 2;
                    break;
                }
                if (csz > len || rd + csz + 2 > len)
                    return eof ? -1 : 0;
                if (pass == 1)
                    memmove(buf + wr, buf + rd, csz);
                wr += csz;
                rd += csz + 2;
            }
        }
        return 1;
    }
    v = header(buf, hdr_end + 2, "Content-Length", &vlen);
    if (v) {
        unsigned long cl = strtoul(v, NULL, 10);
        if (len - body < cl)
            return eof ? -1 : 0;
        r->body_len = cl;
        r->total = body + cl;
        return 1;
    }
    if (r->status == 204 || r->status == 304) {
        r->body_len = 0;
        r->total = body;
        return 1;
    }
    if (!eof)
        return 0;
    r->body_len = len - body;
    r->total = len;
    r->conn_close = 1;
    return 1;
}
