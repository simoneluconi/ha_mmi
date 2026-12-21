/* hamib: minimal HTTP/1.1 request formatting and response parsing (pure functions). */
#ifndef HAMIB_HTTP_H
#define HAMIB_HTTP_H

#include <stddef.h>

struct http_resp {
    int status;
    size_t body_off;           /* body start in the buffer (after decoding: contiguous) */
    size_t body_len;
    size_t total;              /* bytes of the whole response (head + raw body) */
    int conn_close;            /* server said Connection: close (or HTTP/1.0 / read to EOF) */
};

/* Request head for POST with a JSON body. keepalive selects Connection: keep-alive|close.
 * Returns length or -1. */
int http_request_head(char *buf, size_t sz, const char *host, const char *port, const char *path,
                      const char *bearer, size_t body_len, int keepalive);
/* Parse a response held in buf[0..len). eof: the peer closed the connection.
 * Returns 1 when complete (chunked bodies are decoded in place), 0 if more data is needed,
 * -1 if malformed. */
int http_parse(char *buf, size_t len, int eof, struct http_resp *r);

#endif
