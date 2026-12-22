/* hamib: static config file (key=value) and the runtime settings file written by the HMI. */
#include "conf.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

void conf_defaults(struct conf *c)
{
    memset(c, 0, sizeof *c);
    scopy(c->car_id, sizeof c->car_id, "a4b9", (size_t)-1);
    scopy(c->dsi_host, sizeof c->dsi_host, "127.0.0.1", (size_t)-1);
    c->dsi_port = 1798;
    c->tunnel_target_port = 22;
    c->tunnel_idle_s = 600;
    c->tunnel_open_timeout_s = 15;
    c->control = 1;
    c->control_ping_s = 45;
    scopy(c->map_path, sizeof c->map_path, HAMIB_DIR "/ha_sensors.map", (size_t)-1);
    c->interval_s = 30;
    c->heartbeat_s = 60;
    c->final_timeout_s = 10;
    c->net_timeout_s = 20;
    c->first_push_delay_s = 5;
    c->dns_ttl_s = 600;
    c->coalesce_ms = 1500;
    c->min_gap_ms = 2000;
    c->keepalive = 1;
    c->keepalive_idle_s = 60;
    c->ignition_grace_ms = 3000;
    c->awake_min_gap_s = 10;
    c->awake_heartbeat_s = 120;
    c->awake_max_s = 1800;
    scopy(c->state_path, sizeof c->state_path, HAMIB_DIR "/state.dat", (size_t)-1);
    c->state_save_s = 300;
    scopy(c->settings_path, sizeof c->settings_path, HAMIB_DIR "/settings.conf", (size_t)-1);
    scopy(c->status_path, sizeof c->status_path, "/tmp/hamib_status", (size_t)-1);
    scopy(c->messages_path, sizeof c->messages_path, HAMIB_DIR "/messages.log", (size_t)-1);
    c->messages_keep = 50;
    scopy(c->reboot_path, sizeof c->reboot_path, HAMIB_DIR "/reboot.dat", (size_t)-1);
    scopy(c->location_path, sizeof c->location_path, "/tmp/hamib_location", (size_t)-1);
    c->location_stale_s = 600;
    scopy(c->extra_path, sizeof c->extra_path, "/tmp/hamib_extra", (size_t)-1);
    scopy(c->log_path, sizeof c->log_path, "/tmp/hamib.log", (size_t)-1);
    c->log_max = 256 * 1024;
    c->log_level = 2;
    scopy(c->rec_dir, sizeof c->rec_dir, "/fs/sda0/hamib_rec", (size_t)-1);
    c->rec_max_mb = 200;
    c->rec_file_mb = 5;
    c->rec_min_free_mb = 50;
    scopy(c->rec_pidfile, sizeof c->rec_pidfile, "/tmp/hamib_rec.pid", (size_t)-1);
}

static int set_int(int *dst, const char *val, int lo, int hi, char *err, size_t errsz, const char *key)
{
    char *end;
    long v = strtol(val, &end, 10);
    if (*val == 0 || *end != 0 || v < lo || v > hi) {
        snprintf(err, errsz, "%s: expected integer %d..%d, got '%s'", key, lo, hi, val);
        return -1;
    }
    *dst = (int)v;
    return 0;
}

static int parse_pins(struct conf *c, const char *val, char *err, size_t errsz)
{
    char buf[512];
    char *tok, *save = NULL;
    c->npins = 0;
    scopy(buf, sizeof buf, val, (size_t)-1);
    for (tok = strtok_r(buf, ", ", &save); tok; tok = strtok_r(NULL, ", ", &save)) {
        unsigned char tmp[48];
        if (c->npins >= MAX_PINS) {
            snprintf(err, errsz, "pin_sha256: at most %d pins", MAX_PINS);
            return -1;
        }
        if (b64_decode(tok, strlen(tok), tmp, sizeof tmp) != 32) {
            snprintf(err, errsz, "pin_sha256: '%s' is not base64 of a SHA-256", tok);
            return -1;
        }
        memcpy(c->pins[c->npins++], tmp, 32);
    }
    return 0;
}

#define STR(k, f) if (strcmp(key, k) == 0) { scopy(c->f, sizeof c->f, val, (size_t)-1); return 0; }
#define INT(k, f, lo, hi) if (strcmp(key, k) == 0) return set_int(&c->f, val, lo, hi, err, errsz, key);

