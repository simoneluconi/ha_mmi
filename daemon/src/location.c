/* hamib: location file of the HMI module. See location.h. */
#include "location.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static int num(const char *s, size_t n, double *out)
{
    char tmp[48], *end;
    if (n == 0 || n >= sizeof tmp)
        return -1;
    memcpy(tmp, s, n);
    tmp[n] = 0;
    *out = strtod(tmp, &end);
    if (*end || *out != *out) /* trailing junk, NaN */
        return -1;
    return 0;
}

static int key_is(const char *k, size_t kn, const char *name)
{
    return strlen(name) == kn && memcmp(k, name, kn) == 0;
}

int loc_parse(const char *buf, size_t n, struct loc_fix *f)
{
    const char *p, *end;
    int have_lat = 0, have_lon = 0, have_ts = 0, fix = 0, tokens = 0;
    double lat = 0, lon = 0, x;

    memset(f, 0, sizeof *f);
    f->speed_kmh = f->heading = -1;
    if (n == 0)
        return LOC_EMPTY;
    if (buf[n - 1] != '\n')
        return LOC_TRUNCATED;
    if (n > LOC_LINE_MAX)
        return LOC_MALFORMED;
    end = buf + n - 1;
    if (end > buf && end[-1] == '\r')
        end--;
    if (memchr(buf, '\n', (size_t)(end - buf)) || memchr(buf, 0, (size_t)(end - buf)))
        return LOC_MALFORMED; /* more than one line, or binary */

    for (p = buf; p < end;) {
        const char *k, *eq, *v;
        size_t kn, vn;
        while (p < end && (*p == ' ' || *p == '\t'))
            p++;
        if (p >= end)
            break;
        k = p;
        while (p < end && *p != ' ' && *p != '\t')
            p++;
        tokens++;
        eq = memchr(k, '=', (size_t)(p - k));
        if (!eq)
            continue; /* not key=value: ignored like unknown keys */
        kn = (size_t)(eq - k);
        v = eq + 1;
        vn = (size_t)(p - v);
        if (key_is(k, kn, "lat")) {
            if (num(v, vn, &lat))
                return LOC_MALFORMED;
            have_lat = 1;
        } else if (key_is(k, kn, "lon")) {
            if (num(v, vn, &lon))
                return LOC_MALFORMED;
            have_lon = 1;
        } else if (key_is(k, kn, "ts")) {
            size_t i;
            if (vn == 0 || vn >= sizeof f->ts)
                return LOC_MALFORMED;
            for (i = 0; i < vn; i++)
                if (v[i] < '0' || v[i] > '9')
                    return LOC_MALFORMED;
            memcpy(f->ts, v, vn);
            f->ts[vn] = 0;
            have_ts = 1;
        } else if (key_is(k, kn, "fix")) {
            fix = vn == 1 && v[0] == '1';
        } else if (key_is(k, kn, "speed")) {
            /* optional: an implausible value is left out, the position still counts */
            f->speed_kmh = num(v, vn, &x) == 0 && x >= 0 && x <= 500 ? x : -1;
        } else if (key_is(k, kn, "heading")) {
            f->heading = num(v, vn, &x) == 0 && x >= 0 && x <= 360 ? x : -1; /* 65535 = invalid */
        }
    }
    if (!tokens)
        return LOC_EMPTY;
    if (!fix)
        return LOC_NOFIX;
    if (!have_lat || !have_lon || !have_ts)
        return LOC_MALFORMED;
    if (!(lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180))
        return LOC_RANGE;
    if (lat == 0 && lon == 0)
        return LOC_ZERO;
    f->lat = lat;
    f->lon = lon;
    return LOC_OK;
}

const char *loc_error(int rc)
{
    switch (rc) {
    case LOC_OK: return "ok";
    case LOC_UNCHANGED: return "unchanged";
    case LOC_MISSING: return "no file";
    case LOC_EMPTY: return "empty";
    case LOC_TRUNCATED: return "truncated line (no final newline)";
    case LOC_MALFORMED: return "malformed (lat, lon and ts required)";
    case LOC_NOFIX: return "no fix (fix is not 1)";
    case LOC_RANGE: return "lat/lon out of range";
    case LOC_ZERO: return "lat=0 lon=0";
    }
    return "?";
}

void loc_src_reset(struct loc_src *s)
{
    memset(s, 0, sizeof *s);
}

int src_read(struct loc_src *s, const char *path, size_t max, char **buf, size_t *len)
{
    struct stat st;
    *buf = NULL;
    *len = 0;
    if (stat(path, &st) != 0) {
        s->sig_valid = 0;
        return LOC_MISSING;
    }
    if (s->sig_valid && st.st_mtime == s->mtime && (long)st.st_size == s->size &&
        (unsigned long)st.st_ino == s->ino && ++s->unchanged < LOC_REREAD_CHECKS)
        return LOC_UNCHANGED;
    s->unchanged = 0;
    *buf = read_file(path, max, len);
    if (!*buf) { /* removed between stat and open */
        s->sig_valid = 0;
        return LOC_MISSING;
    }
    s->p_mtime = st.st_mtime;
    s->p_size = (long)st.st_size;
    s->p_ino = (unsigned long)st.st_ino;
    return LOC_OK;
}

void src_done(struct loc_src *s, int remember)
{
    s->sig_valid = remember; /* not remembered: caught mid-rewrite, read again next check */
    if (remember) {
        s->mtime = s->p_mtime;
        s->size = s->p_size;
        s->ino = s->p_ino;
    }
}

int loc_check(struct loc_src *s, const char *path, struct loc_fix *f)
{
    char *buf;
    size_t len;
    int rc = src_read(s, path, LOC_LINE_MAX + 1, &buf, &len);
    if (rc != LOC_OK)
        return rc;
    rc = loc_parse(buf, len, f);
    free(buf);
    src_done(s, rc != LOC_EMPTY && rc != LOC_TRUNCATED);
    return rc;
}

void loc_fmt(double x, int decimals, char *out, size_t osz)
{
    char *dot;
    snprintf(out, osz, "%.*f", decimals, x);
    dot = strchr(out, '.');
    if (dot) {
        char *e = out + strlen(out);
        while (e > dot + 1 && e[-1] == '0')
            e--;
        if (e == dot + 1)
            e = dot;
        *e = 0;
    }
    if (strcmp(out, "-0") == 0)
        scopy(out, osz, "0", (size_t)-1);
}
