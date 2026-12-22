/* hamib: small helpers (time, strings, base64, files). */
#ifndef HAMIB_UTIL_H
#define HAMIB_UTIL_H

#include <stddef.h>
#include <stdint.h>

#define HAMIB_VERSION "0.3.9"

/* Monotonic milliseconds since boot (CLOCK_MONOTONIC; the wall clock is unset on the unit). */
int64_t now_ms(void);
/* Monotonic seconds, used as "uptime" in the protocol and the status file. */
unsigned uptime_s(void);

/* Bounded copy of n bytes (or strlen if n == (size_t)-1); always NUL-terminates. When it
 * truncates, it backs off to a UTF-8 character boundary. */
void scopy(char *dst, size_t dstsz, const char *src, size_t n);
/* Length of s[0..n) without a UTF-8 sequence that is cut off at the end (n itself if the
 * last sequence is complete). For truncating text without splitting a character. */
size_t utf8_cut(const char *s, size_t n);
/* Trim ASCII whitespace in place; returns the start. */
char *trim(char *s);
/* Replace control characters with spaces (for log/file safety). */
void sanitize(char *s);

/* Base64 decode (standard alphabet, padding optional). Returns length or -1. */
int b64_decode(const char *in, size_t inlen, unsigned char *out, size_t outsz);
/* Base64 encode. Returns length (excluding NUL) or -1 if it does not fit. */
int b64_encode(const unsigned char *in, size_t inlen, char *out, size_t outsz);

/* Read a whole file into a malloc'ed NUL-terminated buffer (max bytes). NULL on error. */
char *read_file(const char *path, size_t max, size_t *len);
/* Write data to path atomically (path.tmp + rename). If rename() fails (QNX /dev/shmem, which
 * is /tmp on the unit, does not support it) the file is written in place; logged once. */
int write_file_atomic(const char *path, const char *data, size_t len);
/* mkdir -p for the directory part of path (best effort). */
void mkdirs_for(const char *path);

#endif
