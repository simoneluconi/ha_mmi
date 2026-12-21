/* hamib: tiny JSON writer (bounded buffer) and a non-allocating reader. */
#include "json.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ================= writer ================= */

void jw_init(struct jw *w, char *buf, size_t sz)
{
    w->b = buf;
    w->sz = sz;
    w->n = 0;
    w->err = sz == 0;
    w->need_comma = 0;
    if (sz)
        buf[0] = 0;
}

static void put(struct jw *w, const char *s, size_t n)
{
    if (w->err)
        return;
    if (w->n + n + 1 > w->sz) {
        w->err = 1;
        return;
    }
    memcpy(w->b + w->n, s, n);
    w->n += n;
    w->b[w->n] = 0;
}

void jw_raw(struct jw *w, const char *s)
{
    put(w, s, strlen(s));
}

void jw_str(struct jw *w, const char *s)
{
    put(w, "\"", 1);
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"')
            put(w, "\\\"", 2);
        else if (c == '\\')
            put(w, "\\\\", 2);
        else if (c == '\n')
            put(w, "\\n", 2);
        else if (c == '\r')
            put(w, "\\r", 2);
        else if (c == '\t')
            put(w, "\\t", 2);
        else if (c < 0x20) {
            char u[8];
            snprintf(u, sizeof u, "\\u%04x", c);
            put(w, u, 6);
        } else
            put(w, s, 1);
    }
    put(w, "\"", 1);
}

void jw_obj_open(struct jw *w)
{
    put(w, "{", 1);
    w->need_comma = 0;
}

void jw_obj_close(struct jw *w)
{
    put(w, "}", 1);
    w->need_comma = 1;
}

void jw_arr_open(struct jw *w)
{
    put(w, "[", 1);
    w->need_comma = 0;
}

void jw_arr_close(struct jw *w)
{
    put(w, "]", 1);
    w->need_comma = 1;
}

void jw_elem(struct jw *w)
{
    if (w->need_comma)
        put(w, ",", 1);
    w->need_comma = 1;
}

void jw_key(struct jw *w, const char *k)
{
    if (w->need_comma)
        put(w, ",", 1);
    jw_str(w, k);
    put(w, ":", 1);
    w->need_comma = 1;
}

void jw_kv_str(struct jw *w, const char *k, const char *v)
{
    jw_key(w, k);
    jw_str(w, v);
}

void jw_kv_raw(struct jw *w, const char *k, const char *v)
{
    jw_key(w, k);
    jw_raw(w, v);
}

void jw_kv_uint(struct jw *w, const char *k, unsigned long v)
{
    char t[24];
    snprintf(t, sizeof t, "%lu", v);
    jw_kv_raw(w, k, t);
}

/* ================= reader ================= */

