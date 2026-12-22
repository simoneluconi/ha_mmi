/*
 * hamib: "Reboot MMI" (command reboot_mmi): guards, rate limit and the one fixed command that
 * reboots the head unit.
 *
 * The reboot is the method M.I.B. uses, run on the MMX:
 *     sync; on -f rcc /usr/apps/mib2_ioc_flash reboot
 * mib2_ioc_flash also has updateApp, updateAppNow, updateBolo and updateBoloNow, which FLASH the
 * IOC, and any argument that starts with those words flashes. So the argv is a compile-time
 * constant (reboot_argv), nothing from a command ever reaches it, there is no shell, and the
 * program is started with execv. Never used: fastReboot, QNX shutdown, /dev/ooc/reset,
 * /dev/ooc/lp.
 */
#ifndef HAMIB_REBOOT_H
#define HAMIB_REBOOT_H

#include <stddef.h>

#define REBOOT_MAX_AGE_S 60     /* refuse a command queued longer ago than this */
#define REBOOT_MIN_GAP_S 600    /* at most one reboot per 10 minutes */
#define REBOOT_ACK_WINDOW_S 20  /* deliver the ack within this time, else no reboot */

/* Paths on the unit (as seen from the MMX), below reboot_root() */
#define REBOOT_ON_PATH "/bin/on"
#define REBOOT_TOOL_PATH "/net/rcc/usr/apps/mib2_ioc_flash"
#define REBOOT_MARKER_DIR "/net/rcc/dev/shmem"

/* {"on", "-f", "rcc", "/usr/apps/mib2_ioc_flash", "reboot", NULL}: the only argv hamib runs. */
extern const char *const reboot_argv[];

/* Prefix for the paths above. Always "" in the QNX build. Host builds (tests) take it from the
 * environment variable HAMIB_REBOOT_ROOT, so the e2e tests can fake the tool and the markers;
 * the argv stays the same. */
const char *reboot_root(void);

/* Refusal reason for a command of this age/ttl (-1 = field missing), or NULL if fresh. */
const char *reboot_stale(int age_s, int ttl_s, char *why, size_t n);

/* The unit-side checks: no flash/backup marker (*.mib in REBOOT_MARKER_DIR), /bin/on and the
 * tool present. 0 = go, else -1 with the reason in why. */
int reboot_preflight(const char *root, char *why, size_t n);

/* Rate-limit record (reboot.dat): the daemon boot counter and the uptime at the reboot. The
 * unit's clock reads 1970, so time across a reboot is a lower bound from these two. */
struct reboot_mark {
    int valid;
    unsigned boot;
    unsigned uptime_s;
    char id[64];
};
int reboot_mark_load(const char *path, struct reboot_mark *m);
int reboot_mark_save(const char *path, unsigned boot, unsigned uptime_s, const char *id);
/* Seconds still to wait before another reboot is allowed (0 = allowed now). */
unsigned reboot_wait_s(const struct reboot_mark *m, unsigned boot, unsigned uptime_s);

/* sync (x3), then start root + REBOOT_ON_PATH with reboot_argv in a detached grandchild (own
 * session, fds closed, stdio on /dev/null). 0 when the exec succeeded, else -1 with err. */
int reboot_exec(const char *root, char *err, size_t n);

#endif
