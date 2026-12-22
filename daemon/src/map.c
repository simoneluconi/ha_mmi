/* hamib: sensor map (ha_sensors.map) and value transforms. See map.h for the grammar. */
#include "map.h"
#include "util.h"

#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *const k_gps[5] = {"_gps_lat", "_gps_lon", "_gps_acc", "_gps_speed", "_gps_heading"};

/* The little math hamib needs, without libm: the dynamic QNX build then depends on the
 * unit's libc.so.3 and libsocket.so.3 only. */
static int finite_d(double x)
{
    return x == x && x - x == 0; /* NaN != NaN; inf - inf = NaN */
}

static double floor_d(double x)
{
    double d;
    if (!(x > -4e18 && x < 4e18))
        return x; /* beyond 2^52 every double is integral; inf, NaN stay as they are */
    d = (double)(long long)x; /* truncates toward zero */
    return d > x ? d - 1 : d;
}

static const double k_p10[10] = {1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9};

int dsi_sensitive_method(const char *m, size_t n)
{
    static const char *const bad[] = {"updateVINData", "updateVIN",
                                      "updateVehicleIdentificationNumber"};
    size_t i;
    for (i = 0; i < sizeof bad / sizeof bad[0]; i++)
        if (strlen(bad[i]) == n && memcmp(bad[i], m, n) == 0)
            return 1;
    return 0;
}

void map_init(struct map *m)
{
    memset(m, 0, sizeof *m);
    map_finish(m, "");
}

static int find_id(const struct map *m, const char *id)
{
    int i;
    for (i = 0; i < m->n; i++)
        if (strcmp(m->s[i].id, id) == 0)
            return i;
    return -1;
}

void map_finish(struct map *m, const char *ign_id)
{
    int k;
    if (ign_id && *ign_id)
        m->ign = find_id(m, ign_id);
    else {
        m->ign = find_id(m, "_ignition");
        if (m->ign < 0)
            m->ign = find_id(m, "ignition");
    }
    for (k = 0; k < 5; k++)
        m->gps[k] = find_id(m, k_gps[k]);
}

static int valid_id(const char *s)
{
    if (!*s)
        return 0;
    for (; *s; s++)
        if (!isalnum((unsigned char)*s) && *s != '_')
            return 0;
    return 1;
}

static int dash(const char *s)
{
    return strcmp(s, "-") == 0;
}

/* "<path>=<v>[,<v>...]" located at text[off..off+len) */
static int parse_cond(const char *text, size_t off, size_t len, struct cond *c)
{
    char p[64];
    const char *eq = memchr(text + off, '=', len);
    size_t pl;
    if (!eq)
        return -1;
    pl = (size_t)(eq - (text + off));
    if (pl >= sizeof p)
        return -1;
    memcpy(p, text + off, pl);
    p[pl] = 0;
    c->at.depth = dsi_parse_path(p, c->at.path, DSI_MAX_DEPTH);
    if (c->at.depth < 0 || len - pl - 1 == 0)
        return -1;
    c->off = (unsigned short)(off + pl + 1);
    c->len = (unsigned short)(len - pl - 1);
    return 0;
}