int conf_set(struct conf *c, const char *key, const char *val, char *err, size_t errsz)
{
    STR("push_url", push_url)
    STR("car_token", car_token)
    STR("car_id", car_id)
    STR("server_ip", server_ip)
    STR("ca_file", ca_file)
    STR("dsi_host", dsi_host)
    INT("dsi_port", dsi_port, 1, 65535)
    STR("map", map_path)
    STR("map_path", map_path)
    STR("ignition_sensor", ignition_sensor)
    STR("tunnel_path", tunnel_path)
    INT("tunnel_target_port", tunnel_target_port, 1, 65535)
    INT("tunnel_idle_s", tunnel_idle_s, 10, 86400)
    INT("tunnel_open_timeout_s", tunnel_open_timeout_s, 3, 60)
    INT("control", control, 0, 1)
    STR("control_path", control_path)
    INT("control_ping_s", control_ping_s, 2, 55)
    INT("interval_s", interval_s, 1, 3600)
    INT("heartbeat_s", heartbeat_s, 0, 3600)
    INT("final_timeout_s", final_timeout_s, 1, 10)
    INT("net_timeout_s", net_timeout_s, 3, 120)
    INT("first_push_delay_s", first_push_delay_s, 0, 60)
    INT("dns_ttl_s", dns_ttl_s, 0, 86400)
    STR("dns_server", dns_server)
    INT("coalesce_ms", coalesce_ms, 0, 60000)
    INT("min_gap_ms", min_gap_ms, 0, 60000)
    INT("keepalive", keepalive, 0, 1)
    INT("keepalive_idle_s", keepalive_idle_s, 1, 3600)
    INT("ignition_grace_ms", ignition_grace_ms, 0, 30000)
    INT("awake_min_gap_s", awake_min_gap_s, 1, 300)
    INT("awake_heartbeat_s", awake_heartbeat_s, 2, 3600)
    INT("awake_max_s", awake_max_s, 10, 86400)
    if (strcmp(key, "ignition_unknown") == 0) {
        if (strcmp(val, "null") == 0)
            c->ignition_infer = 0;
        else if (strcmp(val, "infer") == 0)
            c->ignition_infer = 1;
        else {
            snprintf(err, errsz, "ignition_unknown: expected null or infer");
            return -1;
        }
        return 0;
    }
    STR("state_path", state_path)
    INT("state_save_s", state_save_s, 0, 86400)
    STR("settings_path", settings_path)
    STR("status_path", status_path)
    STR("messages_path", messages_path)
    INT("messages_keep", messages_keep, 1, 1000)
    STR("reboot_path", reboot_path)
    STR("location_path", location_path)
    INT("location_stale_s", location_stale_s, 0, 86400)
    STR("extra_path", extra_path)
    STR("log_path", log_path)
    INT("log_level", log_level, 0, 3)
    INT("dry_run", dry_run, 0, 1)
    STR("rec_dir", rec_dir)
    INT("rec_max_mb", rec_max_mb, 1, 100000)
    INT("rec_file_mb", rec_file_mb, 1, 1000)
    INT("rec_min_free_mb", rec_min_free_mb, 0, 100000)
    STR("rec_pidfile", rec_pidfile)
    if (strcmp(key, "log_max_kb") == 0) {
        int kb;
        if (set_int(&kb, val, 0, 65536, err, errsz, key))
            return -1;
        c->log_max = (long)kb * 1024;
        return 0;
    }
    if (strcmp(key, "pin_sha256") == 0)
        return parse_pins(c, val, err, errsz);
    snprintf(err, errsz, "unknown key '%s'", key);
    return -1;
}

int conf_load(struct conf *c, const char *path, char *err, size_t errsz)
{
    FILE *f = fopen(path, "r");
    char line[1024];
    int ln = 0;
    if (!f) {
        snprintf(err, errsz, "cannot open config %s", path);
        return -1;
    }
    while (fgets(line, sizeof line, f)) {
        char *s = trim(line), *eq;
        char e2[200];
        ln++;
        if (!*s || *s == '#' || *s == ';')
            continue;
        eq = strchr(s, '=');
        if (!eq) {
            snprintf(err, errsz, "%s:%d: expected key=value", path, ln);
            fclose(f);
            return -1;
        }
        *eq = 0;
        if (conf_set(c, trim(s), trim(eq + 1), e2, sizeof e2)) {
            snprintf(err, errsz, "%s:%d: %s", path, ln, e2);
            fclose(f);
            return -1;
        }
    }
    fclose(f);
    return 0;
}

int parse_url(const char *url, char *host, size_t hsz, char *port, size_t psz, char *path, size_t pathsz)
{
    const char *h, *slash, *colon;
    if (strncmp(url, "https://", 8) != 0)
        return -1;
    h = url + 8;
    slash = strchr(h, '/');
    if (!slash)
        slash = h + strlen(h);
    colon = memchr(h, ':', (size_t)(slash - h));
    if (colon) {
        long p = strtol(colon + 1, NULL, 10);
        if (p <= 0 || p > 65535)
            return -1;
        scopy(host, hsz, h, (size_t)(colon - h));
        scopy(port, psz, colon + 1, (size_t)(slash - colon - 1));
    } else {
        scopy(host, hsz, h, (size_t)(slash - h));
        scopy(port, psz, "443", (size_t)-1);
    }
    if (!*host)
        return -1;
    scopy(path, pathsz, *slash ? slash : "/", (size_t)-1);
    return 0;
}

