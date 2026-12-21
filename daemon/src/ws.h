/* hamib: RFC 6455 framing helpers (client side) and the tunnel mux header. Pure functions. */
#ifndef HAMIB_WS_H
#define HAMIB_WS_H

#include <stddef.h>

enum { WS_CONT = 0x0, WS_TEXT = 0x1, WS_BIN = 0x2, WS_CLOSE = 0x8, WS_PING = 0x9, WS_PONG = 0xA };

/* tunnel mux ops (first payload byte; then a big-endian 16-bit channel id) */
enum { MUX_OPEN = 0x01, MUX_DATA = 0x02, MUX_CLOSE = 0x03, MUX_OPEN_OK = 0x04, MUX_OPEN_FAIL = 0x05 };

/* Encode one masked client frame (FIN set). hdr (op/channel) is prepended to the payload
 * when hdr_len > 0. Returns the frame length or -1 if it does not fit. */
int ws_encode(unsigned char *out, size_t osz, int opcode, const unsigned char *hdr, size_t hdr_len,
              const unsigned char *payload, size_t n, const unsigned char mask[4]);
/* Decode one frame at buf (unmasks in place). Returns bytes consumed (>0), 0 = need more data,
 * -1 = protocol error or payload larger than maxpayload. */
int ws_decode(unsigned char *buf, size_t len, size_t maxpayload, int *fin, int *opcode,
              unsigned char **payload, size_t *plen);
/* Sec-WebSocket-Accept for a key. 0 on success. */
int ws_accept(const char *key, char *out, size_t osz);

#endif