static int parse_steps(struct sensor_def *d, size_t off, char *err, size_t errsz)
{
    const char *t = d->text;
    size_t p = off, end = off + strlen(t + off);
    while (p < end) {
        const char *bar = memchr(t + p, '|', end - p);
        size_t n = bar ? (size_t)(bar - (t + p)) : end - p;
        struct step *s;
        char tok[32];
        const char *colon = memchr(t + p, ':', n);
        size_t name_n = colon ? (size_t)(colon - (t + p)) : n;
        char *e;
        if (d->nsteps >= MAX_STEPS) {
            snprintf(err, errsz, "too many transform steps");
            return -1;
        }
        s = &d->steps[d->nsteps++];
        memset(s, 0, sizeof *s);
        if (name_n >= sizeof tok) {
            snprintf(err, errsz, "bad transform");
            return -1;
        }
        memcpy(tok, t + p, name_n);
        tok[name_n] = 0;
        if (!colon) {
            if (strcmp(tok, "raw") == 0) s->k = XF_RAW;
            else if (strcmp(tok, "int") == 0) s->k = XF_INT;
            else if (strcmp(tok, "bool") == 0) s->k = XF_BOOL;
            else if (strcmp(tok, "float_bits") == 0) s->k = XF_FLOAT_BITS;
            else if (strcmp(tok, "double_bits") == 0) s->k = XF_DOUBLE_BITS;
            else if (strcmp(tok, "b64") == 0) s->k = XF_B64;
            else {
                snprintf(err, errsz, "unknown transform '%s'", tok);
                return -1;
            }
        } else {
            size_t aoff = (size_t)(colon - t) + 1, alen = n - name_n - 1;
            char arg[48];
            if (alen == 0) {
                snprintf(err, errsz, "transform '%s' needs an argument", tok);
                return -1;
            }
            if (strcmp(tok, "hold") == 0) {
                char arg2[16];
                char *e2;
                long hv;
                d->nsteps--; /* not a value step */
                if (alen >= sizeof arg2) {
                    snprintf(err, errsz, "bad hold argument");
                    return -1;
                }
                memcpy(arg2, colon + 1, alen);
                arg2[alen] = 0;
                hv = strtol(arg2, &e2, 10);
                if (*e2 || hv <= 0 || hv > 600000) {
                    snprintf(err, errsz, "bad hold argument '%s' (ms)", arg2);
                    return -1;
                }
                d->hold_ms = (int)hv;
                p += n + 1;
                continue;
            } else if (strcmp(tok, "enum") == 0) {
                s->k = XF_ENUM;
                s->c.off = (unsigned short)aoff;
                s->c.len = (unsigned short)alen;
            } else if (strcmp(tok, "neg_if") == 0) {
                s->k = XF_NEG_IF;
                if (parse_cond(t, aoff, alen, &s->c)) {
                    snprintf(err, errsz, "bad neg_if");
                    return -1;
                }
            } else {
                if (strcmp(tok, "scale") == 0) s->k = XF_SCALE;
                else if (strcmp(tok, "offset") == 0) s->k = XF_OFFSET;
                else if (strcmp(tok, "recip") == 0) s->k = XF_RECIP;
                else if (strcmp(tok, "round") == 0) s->k = XF_ROUND;
                else if (strcmp(tok, "na_le") == 0) s->k = XF_NA_LE;
                else if (strcmp(tok, "na_ge") == 0) s->k = XF_NA_GE;
                else {
                    snprintf(err, errsz, "unknown transform '%s'", tok);
                    return -1;
                }
                if (alen >= sizeof arg) {
                    snprintf(err, errsz, "bad %s argument", tok);
                    return -1;
                }
                memcpy(arg, colon + 1, alen);
                arg[alen] = 0;
                s->f = strtod(arg, &e);
                if (*e || !finite_d(s->f) || (s->k == XF_ROUND && (s->f < 0 || s->f > 9))) {
                    snprintf(err, errsz, "bad %s argument '%s'", tok, arg);
                    return -1;
                }
            }
        }
        p += n + 1;
    }
    if (d->nsteps == 0) {
        snprintf(err, errsz, "no transform");
        return -1;
    }
    return 0;
}

/* enum "a=b,c=d": are all targets ON/OFF? */
static int enum_is_onoff(const char *t, size_t off, size_t len)
{
    size_t p = off, end = off + len;
    int any = 0;
    while (p < end) {
        const char *comma = memchr(t + p, ',', end - p), *eq;
        size_t n = comma ? (size_t)(comma - (t + p)) : end - p;
        eq = memchr(t + p, '=', n);
        if (eq) {
            size_t vl = n - (size_t)(eq - (t + p)) - 1;
            if (!((vl == 2 && memcmp(eq + 1, "ON", 2) == 0) || (vl == 3 && memcmp(eq + 1, "OFF", 3) == 0)))
                return 0;
            any = 1;
        }
        p += n + 1;
    }
    return any;
}

