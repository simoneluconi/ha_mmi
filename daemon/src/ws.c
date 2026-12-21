/* hamib: RFC 6455 framing helpers (client side). */
#include "ws.h"
#include "util.h"

#include <stdio.h>
#include <string.h>

#include "mbedtls/sha1.h"

int ws_encode(unsigned char *out, size_t osz, int opcode, const unsigned char *hdr, size_t hdr_len,
              const unsigned char *payload, size_t n, const unsigned char mask[4])
{
    size_t total = hdr_len + n, h = 2, i;
    if (total < 126)
        h = 2;
    else if (total < 65536)
        h = 4;
    else
        h = 10;
    if (h + 4 + total > osz)
        return -1;
    out[0] = (unsigned char)(0x80 | (opcode & 0x0f));
    if (total < 126) {
        out[1] = (unsigned char)(0x80 | total);
    } else if (total < 65536) {
        out[1] = 0x80 | 126;
        out[2] = (unsigned char)(total >> 8);
        out[3] = (unsigned char)total;
    } else {
        int k;
        out[1] = 0x80 | 127;
        for (k = 0; k < 8; k++)
            out[2 + k] = (unsigned char)((unsigned long long)total >> (56 - 8 * k));
    }
    memcpy(out + h, mask, 4);
    h += 4;
    for (i = 0; i < hdr_len; i++)
        out[h + i] = hdr[i] ^ mask[i & 3];
    for (i = 0; i < n; i++)
        out[h + hdr_len + i] = payload[i] ^ mask[(hdr_len + i) & 3];
    return (int)(h + total);
}

int ws_decode(unsigned char *buf, size_t len, size_t maxpayload, int *fin, int *opcode,
              unsigned char **payload, size_t *plen)
{
    size_t h = 2, n, i;
    int masked;
    if (len < 2)
        return 0;
    if (buf[0] & 0x70)
        return -1; /* RSV bits: no extensions negotiated */
    *fin = (buf[0] & 0x80) != 0;
    *opcode = buf[0] & 0x0f;
    masked = (buf[1] & 0x80) != 0;
    n = buf[1] & 0x7f;
    if (n == 126) {
        if (len < 4)
            return 0;
        n = ((size_t)buf[2] << 8) | buf[3];
        h = 4;
    } else if (n == 127) {
        unsigned long long v = 0;
        int k;
        if (len < 10)
            return 0;
        for (k = 0; k < 8; k++)
            v = (v << 8) | buf[2 + k];
        if (v > maxpayload)
            return -1;
        n = (size_t)v;
        h = 10;
    }
    if (n > maxpayload)
        return -1;
    if (*opcode >= 0x8 && (n > 125 || !*fin))
        return -1; /* control frames: short and unfragmented */
    if (masked)
        h += 4;
    if (len < h + n)
        return 0;
    if (masked) {
        const unsigned char *m = buf + h - 4;
        for (i = 0; i < n; i++)
            buf[h + i] ^= m[i & 3];
    }
    *payload = buf + h;
    *plen = n;
    return (int)(h + n);
}

int ws_accept(const char *key, char *out, size_t osz)
{
    static const char guid[] = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    char cat[128];
    unsigned char sha[20];
    int n = snprintf(cat, sizeof cat, "%s%s", key, guid);
    if (n < 0 || (size_t)n >= sizeof cat)
        return -1;
    if (mbedtls_sha1((const unsigned char *)cat, (size_t)n, sha) != 0)
        return -1;
    return b64_encode(sha, sizeof sha, out, osz) < 0 ? -1 : 0;
}