static const char *ws(const char *p, const char *e)
{
    while (p < e && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r'))
        p++;
    return p;
}

static const char *skip_value(const char *p, const char *e, int depth);

static const char *skip_string(const char *p, const char *e)
{
    if (p >= e || *p != '"')
        return NULL;
    for (p++; p < e; p++) {
        if (*p == '\\') {
            p++;
            continue;
        }
        if (*p == '"')
            return p + 1;
        if ((unsigned char)*p < 0x20)
            return NULL;
    }
    return NULL;
}

static const char *skip_value(const char *p, const char *e, int depth)
{
    if (depth > 32)
        return NULL;
    p = ws(p, e);
    if (p >= e)
        return NULL;
    if (*p == '"')
        return skip_string(p, e);
    if (*p == '{' || *p == '[') {
        char close = *p == '{' ? '}' : ']';
        int obj = *p == '{';
        p = ws(p + 1, e);
        if (p < e && *p == close)
            return p + 1;
        for (;;) {
            if (obj) {
                p = skip_string(ws(p, e), e);
                if (!p)
                    return NULL;
                p = ws(p, e);
                if (p >= e || *p != ':')
                    return NULL;
                p++;
            }
            p = skip_value(p, e, depth + 1);
            if (!p)
                return NULL;
            p = ws(p, e);
            if (p >= e)
                return NULL;
            if (*p == ',') {
                p++;
                continue;
            }
            if (*p == close)
                return p + 1;
            return NULL;
        }
    }
    if (*p == 't' && e - p >= 4 && memcmp(p, "true", 4) == 0)
        return p + 4;
    if (*p == 'f' && e - p >= 5 && memcmp(p, "false", 5) == 0)
        return p + 5;
    if (*p == 'n' && e - p >= 4 && memcmp(p, "null", 4) == 0)
        return p + 4;
    if (*p == '-' || (*p >= '0' && *p <= '9')) {
        const char *s = p;
        while (p < e && strchr("0123456789+-.eE", *p))
            p++;
        return p > s ? p : NULL;
    }
    return NULL;
}

int jr_root(const char *s, size_t n, struct jv *out)
{
    const char *e = s + n, *p = ws(s, e), *q = skip_value(p, e, 0);
    if (!q || ws(q, e) != e)
        return -1;
    out->p = p;
    out->e = q;
    return 0;
}

int jr_type(const struct jv *v)
{
    if (!v->p || v->p >= v->e)
        return 0;
    switch (*v->p) {
    case '{': case '[': case '"': case 't': case 'f':
        return *v->p;
    case 'n':
        return 'z';
    default:
        return 'n';
    }
}

int jr_next_kv(const struct jv *obj, const char **it, char *key, size_t ksz, struct jv *val)
{
    const char *p = *it, *e = obj->e, *ks, *ke;
    struct jv kv;
    if (jr_type(obj) != '{')
        return -1;
    if (!p)
        p = obj->p + 1;
    p = ws(p, e);
    if (p < e && *p == ',')
        p = ws(p + 1, e);
    if (p >= e || *p == '}')
        return 0;
    ks = p;
    ke = skip_string(p, e);
    if (!ke)
        return -1;
    kv.p = ks;
    kv.e = ke;
    if (key && jr_str(&kv, key, ksz))
        return -1;
    p = ws(ke, e);
    if (p >= e || *p != ':')
        return -1;
    p = ws(p + 1, e);
    val->p = p;
    val->e = skip_value(p, e, 0);
    if (!val->e)
        return -1;
    *it = val->e;
    return 1;
}

int jr_get(const struct jv *obj, const char *key, struct jv *out)
{
    const char *it = NULL;
    char k[128];
    int r;
    while ((r = jr_next_kv(obj, &it, k, sizeof k, out)) == 1)
        if (strcmp(k, key) == 0)
            return 0;
    return -1;
}

int jr_next(const struct jv *arr, const char **it, struct jv *elem)
{
    const char *p = *it, *e = arr->e;
    if (jr_type(arr) != '[')
        return -1;
    if (!p)
        p = arr->p + 1;
    p = ws(p, e);
    if (p < e && *p == ',')
        p = ws(p + 1, e);
    if (p >= e || *p == ']')
        return 0;
    elem->p = p;
    elem->e = skip_value(p, e, 0);
    if (!elem->e)
        return -1;
    *it = elem->e;
    return 1;
}

static int hex4(const char *p, unsigned *v)
{
    int i;
    *v = 0;
    for (i = 0; i < 4; i++) {
        char c = p[i];
        *v <<= 4;
        if (c >= '0' && c <= '9') *v |= (unsigned)(c - '0');
        else if (c >= 'a' && c <= 'f') *v |= (unsigned)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') *v |= (unsigned)(c - 'A' + 10);
        else return -1;
    }
    return 0;
}

int jr_str(const struct jv *v, char *out, size_t osz)
{
    const char *p = v->p + 1, *e = v->e - 1;
    size_t o = 0;
    if (jr_type(v) != '"' || !osz)
        return -1;
    while (p < e) {
        char tmp[4];
        size_t tn = 0;
        if (*p != '\\') {
            /* a raw UTF-8 sequence is copied as one unit, so truncation never splits it */
            unsigned char b = (unsigned char)*p;
            size_t len = b >= 0xF0 && b < 0xF8 ? 4 : b >= 0xE0 && b < 0xF0 ? 3 : b >= 0xC0 && b < 0xE0 ? 2 : 1;
            tmp[tn++] = *p++;
            while (tn < len && p < e && ((unsigned char)*p & 0xC0) == 0x80)
                tmp[tn++] = *p++;
        } else {
            p++;
            if (p >= e)
                return -1;
            switch (*p) {
            case 'n': tmp[tn++] = '\n'; break;
            case 't': tmp[tn++] = '\t'; break;
            case 'r': tmp[tn++] = '\r'; break;
            case 'b': tmp[tn++] = '\b'; break;
            case 'f': tmp[tn++] = '\f'; break;
            case 'u': {
                unsigned cp, lo;
                if (e - p < 5 || hex4(p + 1, &cp))
                    return -1;
                p += 4;
                if (cp >= 0xD800 && cp < 0xDC00 && e - p >= 7 && p[1] == '\\' && p[2] == 'u' &&
                    hex4(p + 3, &lo) == 0 && lo >= 0xDC00 && lo < 0xE000) {
                    cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    p += 6;
                } else if (cp >= 0xD800 && cp < 0xE000) {
                    cp = '?';
                }
                if (cp < 0x80) {
                    tmp[tn++] = (char)cp;
                } else if (cp < 0x800) {
                    tmp[tn++] = (char)(0xC0 | (cp >> 6));
                    tmp[tn++] = (char)(0x80 | (cp & 63));
                } else if (cp < 0x10000) {
                    tmp[tn++] = (char)(0xE0 | (cp >> 12));
                    tmp[tn++] = (char)(0x80 | ((cp >> 6) & 63));
                    tmp[tn++] = (char)(0x80 | (cp & 63));
                } else {
                    tmp[tn++] = (char)(0xF0 | (cp >> 18));
                    tmp[tn++] = (char)(0x80 | ((cp >> 12) & 63));
                    tmp[tn++] = (char)(0x80 | ((cp >> 6) & 63));
                    tmp[tn++] = (char)(0x80 | (cp & 63));
                }
                break;
            }
            default: tmp[tn++] = *p; break; /* \" \\ \/ */
            }
            p++;
        }
        if (o + tn >= osz)
            break; /* truncate (on a character boundary) */
        memcpy(out + o, tmp, tn);
        o += tn;
    }
    out[o] = 0;
    return 0;
}

int jr_num(const struct jv *v, double *out)
{
    char tmp[48];
    size_t n = (size_t)(v->e - v->p);
    if (jr_type(v) != 'n' || n >= sizeof tmp)
        return -1;
    memcpy(tmp, v->p, n);
    tmp[n] = 0;
    *out = strtod(tmp, NULL);
    return 0;
}

int jr_bool(const struct jv *v, int *out)
{
    int t = jr_type(v);
    if (t != 't' && t != 'f')
        return -1;
    *out = t == 't';
    return 0;
}