int map_add_line(struct map *m, const char *line, char *err, size_t errsz)
{
    char buf[1024], *tok[7], *p, *name, *q;
    struct sensor_def d;
    size_t gl = 0, tl, nl;
    int i, sid, slow = 0, diag = 0;

    scopy(buf, sizeof buf, line, (size_t)-1);
    p = trim(buf);
    if (!*p || *p == '#')
        return 0;
    for (i = 0; i < 7; i++) {
        while (*p == ' ' || *p == '\t')
            p++;
        if (!*p) {
            snprintf(err, errsz, "expected 8 fields");
            return -1;
        }
        tok[i] = p;
        while (*p && *p != ' ' && *p != '\t')
            p++;
        if (*p)
            *p++ = 0;
    }
    name = trim(p);
    for (;;) { /* trailing "@slow" / "@diag" tokens, in any order */
        nl = strlen(name);
        if (nl < 5 || (nl > 5 && name[nl - 6] != ' ' && name[nl - 6] != '\t'))
            break;
        if (strcmp(name + nl - 5, "@slow") == 0)
            slow = 1;
        else if (strcmp(name + nl - 5, "@diag") == 0)
            diag = 1;
        else
            break;
        name[nl - 5] = 0;
        name = trim(name);
    }

    memset(&d, 0, sizeof d);
    q = strchr(tok[0], '#');
    if (!q || q == tok[0] || !q[1] || (size_t)(q - tok[0]) >= sizeof d.iface ||
        strlen(q + 1) >= sizeof d.method) {
        snprintf(err, errsz, "bad key '%s' (want Interface#method)", tok[0]);
        return -1;
    }
    *q = 0;
    scopy(d.iface, sizeof d.iface, tok[0], (size_t)-1);
    scopy(d.method, sizeof d.method, q + 1, (size_t)-1);
    if (dsi_sensitive_method(d.method, strlen(d.method))) {
        snprintf(err, errsz, "method %s is sensitive (VIN) and cannot be mapped", d.method);
        return -1;
    }

    /* field path [?guard] */
    q = strchr(tok[1], '?');
    if (q) {
        *q++ = 0;
        gl = strlen(q);
    }
    d.at.depth = dsi_parse_path(tok[1], d.at.path, DSI_MAX_DEPTH);
    if (d.at.depth < 0) {
        snprintf(err, errsz, "bad field path '%s'", tok[1]);
        return -1;
    }
    tl = strlen(tok[3]);
    if (gl + 1 + tl + 1 > sizeof d.text) {
        snprintf(err, errsz, "guard/transform too long");
        return -1;
    }
    if (q) {
        size_t off = 0;
        memcpy(d.text, q, gl + 1);
        while (off < gl) {
            const char *amp = memchr(d.text + off, '&', gl - off);
            size_t n = amp ? (size_t)(amp - (d.text + off)) : gl - off;
            if (d.nconds >= MAX_CONDS || parse_cond(d.text, off, n, &d.conds[d.nconds])) {
                snprintf(err, errsz, "bad guard '%s'", q);
                return -1;
            }
            d.nconds++;
            off += n + 1;
        }
    }
    memcpy(d.text + gl + 1, tok[3], tl + 1);
    if (parse_steps(&d, gl + 1, err, errsz))
        return -1;

    if (!valid_id(tok[2]) || strlen(tok[2]) >= sizeof m->s[0].id) {
        snprintf(err, errsz, "bad sensor id '%s'", tok[2]);
        return -1;
    }
    if (m->nd >= MAP_MAX) {
        snprintf(err, errsz, "too many map lines (max %d)", MAP_MAX);
        return -1;
    }
    sid = find_id(m, tok[2]);
    if (sid < 0) {
        struct sensor_meta *s = &m->s[m->n];
        const struct step *last = &d.steps[d.nsteps - 1];
        memset(s, 0, sizeof *s);
        scopy(s->id, sizeof s->id, tok[2], (size_t)-1);
        s->internal = s->id[0] == '_';
        if (!dash(tok[4]))
            scopy(s->unit, sizeof s->unit, tok[4], (size_t)-1);
        if (!dash(tok[5]))
            scopy(s->device_class, sizeof s->device_class, tok[5], (size_t)-1);
        if (!dash(tok[6]))
            scopy(s->icon, sizeof s->icon, tok[6], (size_t)-1);
        scopy(s->name, sizeof s->name, *name ? name : s->id, (size_t)-1);
        s->is_enum = last->k == XF_ENUM;
        s->binary = last->k == XF_BOOL || (s->is_enum && enum_is_onoff(d.text, last->c.off, last->c.len));
        s->first_def = m->nd;
        sid = m->n++;
    }
    if (slow)
        m->s[sid].slow = 1;
    if (diag)
        m->s[sid].diag = 1;
    if (d.hold_ms > m->s[sid].hold_ms)
        m->s[sid].hold_ms = d.hold_ms;
    d.sid = sid;
    m->d[m->nd++] = d;
    return 1;
}

