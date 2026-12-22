/* hamib: reboot_mmi guards, rate limit and the fixed reboot command. See reboot.h. */
#include "reboot.h"
#include "util.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

const char *const reboot_argv[] = {"on", "-f", "rcc", "/usr/apps/mib2_ioc_flash", "reboot", NULL};

/* flash.mib .. ambient.mib: M.I.B. creates them while it flashes or backs up the unit */
static const char *const k_markers[] = {"flash.mib", "backup.mib", "rccd.mib", "svm.mib",
                                        "vim.mib",   "ambient.mib"};

const char *reboot_root(void)
{
#if defined(__QNXNTO__)
    return "";
#else
    const char *r = getenv("HAMIB_REBOOT_ROOT");
    return r ? r : "";
#endif
}

const char *reboot_stale(int age_s, int ttl_s, char *why, size_t n)
{
    if (age_s < 0) {
        snprintf(why, n, "stale: no age_s in the command");
        return why;
    }
    if (age_s > REBOOT_MAX_AGE_S) {
        snprintf(why, n, "stale: queued %d s ago (max %d s)", age_s, REBOOT_MAX_AGE_S);
        return why;
    }
    if (ttl_s == 0) {
        snprintf(why, n, "stale: expired");
        return why;
    }
    return NULL;
}

static int path_under(char *out, size_t n, const char *root, const char *p1, const char *p2)
{
    int k = snprintf(out, n, "%s%s%s%s", root, p1, p2 ? "/" : "", p2 ? p2 : "");
    return k < 0 || (size_t)k >= n ? -1 : 0;
}

int reboot_preflight(const char *root, char *why, size_t n)
{
    char p[512];
    struct stat st;
    size_t i;
    for (i = 0; i < sizeof k_markers / sizeof k_markers[0]; i++) {
        if (path_under(p, sizeof p, root, REBOOT_MARKER_DIR, k_markers[i]) == 0 && stat(p, &st) == 0) {
            snprintf(why, n, "flash or backup in progress (%s)", k_markers[i]);
            return -1;
        }
    }
    if (path_under(p, sizeof p, root, REBOOT_ON_PATH, NULL) || stat(p, &st) != 0 ||
        !S_ISREG(st.st_mode) || access(p, X_OK) != 0) {
        snprintf(why, n, "reboot tool missing: %s", REBOOT_ON_PATH);
        return -1;
    }
    if (path_under(p, sizeof p, root, REBOOT_TOOL_PATH, NULL) || stat(p, &st) != 0 ||
        !S_ISREG(st.st_mode) || st.st_size <= 0) {
        snprintf(why, n, "reboot tool missing: %s", REBOOT_TOOL_PATH);
        return -1;
    }
    return 0;
}

/* reboot.dat:
 * hamib-reboot 1
 * boot <daemon boot counter>
 * uptime <s>
 * id <command id>
 */
int reboot_mark_load(const char *path, struct reboot_mark *m)
{
    size_t len;
    char *txt = read_file(path, 4096, &len), *p, *save = NULL;
    int have_boot = 0, have_up = 0, ok = 0;
    memset(m, 0, sizeof *m);
    if (!txt)
        return -1;
    for (p = strtok_r(txt, "\n", &save); p; p = strtok_r(NULL, "\n", &save)) {
        if (strcmp(p, "hamib-reboot 1") == 0) {
            ok = 1;
        } else if (ok && strncmp(p, "boot ", 5) == 0) {
            m->boot = (unsigned)strtoul(p + 5, NULL, 10);
            have_boot = 1;
        } else if (ok && strncmp(p, "uptime ", 7) == 0) {
            m->uptime_s = (unsigned)strtoul(p + 7, NULL, 10);
            have_up = 1;
        } else if (ok && strncmp(p, "id ", 3) == 0) {
            scopy(m->id, sizeof m->id, p + 3, (size_t)-1);
            sanitize(m->id);
        }
    }
    free(txt);
    m->valid = ok && have_boot && have_up;
    return m->valid ? 0 : -1;
}

int reboot_mark_save(const char *path, unsigned boot, unsigned uptime_s, const char *id)
{
    char buf[160];
    int k = snprintf(buf, sizeof buf, "hamib-reboot 1\nboot %u\nuptime %u\nid %.64s\n", boot, uptime_s, id);
    if (k < 0 || (size_t)k >= sizeof buf)
        return -1;
    mkdirs_for(path);
    return write_file_atomic(path, buf, (size_t)k);
}

