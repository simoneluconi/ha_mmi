/* hamib: logging to stderr or to a size-capped file (one rotation: <path>.1). */
#include "log.h"
#include "util.h"

#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int g_fd = 2;
static int g_level = LOG_INFO;
static long g_max;
static long g_size;
static char g_path[256];

static void reopen(void)
{
    struct stat st;
    if (g_fd > 2)
        close(g_fd);
    g_fd = open(g_path, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (g_fd < 0) {
        g_fd = 2;
        g_path[0] = 0;
        return;
    }
    g_size = fstat(g_fd, &st) == 0 ? (long)st.st_size : 0;
}

void log_open(const char *path, long max_bytes, int level)
{
    g_level = level;
    g_max = max_bytes;
    if (!path || !*path || strcmp(path, "-") == 0) {
        g_path[0] = 0;
        g_fd = 2;
        return;
    }
    scopy(g_path, sizeof g_path, path, (size_t)-1);
    reopen();
}

void log_close(void)
{
    if (g_fd > 2)
        close(g_fd);
    g_fd = 2;
}

int log_level(void)
{
    return g_level;
}

void log_msg(int level, const char *fmt, ...)
{
    static const char lv[] = "EWID";
    char buf[2560]; /* a whole HA message (2000 bytes) fits */
    int64_t ms = now_ms();
    int n;
    va_list ap;
    if (level > g_level)
        return;
    n = snprintf(buf, sizeof buf, "[%6lld.%03d] %c ", (long long)(ms / 1000), (int)(ms % 1000),
                 lv[level & 3]);
    va_start(ap, fmt);
    n += vsnprintf(buf + n, sizeof buf - (size_t)n - 1, fmt, ap);
    va_end(ap);
    if (n > (int)sizeof buf - 2) /* truncated: do not end on half a UTF-8 character */
        n = (int)utf8_cut(buf, sizeof buf - 2);
    buf[n++] = '\n';
    if (g_path[0] && g_max > 0 && g_size + n > g_max) {
        char old[300];
        snprintf(old, sizeof old, "%s.1", g_path);
        if (rename(g_path, old) == 0) {
            reopen();
        } else { /* QNX /dev/shmem (= /tmp): no rename(), start the file over */
            if (ftruncate(g_fd, 0) != 0) {
                close(g_fd);
                g_fd = open(g_path, O_WRONLY | O_CREAT | O_TRUNC | O_APPEND, 0644);
                if (g_fd < 0) {
                    g_fd = 2;
                    g_path[0] = 0;
                }
            }
            g_size = 0;
        }
    }
    if (write(g_fd, buf, (size_t)n) > 0)
        g_size += n;
}