int map_load(struct map *m, const char *path, const char *ign_id, char *err, size_t errsz)
{
    FILE *f = fopen(path, "r");
    char line[1024], e2[200];
    int ln = 0;
    map_init(m);
    if (!f) {
        snprintf(err, errsz, "cannot open map %s", path);
        return -1;
    }
    while (fgets(line, sizeof line, f)) {
        ln++;
        if (map_add_line(m, line, e2, sizeof e2) < 0) {
            snprintf(err, errsz, "%s:%d: %s", path, ln, e2);
            fclose(f);
            return -1;
        }
    }
    fclose(f);
    map_finish(m, ign_id);
    if (ign_id && *ign_id && m->ign < 0) {
        snprintf(err, errsz, "%s: ignition_sensor '%s' is not in the map", path, ign_id);
        return -1;
    }
    return 0;
}

static int span_eq(struct span s, const char *z)
{
    size_t n = strlen(z);
    return s.n == n && memcmp(s.p, z, n) == 0;
}

int map_match(const struct sensor_def *d, const struct dsi_line *l)
{
    size_t n = strlen(d->iface);
    if (!span_eq(l->method, d->method))
        return 0;
    if (span_eq(l->iface_short, d->iface))
        return 1;
    return l->iface.n > n && l->iface.p[l->iface.n - n - 1] == '.' &&
           memcmp(l->iface.p + l->iface.n - n, d->iface, n) == 0;
}

static int parse_ll(const char *p, size_t n, long long *v)
{
    char tmp[32];
    char *end;
    if (n == 0 || n >= sizeof tmp)
        return -1;
    memcpy(tmp, p, n);
    tmp[n] = 0;
    *v = strtoll(tmp, &end, 10);
    return *end ? -1 : 0;
}

static int parse_d(const char *p, size_t n, double *v)
{
    char tmp[48];
    char *end;
    size_t i;
    if (n == 0 || n >= sizeof tmp)
        return -1;
    for (i = 0; i < n; i++) /* plain decimal only: no hex, inf, nan */
        if (!strchr("0123456789+-.eE", p[i]))
            return -1;
    memcpy(tmp, p, n);
    tmp[n] = 0;
    *v = strtod(tmp, &end);
    return (*end || !finite_d(*v)) ? -1 : 0;
}

