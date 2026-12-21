/* hamib: small helpers (time, strings, base64, files). */
#include "util.h"
#include "log.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

int64_t now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

unsigned uptime_s(void)
{
    return (unsigned)(now_ms() / 1000);
}

size_t utf8_cut(const char *s, size_t n)
{
    size_t j = n, len;
    unsigned char b;
    /* back over up to 3 continuation bytes to the start of the last sequence */
    while (j > 0 && n - j < 3 && ((unsigned char)s[j - 1] & 0xC0) == 0x80)
        j--;
    if (j == 0)
        return n;
    b = (unsigned char)s[j - 1];
    if (b < 0xC0)
        return n; /* ASCII (or a stray continuation byte): nothing to cut */
    len = b >= 0xF0 ? 4 : b >= 0xE0 ? 3 : 2;
    return j - 1 + len > n ? j - 1 : n;
}

void scopy(char *dst, size_t dstsz, const char *src, size_t n)
{
    if (!dstsz)
        return;
    if (!src)
        src = "";
    if (n == (size_t)-1)
        n = strlen(src);
    if (n >= dstsz)
        n = utf8_cut(src, dstsz - 1); /* truncated: never split a UTF-8 sequence */
    memcpy(dst, src, n);
    dst[n] = 0;
}

char *trim(char *s)
{
    char *e;
    while (*s && isspace((unsigned char)*s))
        s++;
    e = s + strlen(s);
    while (e > s && isspace((unsigned char)e[-1]))
        *--e = 0;
    return s;
}

void sanitize(char *s)
{
    for (; *s; s++)
        if ((unsigned char)*s < 0x20 || *s == 0x7f)
            *s = ' ';
}

static int b64v(int c)
{
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+' || c == '-') return 62;
    if (c == '/' || c == '_') return 63;
    return -1;
}

int b64_decode(const char *in, size_t inlen, unsigned char *out, size_t outsz)
{
    unsigned acc = 0;
    int bits = 0;
    size_t o = 0, i;
    for (i = 0; i < inlen; i++) {
        int v;
        if (in[i] == '=')
            break;
        v = b64v((unsigned char)in[i]);
        if (v < 0)
            return -1;
        acc = (acc << 6) | (unsigned)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (o >= outsz)
                return -1;
            out[o++] = (unsigned char)(acc >> bits);
        }
    }
    return (int)o;
}

int b64_encode(const unsigned char *in, size_t inlen, char *out, size_t outsz)
{
    static const char tab[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t need = ((inlen + 2) / 3) * 4, i, o = 0;
    if (need + 1 > outsz)
        return -1;
    for (i = 0; i < inlen; i += 3) {
        unsigned v = (unsigned)in[i] << 16;
        if (i + 1 < inlen) v |= (unsigned)in[i + 1] << 8;
        if (i + 2 < inlen) v |= in[i + 2];
        out[o++] = tab[(v >> 18) & 63];
        out[o++] = tab[(v >> 12) & 63];
        out[o++] = i + 1 < inlen ? tab[(v >> 6) & 63] : '=';
        out[o++] = i + 2 < inlen ? tab[v & 63] : '=';
    }
    out[o] = 0;
    return (int)o;
}

char *read_file(const char *path, size_t max, size_t *len)
{
    FILE *f = fopen(path, "rb");
    char *buf;
    size_t n;
    if (!f)
        return NULL;
    buf = malloc(max + 1);
    if (!buf) {
        fclose(f);
        return NULL;
    }
    n = fread(buf, 1, max, f);
    fclose(f);
    buf[n] = 0;
    if (len)
        *len = n;
    return buf;
}

static int write_all_to(const char *path, const char *data, size_t len)
{
    size_t off = 0;
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0)
        return -1;
    while (off < len) {
        ssize_t w = write(fd, data + off, len - off);
        if (w < 0) {
            if (errno == EINTR)
                continue;
            close(fd);
            return -1;
        }
        off += (size_t)w;
    }
    return close(fd);
}

int write_file_atomic(const char *path, const char *data, size_t len)
{
    static int rename_warned;
    char tmp[512];
    if (snprintf(tmp, sizeof tmp, "%s.tmp", path) >= (int)sizeof tmp)
        return -1;
    if (write_all_to(tmp, data, len) != 0) {
        unlink(tmp);
        /* cannot even create the temp file: try in place before giving up */
        if (write_all_to(path, data, len) == 0)
            return 0;
        if (!rename_warned++)
            LOGW("cannot write %s: %s", path, strerror(errno));
        return -1;
    }
    if (rename(tmp, path) == 0)
        return 0;
    /* QNX /dev/shmem (= /tmp on the unit) does not support rename(): write in place */
    if (!rename_warned++)
        LOGW("rename(%s) failed (%s): writing files in place from now on where needed", tmp,
             strerror(errno));
    unlink(tmp);
    return write_all_to(path, data, len);
}

void mkdirs_for(const char *path)
{
    char d[512];
    char *p;
    scopy(d, sizeof d, path, (size_t)-1);
    p = strrchr(d, '/');
    if (!p || p == d)
        return;
    *p = 0;
    for (p = d + 1; *p; p++) {
        if (*p == '/') {
            *p = 0;
            mkdir(d, 0755);
            *p = '/';
        }
    }
    mkdir(d, 0755);
}