/* dst empty: the push path with its last segment replaced by name (/api/ha_mmi/<name>). */
static int sibling_path(char *dst, size_t dsz, const char *push_path, const char *name)
{
    char *slash;
    if (dst[0])
        return 0;
    scopy(dst, dsz, push_path, (size_t)-1);
    slash = strrchr(dst, '/');
    if (slash)
        slash[1] = 0;
    if (strlen(dst) + strlen(name) + 1 > dsz)
        return -1;
    strcat(dst, name);
    return 0;
}

int conf_finish(struct conf *c, char *err, size_t errsz)
{
    if (!c->push_url[0]) {
        snprintf(err, errsz, "push_url is not set");
        return -1;
    }
    if (parse_url(c->push_url, c->host, sizeof c->host, c->port, sizeof c->port, c->path,
                  sizeof c->path)) {
        snprintf(err, errsz, "push_url must be https://host[:port]/path");
        return -1;
    }
    if (!c->car_token[0] && !c->dry_run) {
        snprintf(err, errsz, "car_token is not set");
        return -1;
    }
    if (!c->car_id[0]) {
        snprintf(err, errsz, "car_id is not set");
        return -1;
    }
    if (sibling_path(c->tunnel_path, sizeof c->tunnel_path, c->path, "tunnel") ||
        sibling_path(c->control_path, sizeof c->control_path, c->path, "control")) {
        snprintf(err, errsz, "push_url path too long");
        return -1;
    }
    return 0;
}

/* ---------------- runtime settings ---------------- */

void settings_defaults(struct settings *s)
{
    memset(s, 0, sizeof *s);
    s->enabled = 1;
    s->send_location = 1;
    s->show_popups = 1;
    s->tunnel_allowed = 1;
    s->awake_reporting = 1;
}

void settings_parse(struct settings *s, const char *text)
{
    const char *p = text;
    settings_defaults(s);
    while (*p) {
        char line[256];
        const char *nl = strchr(p, '\n');
        size_t n = nl ? (size_t)(nl - p) : strlen(p);
        char *l, *eq, *k, *v;
        scopy(line, sizeof line, p, n);
        p += n + (nl ? 1 : 0);
        l = trim(line);
        if (!*l || *l == '#')
            continue;
        eq = strchr(l, '=');
        if (!eq)
            continue;
        *eq = 0;
        k = trim(l);
        v = trim(eq + 1);
        if (strcmp(k, "enabled") == 0)
            s->enabled = atoi(v) != 0;
        else if (strcmp(k, "send_location") == 0)
            s->send_location = atoi(v) != 0;
        else if (strcmp(k, "show_popups") == 0)
            s->show_popups = atoi(v) != 0;
        else if (strcmp(k, "tunnel_allowed") == 0)
            s->tunnel_allowed = atoi(v) != 0;
        else if (strcmp(k, "awake_reporting") == 0)
            s->awake_reporting = atoi(v) != 0;
        else if (strcmp(k, "interval_s") == 0) {
            int iv = atoi(v);
            s->interval_s = iv <= 0 ? 0 : iv < 10 ? 10 : iv > 300 ? 300 : iv;
        }
    }
}

int settings_check(struct settings *s, const char *path)
{
    struct stat st;
    char *txt;
    if (stat(path, &st) != 0) {
        if (!s->exists)
            return 0;
        settings_defaults(s);
        return 1;
    }
    if (s->exists && st.st_mtime == s->mtime && (long)st.st_size == s->size &&
        (unsigned long)st.st_ino == s->ino)
        return 0;
    txt = read_file(path, 4096, NULL);
    settings_parse(s, txt ? txt : "");
    free(txt);
    s->exists = 1;
    s->mtime = st.st_mtime;
    s->size = (long)st.st_size;
    s->ino = (unsigned long)st.st_ino;
    return 1;
}

int settings_write_key(const char *path, const char *key, const char *val)
{
    char *old = read_file(path, 4096, NULL);
    char out[4600];
    size_t o = 0, klen = strlen(key);
    int done = 0, rc;
    const char *p = old ? old : "";
    while (*p) {
        const char *nl = strchr(p, '\n');
        size_t n = nl ? (size_t)(nl - p) : strlen(p);
        const char *q = p;
        while (q < p + n && (*q == ' ' || *q == '\t'))
            q++;
        if (!done && (size_t)(p + n - q) >= klen && strncmp(q, key, klen) == 0 &&
            (q[klen] == '=' || q[klen] == ' ' || q[klen] == '\t')) {
            o += (size_t)snprintf(out + o, sizeof out - o, "%s=%s\n", key, val);
            done = 1;
        } else if (n > 0 && o + n + 1 < sizeof out) {
            memcpy(out + o, p, n);
            o += n;
            out[o++] = '\n';
        }
        p += n + (nl ? 1 : 0);
    }
    if (!done && o < sizeof out)
        o += (size_t)snprintf(out + o, sizeof out - o, "%s=%s\n", key, val);
    free(old);
    if (o >= sizeof out)
        return -1;
    mkdirs_for(path);
    rc = write_file_atomic(path, out, o);
    return rc;
}