/* Does the leaf at c->at in the first argument equal one of the listed values? */
static int cond_holds(const char *text, const struct cond *c, const struct dsi_line *l)
{
    struct dsi_val v;
    size_t p = c->off, end = (size_t)c->off + c->len;
    long long lv, cv;
    int numeric;
    if (l->nargs < 1 || dsi_path(l->arg[0], c->at.path, c->at.depth, &v) || v.kind != DSI_SCALAR)
        return 0;
    numeric = parse_ll(v.v.p, v.v.n, &lv) == 0;
    while (p < end) {
        const char *comma = memchr(text + p, ',', end - p);
        size_t n = comma ? (size_t)(comma - (text + p)) : end - p;
        if (numeric && parse_ll(text + p, n, &cv) == 0) {
            if (cv == lv)
                return 1;
        } else if (n == v.v.n && memcmp(text + p, v.v.p, n) == 0) {
            return 1;
        }
        p += n + 1;
    }
    return 0;
}

int map_guard(const struct sensor_def *d, const struct dsi_line *l)
{
    int i;
    for (i = 0; i < d->nconds; i++)
        if (!cond_holds(d->text, &d->conds[i], l))
            return 0;
    return 1;
}

/* Copy bytes as a JSON-safe UTF-8 string (controls -> space, invalid UTF-8 -> '?'). */
static void set_str(char *dst, size_t dsz, const char *p, size_t n)
{
    size_t i = 0, o = 0;
    while (i < n && o + 5 < dsz) {
        unsigned char c = (unsigned char)p[i];
        size_t len = c < 0x80 ? 1 : (c & 0xE0) == 0xC0 ? 2 : (c & 0xF0) == 0xE0 ? 3 : (c & 0xF8) == 0xF0 ? 4 : 0;
        size_t k;
        int ok = len > 0 && i + len <= n;
        for (k = 1; ok && k < len; k++)
            ok = ((unsigned char)p[i + k] & 0xC0) == 0x80;
        if (!ok) {
            dst[o++] = '?';
            i++;
            continue;
        }
        if (len == 1) {
            dst[o++] = (c < 0x20 || c == 0x7f) ? ' ' : (char)c;
        } else {
            memcpy(dst + o, p + i, len);
            o += len;
        }
        i += len;
    }
    dst[o] = 0;
}

/* pipeline value */
struct pv {
    int t;                     /* JT_NULL, JT_NUM, JT_STR */
    double x;
    char s[VAL_MAX];
    const char *raw;           /* original token (for *_bits); NULL once transformed */
    size_t rawn;
};

static void fmt_num(double x, char *out, size_t osz)
{
    if (x == 0)
        x = 0; /* no "-0" */
    if (x > -1e15 && x < 1e15 && x == floor_d(x))
        snprintf(out, osz, "%lld", (long long)x);
    else
        snprintf(out, osz, "%.10g", x);
}

static int to_num(struct pv *v)
{
    if (v->t == JT_NUM)
        return 0;
    if (v->t == JT_STR && parse_d(v->s, strlen(v->s), &v->x) == 0) {
        v->t = JT_NUM;
        return 0;
    }
    v->t = JT_NULL;
    return -1;
}

static int bits_source(struct pv *v, long long *ll)
{
    if (v->raw && parse_ll(v->raw, v->rawn, ll) == 0)
        return 0;
    if (to_num(v))
        return -1;
    *ll = (long long)v->x;
    return 0;
}

/* round-trip through "%.<prec>g" (float_bits: 7, double_bits: 15) */
static void reparse(struct pv *v, int prec, double x)
{
    char tmp[48];
    if (!finite_d(x)) {
        v->t = JT_NULL;
        return;
    }
    snprintf(tmp, sizeof tmp, "%.*g", prec, x);
    v->x = strtod(tmp, NULL);
    v->t = JT_NUM;
}