/* Lower bound of the time since the recorded reboot request:
 *  - same daemon boot: uptime difference (CLOCK_MONOTONIC, one OS boot);
 *  - daemon boot = recorded + 1 (the first run after the reboot) or an unrelated boot counter
 *    (state.dat lost, random boot): if the uptime is below the recorded one the OS rebooted,
 *    and at least the current uptime has passed; otherwise only the difference is certain;
 *  - two or more daemon starts since (boot counter moved on by 2..999): allowed; a reboot loop
 *    needs a fresh command for every reboot, and each one passes the rule above. */
unsigned reboot_wait_s(const struct reboot_mark *m, unsigned boot, unsigned uptime_s)
{
    unsigned elapsed;
    if (!m->valid)
        return 0;
    if (boot != m->boot && boot != m->boot + 1 && boot - m->boot < 1000u)
        return 0;
    elapsed = uptime_s >= m->uptime_s ? uptime_s - m->uptime_s : uptime_s;
    return elapsed >= REBOOT_MIN_GAP_S ? 0 : REBOOT_MIN_GAP_S - elapsed;
}

int reboot_exec(const char *root, char *err, size_t n)
{
    char path[512];
    int pfd[2], st = 0, code = 0;
    ssize_t r;
    pid_t pid;
    struct pollfd pf;

    if (path_under(path, sizeof path, root, REBOOT_ON_PATH, NULL)) {
        snprintf(err, n, "path too long");
        return -1;
    }
    sync();
    sync();
    sync();
    if (pipe(pfd) != 0) {
        snprintf(err, n, "pipe: %s", strerror(errno));
        return -1;
    }
    fcntl(pfd[1], F_SETFD, FD_CLOEXEC); /* closes on a successful exec: EOF for the daemon */
    pid = fork();
    if (pid < 0) {
        snprintf(err, n, "fork: %s", strerror(errno));
        close(pfd[0]);
        close(pfd[1]);
        return -1;
    }
    if (pid == 0) {
        /* child: new session, then the grandchild runs the command; the child exits at once,
         * so the command is not a child of the daemon */
        pid_t g;
        close(pfd[0]);
        setsid();
        g = fork();
        if (g != 0) {
            if (g < 0) {
                int e = errno;
                ssize_t w = write(pfd[1], &e, sizeof e);
                (void)w;
            }
            _exit(g < 0 ? 1 : 0);
        }
        {
            struct sigaction sa;
            sigset_t none;
            int fd, maxfd = (int)sysconf(_SC_OPEN_MAX);
            memset(&sa, 0, sizeof sa);
            sa.sa_handler = SIG_DFL;
            sigaction(SIGPIPE, &sa, NULL);
            sigaction(SIGHUP, &sa, NULL);
            sigaction(SIGTERM, &sa, NULL);
            sigaction(SIGINT, &sa, NULL);
            sigemptyset(&none);
            sigprocmask(SIG_SETMASK, &none, NULL);
            if (maxfd <= 0 || maxfd > 1024)
                maxfd = 1024;
            for (fd = 3; fd < maxfd; fd++)
                if (fd != pfd[1])
                    close(fd);
            fd = open("/dev/null", O_RDWR);
            if (fd >= 0) {
                dup2(fd, 0);
                dup2(fd, 1);
                dup2(fd, 2);
                if (fd > 2)
                    close(fd);
            }
            execv(path, (char *const *)reboot_argv);
            {
                int e = errno;
                ssize_t w = write(pfd[1], &e, sizeof e);
                (void)w;
            }
            _exit(127);
        }
    }
    close(pfd[1]);
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR)
        ;
    /* EOF = exec succeeded; an int = errno of the failed fork/exec. Bounded wait. */
    pf.fd = pfd[0];
    pf.events = POLLIN;
    pf.revents = 0;
    r = 0;
    if (poll(&pf, 1, 5000) > 0)
        r = read(pfd[0], &code, sizeof code);
    else
        code = ETIMEDOUT;
    close(pfd[0]);
    if (r == (ssize_t)sizeof code || code) {
        snprintf(err, n, "cannot start %s: %s", REBOOT_ON_PATH, strerror(code));
        return -1;
    }
    if (!WIFEXITED(st) || WEXITSTATUS(st) != 0) {
        snprintf(err, n, "fork failed");
        return -1;
    }
    return 0;
}
