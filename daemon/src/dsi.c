/* hamib: DSITracer telnet line parser. See dsi.h for the grammar. */
#include "dsi.h"

#include <stdlib.h>
#include <string.h>

static int all_digits(const char *p, size_t n)
{
    size_t i;
    if (!n)
        return 0;
    for (i = 0; i < n; i++)
        if (p[i] < '0' || p[i] > '9')
            return 0;
    return 1;
}

int dsi_parse_line(const char *line, size_t len, struct dsi_line *out)
{
    const char *f[4], *end = line + len, *p = line, *bar;
    size_t fl[4];
    int i, depth;
    const char *start;

    memset(out, 0, sizeof *out);
    bar = memchr(line, '|', len);
    if (!bar)
        bar = end;
    /* header: 4 fields separated by '#' */
    for (i = 0; i < 4; i++) {
        const char *h = memchr(p, '#', (size_t)(bar - p));
        if (i < 3 && !h)
            return -1;
        if (i == 3)
            h = bar;
        f[i] = p;
        fl[i] = (size_t)(h - p);
        p = h + 1;
    }
    if (!all_digits(f[0], fl[0]) || !all_digits(f[3], fl[3]) || !fl[1] || !fl[2])
        return -1;
    if (memchr(f[2], '#', fl[2]))
        return -1;
    out->iface.p = f[1];
    out->iface.n = fl[1];
    out->iface_short = out->iface;
    for (i = (int)fl[1] - 1; i >= 0; i--) {
        if (f[1][i] == '.') {
            out->iface_short.p = f[1] + i + 1;
            out->iface_short.n = fl[1] - (size_t)i - 1;
            break;
        }
    }
    out->method.p = f[2];
    out->method.n = fl[2];
    out->ms = strtol(f[3], NULL, 10);
    out->valid = 1;
    if (bar >= end)
        return 0;

    /* args: split on '|' at brace depth 0 */
    depth = 0;
    start = bar + 1;
    for (p = start; p <= end; p++) {
        if (p == end || (*p == '|' && depth == 0)) {
            if (out->nargs >= DSI_MAX_ARGS)
                return -1;
            out->arg[out->nargs].p = start;
            out->arg[out->nargs].n = (size_t)(p - start);
            out->nargs++;
            start = p + 1;
            continue;
        }
        if (*p == '{')
            depth++;
        else if (*p == '}' && --depth < 0)
            return -1;
    }
    if (depth != 0)
        return -1;  /* truncated */

    /* trailing validity of update* calls: int:1 valid, int:2 not available */
    if (out->nargs >= 2 && out->method.n > 6 && memcmp(out->method.p, "update", 6) == 0) {
        struct span l = out->arg[out->nargs - 1];
        if (l.n == 5 && memcmp(l.p, "int:2", 5) == 0)
            out->valid = 0;
    }
    return 0;
}

int dsi_arg(struct span a, struct dsi_val *out)
{
    const char *c;
    memset(out, 0, sizeof *out);
    if (a.n == 1 && a.p[0] == '$') {
        out->kind = DSI_NA;
        return 0;
    }
    if (a.n >= 2 && a.p[0] == '{') {
        const char *body = a.p + 1, *end = a.p + a.n - 1; /* end -> '}' */
        size_t i;
        if (*end != '}')
            return -1;
        out->kind = DSI_BLOCK;
        for (i = 0; body + i < end && body[i] != ':' && body[i] != '{'; i++)
            ;
        out->type.p = body;
        out->type.n = i;
        if (body + i < end && body[i] == ':') {
            out->v.p = body + i + 1;
            out->v.n = (size_t)(end - (body + i + 1));
        } else {
            out->v.p = end;
            out->v.n = 0;
        }
        return 0;
    }
    c = memchr(a.p, ':', a.n);
    out->kind = DSI_SCALAR;
    if (c) {
        out->type.p = a.p;
        out->type.n = (size_t)(c - a.p);
        out->v.p = c + 1;
        out->v.n = a.n - (size_t)(c - a.p) - 1;
    } else {
        out->v = a; /* bare token */
    }
    return 0;
}

/* idx-th ':'-separated item of a block body (depth-aware). */
static int block_item(struct span body, int idx, struct span *item)
{
    const char *p = body.p, *end = body.p + body.n, *start = body.p;
    int depth = 0, k = 0;
    if (body.n == 0)
        return -1;
    for (;; p++) {
        if (p == end || (*p == ':' && depth == 0)) {
            if (k == idx) {
                item->p = start;
                item->n = (size_t)(p - start);
                return 0;
            }
            if (p == end)
                return -1;
            k++;
            start = p + 1;
            continue;
        }
        if (*p == '{')
            depth++;
        else if (*p == '}')
            depth--;
    }
}

int dsi_path(struct span arg, const int *path, int depth, struct dsi_val *out)
{
    struct span cur = arg;
    int d;
    if (dsi_arg(cur, out))
        return -1;
    for (d = 0; d < depth; d++) {
        struct span item;
        if (out->kind != DSI_BLOCK)
            return -1;
        if (block_item(out->v, path[d], &item))
            return -1;
        cur = item;
        if (cur.n >= 1 && cur.p[0] == '{') {
            if (dsi_arg(cur, out))
                return -1;
        } else {
            memset(out, 0, sizeof *out);
            out->kind = (cur.n == 1 && cur.p[0] == '$') ? DSI_NA : DSI_SCALAR;
            out->v = cur;  /* bare item: no type */
        }
    }
    return 0;
}

int dsi_parse_path(const char *s, int *path, int max)
{
    int d = 0;
    if (!*s || strcmp(s, "-") == 0)
        return 0;
    while (*s) {
        char *end;
        long v;
        if (*s < '0' || *s > '9')
            return -1;
        v = strtol(s, &end, 10);
        if (d >= max || v > 10000)
            return -1;
        path[d++] = (int)v;
        s = end;
        if (*s == '.')
            s++;
        else if (*s)
            return -1;
    }
    return d;
}