static void step_enum(const char *text, const struct step *s, struct pv *v)
{
    char key[VAL_MAX];
    size_t p = s->c.off, end = (size_t)s->c.off + s->c.len, kl;
    if (v->t == JT_NUM)
        fmt_num(v->x, key, sizeof key);
    else if (v->t == JT_STR)
        scopy(key, sizeof key, v->s, (size_t)-1);
    else
        return;
    kl = strlen(key);
    while (p < end) {
        const char *comma = memchr(text + p, ',', end - p), *eq;
        size_t n = comma ? (size_t)(comma - (text + p)) : end - p;
        eq = memchr(text + p, '=', n);
        if (eq && (size_t)(eq - (text + p)) == kl && memcmp(text + p, key, kl) == 0) {
            set_str(v->s, sizeof v->s, eq + 1, n - (size_t)(eq - (text + p)) - 1);
            v->t = JT_STR;
            return;
        }
        p += n + 1;
    }
    /* unmapped: pass through */
}

int map_apply(const struct sensor_def *d, const struct dsi_line *l, struct value *out)
{
    struct dsi_val dv;
    struct pv v;
    int i;
    memset(out, 0, sizeof *out);
    out->t = JT_NULL;
    if (l->nargs < 1)
        return -1;
    if (!l->valid || (l->arg[0].n == 1 && l->arg[0].p[0] == '$'))
        return 0;
    if (dsi_path(l->arg[0], d->at.path, d->at.depth, &dv))
        return -1;
    if (dv.kind == DSI_NA)
        return 0;
    if (dv.kind != DSI_SCALAR)
        return -1; /* path ends at a struct */

    memset(&v, 0, sizeof v);
    v.raw = dv.v.p;
    v.rawn = dv.v.n;
    if (dv.type.n == 16 && memcmp(dv.type.p, "java.lang.String", 16) == 0) {
        unsigned char tmp[VAL_MAX * 2];
        int n = b64_decode(dv.v.p, dv.v.n, tmp, sizeof tmp);
        if (n >= 0)
            set_str(v.s, sizeof v.s, (const char *)tmp, (size_t)n);
        else
            set_str(v.s, sizeof v.s, dv.v.p, dv.v.n);
        v.t = JT_STR;
        v.raw = NULL;
    } else if (parse_d(dv.v.p, dv.v.n, &v.x) == 0) {
        v.t = JT_NUM;
    } else {
        set_str(v.s, sizeof v.s, dv.v.p, dv.v.n);
        v.t = JT_STR;
    }

    for (i = 0; i < d->nsteps && v.t != JT_NULL; i++) {
        const struct step *s = &d->steps[i];
        long long ll;
        switch (s->k) {
        case XF_RAW:
            continue; /* keeps raw for a following *_bits */
        case XF_INT:
            if (to_num(&v) == 0)
                v.x = (double)(long long)v.x;
            break;
        case XF_BOOL:
            if (to_num(&v) == 0) {
                scopy(v.s, sizeof v.s, v.x != 0 ? "ON" : "OFF", (size_t)-1);
                v.t = JT_STR;
            }
            break;
        case XF_FLOAT_BITS: {
            uint32_t u;
            float f;
            if (bits_source(&v, &ll)) {
                v.t = JT_NULL;
                break;
            }
            u = (uint32_t)ll;
            memcpy(&f, &u, sizeof f);
            reparse(&v, 7, (double)f);
            break;
        }
        case XF_DOUBLE_BITS: {
            uint64_t u;
            double x;
            if (bits_source(&v, &ll)) {
                v.t = JT_NULL;
                break;
            }
            u = (uint64_t)ll;
            memcpy(&x, &u, sizeof x);
            reparse(&v, 15, x);
            break;
        }
        case XF_SCALE:
            if (to_num(&v) == 0)
                v.x *= s->f;
            break;
        case XF_OFFSET:
            if (to_num(&v) == 0)
                v.x += s->f;
            break;
        case XF_RECIP:
            if (to_num(&v) == 0) {
                if (v.x == 0)
                    v.t = JT_NULL;
                else
                    v.x = s->f / v.x;
            }
            break;
        case XF_ROUND:
            if (to_num(&v) == 0) {
                double p10 = k_p10[(int)s->f]; /* round:<n>, n = 0..9 (checked at load) */
                v.x = floor_d(v.x * p10 + 0.5) / p10;
                reparse(&v, 12, v.x);
            }
            break;
        case XF_NA_LE:
            if (to_num(&v) == 0 && v.x <= s->f)
                v.t = JT_NULL;
            break;
        case XF_NA_GE:
            if (to_num(&v) == 0 && v.x >= s->f)
                v.t = JT_NULL;
            break;
        case XF_NEG_IF:
            if (to_num(&v) == 0 && cond_holds(d->text, &s->c, l))
                v.x = -v.x;
            break;
        case XF_ENUM:
            step_enum(d->text, s, &v);
            break;
        case XF_B64: {
            unsigned char tmp[VAL_MAX * 2];
            const char *src = v.raw ? v.raw : v.s;
            size_t sn = v.raw ? v.rawn : strlen(v.s);
            int n = b64_decode(src, sn, tmp, sizeof tmp);
            if (n < 0)
                v.t = JT_NULL;
            else {
                set_str(v.s, sizeof v.s, (const char *)tmp, (size_t)n);
                v.t = JT_STR;
            }
            break;
        }
        }
        v.raw = NULL;
    }

    if (v.t == JT_NUM && finite_d(v.x)) {
        out->t = JT_NUM;
        fmt_num(v.x, out->s, sizeof out->s);
    } else if (v.t == JT_STR) {
        out->t = JT_STR;
        scopy(out->s, sizeof out->s, v.s, (size_t)-1);
    } else {
        out->t = JT_NULL;
    }
    return 0;
}

