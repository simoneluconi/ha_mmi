/* hamib: static config file (key=value) and the runtime settings file written by the HMI. */
#ifndef HAMIB_CONF_H
#define HAMIB_CONF_H

#include <stddef.h>
#include <time.h>

#define HAMIB_DIR "/mnt/ota/app/hamib"
#define MAX_PINS 4

struct conf {
    /* HA side */
    char push_url[512];
    char car_token[128];
    char car_id[64];
    /* parsed from push_url */
    char host[256];
    char port[8];
    char path[256];
    char server_ip[64];        /* optional: skip DNS, connect here (SNI/verify still use host) */
    char ca_file[256];         /* optional PEM bundle replacing the built-in ISRG roots */
    unsigned char pins[MAX_PINS][32]; /* SHA-256 of SubjectPublicKeyInfo (leaf or intermediate) */
    int npins;

    /* data source */
    char dsi_host[64];
    int dsi_port;
    char map_path[256];
    char ignition_sensor[48];  /* "" = _ignition, else ignition */

    /* SSH tunnel (protocol v1.1) */
    char tunnel_path[256];     /* "" = push path with the last segment replaced by "tunnel" */
    int tunnel_target_port;
    int tunnel_idle_s;
    int tunnel_open_timeout_s;

    /* control socket: HA pokes the car to push at once (ignition on only) */
    int control;               /* 1 = open it while the ignition is on, 0 = never */
    char control_path[256];    /* "" = push path with the last segment replaced by "control" */
    int control_ping_s;        /* WebSocket ping interval; no frame for 2 pings + 10 s = dead */

    /* timing (seconds) */
    int interval_s;            /* default push interval while ignition on (server may change it) */
    int heartbeat_s;           /* push even without changes this often (0 = only on change) */
    int final_timeout_s;       /* ignition-off push window */
    int net_timeout_s;         /* normal push timeout */
    int first_push_delay_s;    /* gather values after start / ignition on before pushing */
    int dns_ttl_s;
    char dns_server[128];      /* "" = confstr(_CS_RESOLVE) / resolv.conf / 127.0.0.1 */
    int coalesce_ms;           /* push this long after the first fast change */
    int min_gap_ms;            /* minimum time between two push starts */
    int keepalive;             /* reuse the HTTPS connection while the ignition is on */
    int keepalive_idle_s;      /* close a kept connection after this long without pushes */
    int ignition_infer;        /* ignition_unknown=infer: report true while unknown + stream active */
    int ignition_grace_ms;     /* a first "off" (or one right after connecting) must persist this long */

    /* awake reporting: the MMI runs with the ignition off (settings.conf awake_reporting=1) */
    int awake_min_gap_s;       /* minimum time between two push starts while awake */
    int awake_heartbeat_s;     /* push without changes this often while awake */
    int awake_max_s;           /* stop reporting after this long awake in one ignition-off period */

    /* files */
    char state_path[256];      /* "" = no persistence */
    int state_save_s;
    char settings_path[256];
    char status_path[256];
    char messages_path[256];
    int messages_keep;
    char reboot_path[256];     /* reboot_mmi rate limit (last reboot); "" = not persisted */
    char location_path[256];   /* position written by the HMI module; "" = not read */
    int location_stale_s;      /* ts unchanged this long with the ignition on = stale (0 = never) */
    char extra_path[256];      /* AdBlue data written by the HMI module; "" = not read, no sensors */
    char log_path[256];
    long log_max;
    int log_level;

    int dry_run;               /* build pushes, log them, never touch the network */

    /* `hamib record` */
    char rec_dir[256];
    int rec_max_mb;            /* total cap per recording session */
    int rec_file_mb;           /* rotate size */
    int rec_min_free_mb;       /* stop when the card has less free space */
    char rec_pidfile[256];
};

/* Runtime settings (settings.conf), editable by the HMI page and `hamib enable|disable`. */
struct settings {
    int enabled;
    int send_location;
    int interval_s;            /* 0 = not set (use server suggestion) */
    int show_popups;
    int tunnel_allowed;
    int awake_reporting;       /* report while the MMI runs with the ignition off */
    time_t mtime;            /* change detection: mtime, size and inode (atomic */
    long size;                 /* rename gives a new inode even within one second) */
    unsigned long ino;
    int exists;
};

void conf_defaults(struct conf *c);
/* Returns 0, or -1 with a message in err. */
int conf_set(struct conf *c, const char *key, const char *val, char *err, size_t errsz);
int conf_load(struct conf *c, const char *path, char *err, size_t errsz);
/* Final checks after loading (URL parse etc.). */
int conf_finish(struct conf *c, char *err, size_t errsz);
int parse_url(const char *url, char *host, size_t hsz, char *port, size_t psz, char *path, size_t pathsz);

void settings_defaults(struct settings *s);
/* Parse settings text (key=value lines). */
void settings_parse(struct settings *s, const char *text);
/* Re-read if mtime changed. Returns 1 if (re)loaded or the file vanished, 0 if unchanged. */
int settings_check(struct settings *s, const char *path);
/* Set one key in the settings file atomically, keeping the other lines. 0 on success. */
int settings_write_key(const char *path, const char *key, const char *val);

#endif
