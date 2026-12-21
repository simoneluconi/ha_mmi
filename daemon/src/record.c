/*
 * hamib: raw DSITracer recorder for test drives.
 *
 * Writes every tracer line, prefixed with the monotonic uptime in ms, to
 *   <dir>/T<bbbb><nnn>.TXT     (bbbb = recorder boot counter mod 10000, nnn = file index)
 * 8.3 names because the target is the FAT32 M.I.B. SD card. Files are written in place
 * (no rename tricks), flushed + fsync'ed at least every 2 s. Rotates at rec_file_mb,
 * stops at rec_max_mb total or when the card has less than rec_min_free_mb free.
 * Status: <dir>/RECSTAT.TXT. Boot counter: <dir>/RECBOOT.TXT. PID file: rec_pidfile.
 * No power requests of any kind: when the unit powers down the process simply dies.
 */
#include "record.h"
#include "util.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

#define REC_BUF (64 * 1024)
#define LINE_MAX_REC (64 * 1024)

static volatile sig_atomic_t g_rec_stop;

static void rec_signal(int sig)
{
    (void)sig;
    g_rec_stop = 1;
}

struct rec {
    const struct conf *c;
    char dir[256];
    unsigned boot;
    int fileno_;
    int fd;
    long long file_bytes;
    long long total_bytes;
    long lines;
    int64_t last_line_ms;
    char out[REC_BUF];
    size_t olen;
    char line[LINE_MAX_REC];
    size_t llen;
    int64_t last_flush;
    int64_t last_space_check;
    char state[48];
    char cur[300];
};

static long long free_bytes(const char *dir)
{
    struct statvfs v;
    if (statvfs(dir, &v) != 0)
        return -1;
    return (long long)v.f_bavail * (long long)(v.f_frsize ? v.f_frsize : v.f_bsize);
}

/* Small files are rewritten in place (FAT: no rename). */
static void write_small(const char *path, const char *s)
{
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0)
        return;
    if (write(fd, s, strlen(s)) < 0) {
        /* best effort */
    }
    fsync(fd);
    close(fd);
}

static void write_status(struct rec *r)
{
    char p[300], s[600];
    snprintf(p, sizeof p, "%s/RECSTAT.TXT", r->dir);
    snprintf(s, sizeof s,
             "state=%s\nfile=%s\nboot=%u\nfiles=%d\nbytes=%lld\nlines=%ld\nlast_line_uptime_ms=%lld\n"
             "uptime_ms=%lld\nversion=%s\n",
             r->state, r->cur, r->boot, r->fileno_, r->total_bytes, r->lines,
             (long long)r->last_line_ms, (long long)now_ms(), HAMIB_VERSION);
    write_small(p, s);
}

static int flush_out(struct rec *r)
{
    size_t off = 0;
    while (off < r->olen && r->fd >= 0) {
        ssize_t w = write(r->fd, r->out + off, r->olen - off);
        if (w < 0) {
            if (errno == EINTR)
                continue;
            scopy(r->state, sizeof r->state, "stopped_write_error", (size_t)-1);
            return -1;
        }
        off += (size_t)w;
    }
    r->olen = 0;
    if (r->fd >= 0)
        fsync(r->fd);
    r->last_flush = now_ms();
    write_status(r);
    return 0;
}

