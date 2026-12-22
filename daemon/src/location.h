/*
 * hamib: GPS position from the location file of the HMI module (/tmp/hamib_location).
 *
 * The module (a separate project) writes one line, at most every 5 s, only when the position
 * changed and has a fix, atomically (temp file + rename, or an in-place rewrite on /dev/shmem):
 *   lat=<deg> lon=<deg> alt=<m> speed=<km/h> heading=<deg> state=<n> ts=<module ms> fix=1 ...\n
 * heading 65535 = invalid. Unknown keys are ignored. Pure logic plus one stat/read: unit-tested
 * on the host.
 */
#ifndef HAMIB_LOCATION_H
#define HAMIB_LOCATION_H

#include <stddef.h>
#include <time.h>

#define LOC_LINE_MAX 512     /* a longer file is not a location line */
#define LOC_REREAD_CHECKS 10 /* re-read after this many unchanged stats (in case a file system
                                does not update mtime on an in-place rewrite) */

enum {
    LOC_OK = 0,      /* usable fix in *f */
    LOC_UNCHANGED,   /* stat signature unchanged: not read */
    LOC_MISSING,     /* no file (send_location=0 on the module side, or no fix yet) */
    LOC_EMPTY,       /* empty file or blank line */
    LOC_TRUNCATED,   /* no final newline: being written, read again */
    LOC_MALFORMED,   /* not one line, too long, lat/lon/ts missing or not numbers */
    LOC_NOFIX,       /* fix is not 1 */
    LOC_RANGE,       /* |lat| > 90 or |lon| > 180 */
    LOC_ZERO         /* lat = lon = 0 (no position) */
};

struct loc_fix {
    double lat, lon;
    double speed_kmh;  /* < 0: not in the line or not a plausible number */
    double heading;    /* < 0: not in the line, 65535 (invalid) or out of 0..360 */
    char ts[24];       /* module timestamp (ms, digits): a new value = a new position */
};

/* Change detection: stat signature of the last complete read. Also used for the extra file
 * (extra.h). */
struct loc_src {
    int sig_valid;
    time_t mtime;
    long size;
    unsigned long ino;
    int unchanged;     /* stats with the same signature since the last read */
    time_t p_mtime;    /* signature of the read in progress (src_read -> src_done) */
    long p_size;
    unsigned long p_ino;
};

/* Parse the file content (n bytes): one line ending in '\n'. Returns LOC_OK or an error. */
int loc_parse(const char *buf, size_t n, struct loc_fix *f);
const char *loc_error(int rc);
/* stat the file; read and parse it only when mtime/size/inode changed (or after
 * LOC_REREAD_CHECKS unchanged stats). An empty or truncated read is not remembered, so the
 * next check reads again. */
int loc_check(struct loc_src *s, const char *path, struct loc_fix *f);
/* Forget the signature: the next check reads the file. */
void loc_src_reset(struct loc_src *s);
/* The stat part of loc_check, shared with the extra file: LOC_MISSING, LOC_UNCHANGED (same
 * signature, fewer than LOC_REREAD_CHECKS times in a row), or LOC_OK with the content in *buf
 * (at most max bytes + NUL, malloc'ed: the caller frees it). After parsing, src_done(s, 1)
 * remembers the signature, src_done(s, 0) (empty or truncated: being written) does not. */
int src_read(struct loc_src *s, const char *path, size_t max, char **buf, size_t *len);
void src_done(struct loc_src *s, int remember);
/* A JSON number with at most `decimals` decimals, trailing zeros removed ("45", "0.5"). */
void loc_fmt(double x, int decimals, char *out, size_t osz);

#endif