const char *map_kind(const struct sensor_meta *s)
{
    return s->binary ? "binary_sensor" : "sensor";
}

const char *map_state_class(const struct map *m, const struct sensor_meta *s)
{
    const struct sensor_def *d = &m->d[s->first_def];
    int k = d->steps[d->nsteps - 1].k;
    if (s->binary || s->is_enum || k == XF_BOOL || k == XF_B64 || !s->unit[0])
        return NULL;
    if (strcmp(s->device_class, "enum") == 0)
        return NULL;
    if (strstr(s->id, "odometer") || strstr(s->id, "total_distance"))
        return "total_increasing";
    return "measurement";
}

void map_enum_options(const struct map *m, const struct sensor_meta *s,
                      void (*fn)(void *ctx, const char *opt), void *ctx)
{
    const struct sensor_def *d = &m->d[s->first_def];
    const struct step *st = &d->steps[d->nsteps - 1];
    size_t p, end;
    char seen[32][VAL_MAX];
    int nseen = 0, i;
    if (st->k != XF_ENUM)
        return;
    p = st->c.off;
    end = (size_t)st->c.off + st->c.len;
    while (p < end) {
        const char *comma = memchr(d->text + p, ',', end - p), *eq;
        size_t n = comma ? (size_t)(comma - (d->text + p)) : end - p;
        eq = memchr(d->text + p, '=', n);
        if (eq) {
            char opt[VAL_MAX];
            int dup = 0;
            set_str(opt, sizeof opt, eq + 1, n - (size_t)(eq - (d->text + p)) - 1);
            for (i = 0; i < nseen; i++)
                if (strcmp(seen[i], opt) == 0)
                    dup = 1;
            if (!dup && nseen < 32) {
                scopy(seen[nseen++], VAL_MAX, opt, (size_t)-1);
                fn(ctx, opt);
            }
        }
        p += n + 1;
    }
}

int value_truth(const struct value *v)
{
    static const char *const on[] = {"true", "1", "on", "ON", "On"};
    static const char *const off[] = {"false", "0", "off", "OFF", "Off"};
    size_t i;
    if (v->t == JT_NUM)
        return strtod(v->s, NULL) != 0;
    if (v->t != JT_STR && v->t != JT_BOOL)
        return -1;
    for (i = 0; i < 5; i++) {
        if (strcmp(v->s, on[i]) == 0)
            return 1;
        if (strcmp(v->s, off[i]) == 0)
            return 0;
    }
    return -1;
}