static int open_next(struct rec *r)
{
    if (r->fd >= 0) {
        flush_out(r);
        close(r->fd);
        r->fd = -1;
    }
    r->fileno_++;
    if (r->fileno_ > 999) {
        scopy(r->state, sizeof r->state, "stopped_too_many_files", (size_t)-1);
        return -1;
    }
    snprintf(r->cur, sizeof r->cur, "%s/T%04u%03d.TXT", r->dir, r->boot % 10000, r->fileno_);
    r->fd = open(r->cur, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (r->fd < 0) {
        fprintf(stderr, "hamib record: cannot create %s: %s\n", r->cur, strerror(errno));
        scopy(r->state, sizeof r->state, "stopped_open_error", (size_t)-1);
        return -1;
    }
    r->file_bytes = 0;
    return 0;
}

/* Returns -1 when recording must stop. */
static int check_limits(struct rec *r, int force)
{
    int64_t now = now_ms();
    if (r->total_bytes >= (long long)r->c->rec_max_mb * 1024 * 1024) {
        scopy(r->state, sizeof r->state, "stopped_cap", (size_t)-1);
        return -1;
    }
    if (force || now - r->last_space_check > 10000) {
        long long fb = free_bytes(r->dir);
        r->last_space_check = now;
        if (fb >= 0 && fb < (long long)r->c->rec_min_free_mb * 1024 * 1024) {
            scopy(r->state, sizeof r->state, "stopped_disk_full", (size_t)-1);
            return -1;
        }
    }
    return 0;
}

static int emit(struct rec *r, const char *s, size_t n)
{
    if (r->olen + n > sizeof r->out && flush_out(r))
        return -1;
    if (n > sizeof r->out) { /* cannot happen with LINE_MAX_REC == REC_BUF, but be safe */
        n = sizeof r->out;
    }
    memcpy(r->out + r->olen, s, n);
    r->olen += n;
    r->file_bytes += (long long)n;
    r->total_bytes += (long long)n;
    return 0;
}

static int emit_line(struct rec *r, const char *s, size_t n)
{
    char pre[32];
    int pn;
    int64_t ms = now_ms();
    while (n && (s[n - 1] == '\r' || s[n - 1] == '\n'))
        n--;
    pn = snprintf(pre, sizeof pre, "%lld ", (long long)ms);
    if (emit(r, pre, (size_t)pn) || emit(r, s, n) || emit(r, "\n", 1))
        return -1;
    r->lines++;
    r->last_line_ms = ms;
    if (r->file_bytes >= (long long)r->c->rec_file_mb * 1024 * 1024) {
        if (check_limits(r, 1) || open_next(r))
            return -1;
    }
    return 0;
}

static int connect_dsi(const struct conf *c)
{
    struct sockaddr_in sin;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return -1;
    memset(&sin, 0, sizeof sin);
    sin.sin_family = AF_INET;
    sin.sin_port = htons((unsigned short)c->dsi_port);
    if (inet_pton(AF_INET, c->dsi_host, &sin.sin_addr) != 1 ||
        connect(fd, (struct sockaddr *)&sin, sizeof sin) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static pid_t read_pid(const char *path)
{
    char *s = read_file(path, 64, NULL);
    pid_t p = s ? (pid_t)atol(s) : 0;
    free(s);
    return p;
}

int record_stop(const struct conf *c)
{
    pid_t p = read_pid(c->rec_pidfile);
    int i;
    if (p <= 0 || kill(p, 0) != 0) {
        fprintf(stderr, "hamib record: not running\n");
        unlink(c->rec_pidfile);
        return 1;
    }
    kill(p, SIGTERM);
    /* the recorder removes its pid file on exit (a zombie would still answer kill(p, 0)) */
    for (i = 0; i < 50 && kill(p, 0) == 0 && access(c->rec_pidfile, F_OK) == 0; i++)
        poll(NULL, 0, 100);
    if (kill(p, 0) == 0 && access(c->rec_pidfile, F_OK) == 0) {
        fprintf(stderr, "hamib record: pid %ld did not stop\n", (long)p);
        return 1;
    }
    printf("recorder stopped (pid %ld)\n", (long)p);
    return 0;
}

int record_main(const struct conf *c, const char *dir)
{
    static struct rec r;
    struct sigaction sa;
    char path[300], pidbuf[32];
    char *s;
    int dsi = -1, backoff = 0;
    int64_t next_try = 0;
    pid_t old;

    memset(&r, 0, sizeof r);
    r.c = c;
    r.fd = -1;
    scopy(r.dir, sizeof r.dir, dir ? dir : c->rec_dir, (size_t)-1);

    old = read_pid(c->rec_pidfile);
    if (old > 0 && old != getpid() && kill(old, 0) == 0) {
        fprintf(stderr, "hamib record: already running (pid %ld)\n", (long)old);
        return 1;
    }
    mkdir(r.dir, 0755);
    if (access(r.dir, W_OK) != 0) {
        fprintf(stderr, "hamib record: %s is not writable\n", r.dir);
        return 1;
    }
    snprintf(pidbuf, sizeof pidbuf, "%ld\n", (long)getpid());
    if (write_file_atomic(c->rec_pidfile, pidbuf, strlen(pidbuf)))
        fprintf(stderr, "hamib record: cannot write pid file %s\n", c->rec_pidfile);

    snprintf(path, sizeof path, "%s/RECBOOT.TXT", r.dir);
    s = read_file(path, 32, NULL);
    r.boot = (s ? (unsigned)strtoul(s, NULL, 10) : 0) + 1;
    free(s);
    snprintf(pidbuf, sizeof pidbuf, "%u\n", r.boot);
    write_small(path, pidbuf);

    memset(&sa, 0, sizeof sa);
    sa.sa_handler = rec_signal;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sa.sa_handler = SIG_IGN;
    sigaction(SIGPIPE, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    scopy(r.state, sizeof r.state, "waiting_stream", (size_t)-1);
    if (check_limits(&r, 1) == 0 && open_next(&r) == 0) {
        write_status(&r);
        printf("recording to %s (boot %u)\n", r.dir, r.boot);
        fflush(stdout);
        while (!g_rec_stop) {
            int64_t now = now_ms();
            struct pollfd p;
            int timeout = 2000;
            if (dsi < 0 && now >= next_try) {
                dsi = connect_dsi(c);
                if (dsi < 0) {
                    backoff = backoff ? (backoff * 2 > 30 ? 30 : backoff * 2) : 1;
                    next_try = now + (int64_t)backoff * 1000;
                    scopy(r.state, sizeof r.state, "waiting_stream", (size_t)-1);
                } else {
                    backoff = 0;
                    r.llen = 0;
                    scopy(r.state, sizeof r.state, "recording", (size_t)-1);
                }
                write_status(&r);
            }
            if (r.olen && now - r.last_flush >= 2000 && flush_out(&r))
                break;
            if (r.olen) {
                int64_t t = r.last_flush + 2000 - now;
                timeout = t < 0 ? 0 : (int)t;
            } else if (dsi < 0) {
                int64_t t = next_try - now;
                timeout = t < 0 ? 0 : t > 2000 ? 2000 : (int)t;
            }
            if (dsi >= 0) {
                p.fd = dsi;
                p.events = POLLIN;
                p.revents = 0;
                if (poll(&p, 1, timeout) > 0) {
                    char buf[8192];
                    ssize_t n = read(dsi, buf, sizeof buf), i;
                    if (n <= 0) {
                        if (n < 0 && errno == EINTR)
                            continue;
                        close(dsi);
                        dsi = -1;
                        next_try = now_ms() + 1000;
                        scopy(r.state, sizeof r.state, "waiting_stream", (size_t)-1);
                        continue;
                    }
                    for (i = 0; i < n; i++) {
                        if (buf[i] == '\n' || r.llen == sizeof r.line) {
                            if (emit_line(&r, r.line, r.llen))
                                goto done;
                            r.llen = 0;
                            if (buf[i] == '\n')
                                continue;
                        }
                        r.line[r.llen++] = buf[i];
                    }
                    if (check_limits(&r, 0))
                        break;
                }
            } else {
                poll(NULL, 0, timeout);
            }
        }
    }
done:
    if (g_rec_stop)
        scopy(r.state, sizeof r.state, "stopped", (size_t)-1);
    if (r.llen)
        emit_line(&r, r.line, r.llen);
    if (r.fd >= 0) {
        flush_out(&r);
        close(r.fd);
        r.fd = -1;
    }
    write_status(&r);
    if (dsi >= 0)
        close(dsi);
    if (read_pid(c->rec_pidfile) == getpid())
        unlink(c->rec_pidfile);
    printf("recorder %s: %ld lines, %lld bytes\n", r.state, r.lines, r.total_bytes);
    return strncmp(r.state, "stopped_", 8) == 0 && strcmp(r.state, "stopped_cap") != 0 &&
                   strcmp(r.state, "stopped_disk_full") != 0
               ? 1
               : 0;
}
