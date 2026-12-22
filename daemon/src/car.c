/* hamib: car state, push body, response/commands, persistence. See car.h. */
#include "car.h"
#include "json.h"
#include "log.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void car_init(struct car *c, const struct map *m)
{
    memset(c, 0, sizeof *c);
    c->map = m;
    c->ignition = -1;
    c->messages_keep = 50;
}

int car_power_state_stops(const char *state)
{
    return strcmp(state, "off") == 0 || strcmp(state, "critical_temperature") == 0 ||
           strcmp(state, "standby_power_save") == 0;
}

/* the "rest" value of a hold:<ms> sensor: 0, off, false */
static int is_rest(const struct value *v)
{
    return (v->t == JT_NUM && strcmp(v->s, "0") == 0) || (v->t == JT_BOOL && strcmp(v->s, "false") == 0) ||
           (v->t == JT_STR && (strcmp(v->s, "off") == 0 || strcmp(v->s, "OFF") == 0));
}

static int apply_value(struct car *c, int sid, const struct value *v);

static int set_value(struct car *c, int sid, struct value *v)
{
    const struct sensor_meta *meta = &c->map->s[sid];
    struct sstate *s = &c->st[sid];
    if (meta->binary && v->t == JT_STR) {
        int t = value_truth(v);
        if (t >= 0) {
            v->t = JT_BOOL;
            scopy(v->s, sizeof v->s, t ? "true" : "false", (size_t)-1);
        }
    }
    if (meta->hold_ms > 0) {
        if (is_rest(v) && s->v.t != JT_NONE && s->v.t != JT_NULL && !is_rest(&s->v)) {
            /* going to rest: wait until hold_ms after the last active value */
            int64_t until = s->last_active_ms + meta->hold_ms;
            if (c->now_ms < until) {
                s->held = *v;
                s->held_until = until;
                s->has_held = 1;
                return 0;
            }
        } else if (!is_rest(v) && v->t != JT_NULL) {
            s->last_active_ms = c->now_ms;
        }
        s->has_held = 0; /* an active value (or null) cancels a pending rest */
    }
    return apply_value(c, sid, v);
}

int car_tick(struct car *c)
{
    int i, flags = 0;
    for (i = 0; i < c->map->n; i++) {
        struct sstate *s = &c->st[i];
        if (s->has_held && c->now_ms >= s->held_until) {
            struct value v = s->held;
            s->has_held = 0;
            flags |= apply_value(c, i, &v);
        }
    }
    return flags;
}

int64_t car_next_hold(const struct car *c)
{
    int64_t t = 0;
    int i;
    for (i = 0; i < c->map->n; i++)
        if (c->st[i].has_held && (!t || c->st[i].held_until < t))
            t = c->st[i].held_until;
    return t;
}

static int apply_value(struct car *c, int sid, const struct value *v)
{
    const struct sensor_meta *meta = &c->map->s[sid];
    struct sstate *s = &c->st[sid];
    int flags = 0;
    s->seen++;
    if (v->t != s->v.t || strcmp(v->s, s->v.s) != 0) {
        s->v = *v;
        s->ver++;
        c->changed_since_save = 1;
        if (!meta->internal)
            flags |= meta->slow ? CAR_CHANGED : CAR_CHANGED | CAR_FAST;
    }
    if (sid == c->map->ign) {
        int t = value_truth(v);
        if (t >= 0 && t != c->ignition) {
            c->ignition = t;
            flags |= CAR_IGNITION;
        }
    }
    return flags;
}

int car_feed(struct car *c, const struct dsi_line *l)
{
    const struct map *m = c->map;
    unsigned char decided[MAP_MAX], matched[MAP_MAX];
    int i, flags = 0, invalid;
    if (dsi_sensitive_method(l->method.p, l->method.n))
        return 0;
    invalid = !l->valid || l->nargs < 1 || (l->arg[0].n == 1 && l->arg[0].p[0] == '$');
    memset(decided, 0, (size_t)m->n);
    memset(matched, 0, (size_t)m->n);
    for (i = 0; i < m->nd; i++) {
        const struct sensor_def *d = &m->d[i];
        struct value v;
        if (!map_match(d, l))
            continue;
        matched[d->sid] = 1;
        if (decided[d->sid])
            continue;
        if (!invalid && !map_guard(d, l))
            continue; /* the next line for this sensor may apply */
        if (map_apply(d, l, &v)) {
            LOGD("map %s: field not found in %s#%s", m->s[d->sid].id, d->iface, d->method);
            v.t = JT_NULL;
            v.s[0] = 0;
        }
        decided[d->sid] = 1;
        flags |= set_value(c, d->sid, &v);
    }
    for (i = 0; i < m->n; i++) {
        if (matched[i] && !decided[i]) { /* no guard held: unavailable */
            struct value v;
            memset(&v, 0, sizeof v);
            v.t = JT_NULL;
            flags |= set_value(c, i, &v);
        }
    }
    return flags;
}

int car_set(struct car *c, int sid, const struct value *v)
{
    struct value tmp = *v;
    if (sid < 0 || sid >= c->map->n)
        return 0;
    return set_value(c, sid, &tmp);
}

int car_line(struct car *c, const char *line, size_t len)
{
    struct dsi_line l;
    /* telnet negotiation bytes or junk before the first field */
    while (len && ((unsigned char)*line >= 0x80 || (unsigned char)*line < 0x20)) {
        line++;
        len--;
    }
    if (!len)
        return 0;
    c->lines_seen++;
    if (dsi_parse_line(line, len, &l)) {
        c->lines_bad++;
        return 0;
    }
    return car_feed(c, &l);
}

static int gps_ready(const struct car *c)
{
    const struct map *m = c->map;
    return m->gps[0] >= 0 && m->gps[1] >= 0 && c->st[m->gps[0]].v.t == JT_NUM &&
           c->st[m->gps[1]].v.t == JT_NUM;
}

static int gps_dirty(const struct car *c)
{
    int k;
    if (!gps_ready(c))
        return 0;
    for (k = 0; k < 5; k++) {
        int i = c->map->gps[k];
        if (i >= 0 && c->st[i].ver != c->st[i].sent_ver)
            return 1;
    }
    return 0;
}

int car_map_has_gps(const struct car *c)
{
    int k;
    for (k = 0; k < 5; k++)
        if (c->map->gps[k] >= 0)
            return 1;
    return 0;
}

int car_set_location(struct car *c, const struct loc_fix *f)
{
    if (c->loc.have && strcmp(c->loc.fix.ts, f->ts) == 0)
        return 0; /* same ts: the same position (re-read or rewritten unchanged) */
    c->loc.fix = *f;
    c->loc.have = 1;
    c->loc.stale = 0;
    c->loc.ver++;
    return 1;
}

void car_clear_location(struct car *c)
{
    c->loc.have = 0;
    c->loc.stale = 0;
    c->loc.sent_ver = c->loc.ver;
}

/* a fix from the location file that HA does not have yet */
static int loc_dirty(const struct car *c)
{
    return !car_map_has_gps(c) && c->loc.have && c->loc.ver != c->loc.sent_ver;
}

int car_has_changes(const struct car *c, int send_location)
{
    int i;
    if (c->nres)
        return 1;
    for (i = 0; i < c->map->n; i++)
        if (!c->map->s[i].internal && c->st[i].v.t != JT_NONE && c->st[i].ver != c->st[i].sent_ver)
            return 1;
    return send_location && (gps_dirty(c) || loc_dirty(c));
}

int car_has_fast_changes(const struct car *c)
{
    int i;
    /* command results alone are NOT fast: they ride on the next regular/event/heartbeat push
     * (otherwise a re-issued, refused command makes a push loop) */
    for (i = 0; i < c->map->n; i++)
        if (!c->map->s[i].internal && !c->map->s[i].slow && c->st[i].v.t != JT_NONE &&
            c->st[i].ver != c->st[i].sent_ver)
            return 1;
    return 0;
}

static void write_value(struct jw *w, const struct value *v)
{
    if (v->t == JT_STR)
        jw_str(w, v->s);
    else if (v->t == JT_NUM || v->t == JT_BOOL)
        jw_raw(w, v->s);
    else
        jw_raw(w, "null");
}

static void opt_cb(void *ctx, const char *opt)
{
    struct jw *w = ctx;
    jw_elem(w);
    jw_str(w, opt);
}

static void write_schema(struct jw *w, const struct map *m)
{
    int i;
    jw_key(w, "schema");
    jw_arr_open(w);
    for (i = 0; i < m->n; i++) {
        const struct sensor_meta *s = &m->s[i];
        const char *sc = map_state_class(m, s);
        if (s->internal)
            continue;
        jw_elem(w);
        jw_obj_open(w);
        jw_kv_str(w, "id", s->id);
        jw_kv_str(w, "name", s->name);
        jw_kv_str(w, "kind", map_kind(s));
        if (s->unit[0])
            jw_kv_str(w, "unit", s->unit);
        if (s->device_class[0])
            jw_kv_str(w, "device_class", s->device_class);
        if (sc)
            jw_kv_str(w, "state_class", sc);
        if (s->icon[0])
            jw_kv_str(w, "icon", s->icon);
        if (s->diag)
            jw_kv_str(w, "entity_category", "diagnostic");
        if (s->is_enum && !s->binary && strcmp(s->device_class, "enum") == 0) {
            jw_key(w, "options");
            jw_arr_open(w);
            map_enum_options(m, s, opt_cb, w);
            jw_arr_close(w);
        }
        jw_obj_close(w);
    }
    jw_arr_close(w);
}

static void write_location(struct jw *w, struct car *c, struct push_snap *snap)
{
    static const char *const keys[5] = {"lat", "lon", "acc_m", "speed_kmh", "heading"};
    int k;
    jw_key(w, "location");
    jw_obj_open(w);
    for (k = 0; k < 5; k++) {
        int i = c->map->gps[k];
        if (i < 0)
            continue;
        snap->inc[i] = 1;
        snap->ver[i] = c->st[i].ver;
        if (c->st[i].v.t == JT_NUM)
            jw_kv_raw(w, keys[k], c->st[i].v.s);
    }
    jw_obj_close(w);
}

/* The location file's fix: lat, lon, speed_kmh and heading when valid; no acc_m (the file
 * has none, and the protocol makes it optional). */
static void write_file_location(struct jw *w, struct car *c, struct push_snap *snap)
{
    const struct loc_fix *f = &c->loc.fix;
    char num[48];
    jw_key(w, "location");
    jw_obj_open(w);
    loc_fmt(f->lat, 6, num, sizeof num);
    jw_kv_raw(w, "lat", num);
    loc_fmt(f->lon, 6, num, sizeof num);
    jw_kv_raw(w, "lon", num);
    if (f->speed_kmh >= 0) {
        loc_fmt(f->speed_kmh, 1, num, sizeof num);
        jw_kv_raw(w, "speed_kmh", num);
    }
    if (f->heading >= 0) {
        loc_fmt(f->heading, 1, num, sizeof num);
        jw_kv_raw(w, "heading", num);
    }
    jw_obj_close(w);
    snap->loc_inc = 1;
    snap->loc_ver = c->loc.ver;
}

int car_build_push(struct car *c, const char *event, int full, int send_location, unsigned uptime,
                   char *buf, size_t sz, struct push_snap *snap)
{
    const struct map *m = c->map;
    struct jw w;
    int i;

    memset(snap, 0, sizeof *snap);
    snap->startup = !c->startup_done;
    c->seq++;
    jw_init(&w, buf, sz);
    jw_obj_open(&w);
    jw_kv_raw(&w, "v", "1");
    jw_kv_str(&w, "car_id", c->car_id);
    jw_kv_uint(&w, "seq", c->seq);
    jw_kv_uint(&w, "boot", c->boot);
    jw_kv_uint(&w, "uptime_s", uptime);
    jw_kv_str(&w, "event", event);
    /* unknown ignition (sensor not seen yet) is null, never false; optionally assumed on */
    jw_kv_raw(&w, "ignition", c->ignition < 0 ? (c->ignition_assume_on ? "true" : "null")
                                               : c->ignition ? "true" : "false");
    if (c->awake_field == CAR_AWAKE_TRUE || c->awake_field == CAR_AWAKE_FALSE)
        jw_kv_raw(&w, "awake", c->awake_field == CAR_AWAKE_TRUE ? "true" : "false");
    if (snap->startup)
        write_schema(&w, m);

    jw_key(&w, "sensors");
    jw_obj_open(&w);
    for (i = 0; i < m->n; i++) {
        const struct sstate *s = &c->st[i];
        if (m->s[i].internal || s->v.t == JT_NONE)
            continue;
        if (!full && s->ver == s->sent_ver)
            continue;
        jw_key(&w, m->s[i].id);
        write_value(&w, &s->v);
        snap->inc[i] = 1;
        snap->ver[i] = s->ver;
    }
    jw_obj_close(&w);

    if (send_location && car_map_has_gps(c)) { /* the map wins over the location file */
        if (gps_ready(c) && (full || gps_dirty(c)))
            write_location(&w, c, snap);
    } else if (send_location && c->loc.have && (loc_dirty(c) || (full && !c->loc.stale))) {
        write_file_location(&w, c, snap);
    }

    if (c->nres) {
        jw_key(&w, "ack");
        jw_arr_open(&w);
        for (i = 0; i < c->nres; i++) {
            jw_elem(&w);
            jw_str(&w, c->res[i].id);
        }
        jw_arr_close(&w);
        jw_key(&w, "results");
        jw_obj_open(&w);
        for (i = 0; i < c->nres; i++) {
            jw_key(&w, c->res[i].id);
            jw_obj_open(&w);
            jw_kv_raw(&w, "ok", c->res[i].ok ? "true" : "false");
            jw_kv_str(&w, "msg", c->res[i].msg);
            jw_obj_close(&w);
        }
        jw_obj_close(&w);
        snap->nres = c->nres;
    }
    jw_obj_close(&w);
    return w.err ? -1 : (int)w.n;
}

void car_push_ok(struct car *c, const struct push_snap *snap)
{
    int i;
    for (i = 0; i < c->map->n; i++)
        if (snap->inc[i])
            c->st[i].sent_ver = snap->ver[i];
    if (snap->loc_inc)
        c->loc.sent_ver = snap->loc_ver;
    if (snap->nres > 0) {
        int n = snap->nres > c->nres ? c->nres : snap->nres;
        memmove(c->res, c->res + n, (size_t)(c->nres - n) * sizeof c->res[0]);
        c->nres -= n;
    }
    if (snap->startup)
        c->startup_done = 1;
    c->changed_since_save = 1;
}

static int seen_cmd(const struct car *c, const char *id)
{
    int i;
    for (i = 0; i < c->nres; i++)
        if (strcmp(c->res[i].id, id) == 0)
            return 1;
    for (i = 0; i < DONE_RING; i++)
        if (strcmp(c->done[i], id) == 0)
            return 1;
    return 0;
}

/* The last max bytes of a file (from a line start), malloc'ed and NUL-terminated. */
static char *read_tail(const char *path, size_t max, size_t *len)
{
    FILE *f = fopen(path, "rb");
    long size;
    size_t n, skip = 0;
    char *buf;
    if (!f)
        return NULL;
    if (fseek(f, 0, SEEK_END) != 0 || (size = ftell(f)) < 0) {
        fclose(f);
        return NULL;
    }
    if ((size_t)size > max) {
        fseek(f, size - (long)max, SEEK_SET);
        skip = 1; /* started inside a line: drop it */
    } else {
        fseek(f, 0, SEEK_SET);
    }
    buf = malloc(max + 1);
    if (!buf) {
        fclose(f);
        return NULL;
    }
    n = fread(buf, 1, max, f);
    fclose(f);
    buf[n] = 0;
    if (skip) {
        char *nl = memchr(buf, '\n', n);
        size_t k = nl ? (size_t)(nl + 1 - buf) : n;
        memmove(buf, buf + k, n - k + 1);
        n -= k;
    }
    *len = n;
    return buf;
}

int messages_append(const char *path, int keep, const char *line)
{
    size_t len = 0, start = 0, i, ln = strlen(line);
    /* room for keep full-size lines (2000-byte texts); a fixed 64 KB cap cut a file of long
     * messages short. Read from the end, so a larger file still keeps its newest lines. */
    char *old = read_tail(path, (size_t)(keep > 0 ? keep : 1) * MSG_LINE_MAX, &len), *out;
    int rc, need = keep - 1, cnt = 0;
    if (!old) {
        old = malloc(1);
        if (!old)
            return -1;
        old[0] = 0;
        len = 0;
    }
    /* keep the last keep-1 old lines */
    if (need <= 0) {
        start = len;
    } else {
        i = len;
        if (i && old[i - 1] == '\n')
            i--;
        for (; i > 0; i--) {
            if (old[i - 1] == '\n' && ++cnt == need) {
                start = i;
                break;
            }
        }
    }
    out = malloc(len - start + ln + 2);
    if (!out) {
        free(old);
        return -1;
    }
    memcpy(out, old + start, len - start);
    i = len - start;
    if (i && out[i - 1] != '\n')
        out[i++] = '\n';
    memcpy(out + i, line, ln);
    i += ln;
    out[i++] = '\n';
    mkdirs_for(path);
    rc = write_file_atomic(path, out, i);
    free(old);
    free(out);
    return rc;
}

static void mark_done(struct car *c, const char *id)
{
    scopy(c->done[c->done_pos], CMD_ID_MAX, id, (size_t)-1);
    c->done_pos = (c->done_pos + 1) % DONE_RING;
}

void car_add_result(struct car *c, const char *id, int ok, const char *msg)
{
    struct cmd_res *r;
    if (c->nres >= MAX_RES) {
        LOGW("result for %s dropped: %d results pending", id, c->nres);
        return;
    }
    r = &c->res[c->nres++];
    scopy(r->id, sizeof r->id, id, (size_t)-1);
    r->ok = ok;
    scopy(r->msg, sizeof r->msg, msg, (size_t)-1);
    sanitize(r->msg);
}

struct cmd_res *car_find_result(struct car *c, const char *id)
{
    int i;
    for (i = 0; i < c->nres; i++)
        if (strcmp(c->res[i].id, id) == 0)
            return &c->res[i];
    return NULL;
}

/* A non-negative integer field of a command (age_s, ttl_s), else -1. */
static int cmd_int(const struct jv *cmd, const char *key)
{
    struct jv v;
    double d;
    if (jr_get(cmd, key, &v) || jr_type(&v) != 'n' || jr_num(&v, &d) || !(d >= 0))
        return -1;
    return d > 1e9 ? 1000000000 : (int)d;
}

static void add_result(struct car *c, const char *id, int ok, const char *msg)
{
    car_add_result(c, id, ok, msg);
    mark_done(c, id);
}

int car_handle_response(struct car *c, const char *body, size_t n, unsigned uptime)
{
    struct jv root, v, arr, cmd;
    const char *it = NULL;
    int count = 0, r;
    double d;

    if (jr_root(body, n, &root) || jr_type(&root) != '{')
        return -1;
    if (jr_get(&root, "interval_s", &v) == 0 && jr_num(&v, &d) == 0)
        c->interval_s_server = d < 10 ? 10 : d > 300 ? 300 : (int)d;
    if (jr_get(&root, "commands", &arr) != 0 || jr_type(&arr) != '[')
        return 0;
    while ((r = jr_next(&arr, &it, &cmd)) == 1) {
        char id[CMD_ID_MAX], type[32], text[MSG_TEXT_MAX];
        struct cmd_info ci;
        if (jr_type(&cmd) != '{' || jr_get(&cmd, "id", &v) || jr_str(&v, id, sizeof id) || !id[0])
            continue;
        if (seen_cmd(c, id))
            continue;
        if (c->nres >= MAX_RES) {
            LOGW("command %s deferred: %d results pending", id, c->nres);
            break; /* HA re-delivers it until acked */
        }
        type[0] = 0;
        if (jr_get(&cmd, "type", &v) == 0)
            jr_str(&v, type, sizeof type);
        sanitize(id);
        ci.age_s = cmd_int(&cmd, "age_s");
        ci.ttl_s = cmd_int(&cmd, "ttl_s");
        if (strcmp(type, "message") == 0) {
            char line[MSG_LINE_MAX];
            text[0] = 0;
            if (jr_get(&cmd, "text", &v) == 0)
                jr_str(&v, text, sizeof text);
            sanitize(text);
            LOGI("message %s: %s", id, text);
            snprintf(line, sizeof line, "%u %s %s", uptime, id, text);
            if (c->messages_path[0] && messages_append(c->messages_path, c->messages_keep, line))
                LOGW("cannot write %s", c->messages_path);
            add_result(c, id, 1, "");
        } else if (strcmp(type, "noop") == 0) {
            LOGI("noop %s", id);
            add_result(c, id, 1, "");
        } else if (c->cmd_hook && c->cmd_hook(c->cmd_ctx, id, type, &ci) == 0) {
            mark_done(c, id); /* result follows via car_add_result */
        } else {
            sanitize(type);
            LOGW("command %s: unsupported type '%s'", id, type);
            add_result(c, id, 0, "unsupported");
        }
        count++;
    }
    return r < 0 ? -1 : count;
}

/* ---------------- persistence ----------------
 * hamib-state 1
 * boot <n>
 * s <id> <type> <sent 0|1> <value...>
 */
int car_state_save(struct car *c, const char *path)
{
    size_t cap = 64 + (size_t)c->map->n * (VAL_MAX + 64), o;
    char *buf = malloc(cap);
    int i, rc;
    if (!buf)
        return -1;
    o = (size_t)snprintf(buf, cap, "hamib-state 1\nboot %u\n", c->boot);
    for (i = 0; i < c->map->n && o < cap; i++) {
        const struct sstate *s = &c->st[i];
        if (s->v.t == JT_NONE || i == c->map->ign)
            continue;
        o += (size_t)snprintf(buf + o, cap - o, "s %s %d %d %s\n", c->map->s[i].id, s->v.t,
                              s->ver == s->sent_ver, s->v.s);
    }
    if (o >= cap) {
        free(buf);
        return -1;
    }
    mkdirs_for(path);
    rc = write_file_atomic(path, buf, o);
    free(buf);
    if (rc == 0)
        c->changed_since_save = 0;
    return rc;
}

int car_state_load(struct car *c, const char *path)
{
    size_t len;
    char *txt = read_file(path, 256 * 1024, &len), *p, *save = NULL;
    int ok = 0;
    if (!txt)
        return -1;
    for (p = strtok_r(txt, "\n", &save); p; p = strtok_r(NULL, "\n", &save)) {
        if (strcmp(p, "hamib-state 1") == 0) {
            ok = 1;
        } else if (ok && strncmp(p, "boot ", 5) == 0) {
            c->boot = (unsigned)strtoul(p + 5, NULL, 10);
        } else if (ok && strncmp(p, "s ", 2) == 0) {
            char id[48];
            int t, sent, i, consumed = 0;
            if (sscanf(p + 2, "%47s %d %d %n", id, &t, &sent, &consumed) < 3 || consumed == 0)
                continue;
            if (t < JT_NULL || t > JT_BOOL)
                continue;
            for (i = 0; i < c->map->n; i++) {
                struct sstate *s = &c->st[i];
                if (i == c->map->ign || strcmp(c->map->s[i].id, id) != 0)
                    continue;
                s->v.t = t;
                scopy(s->v.s, sizeof s->v.s, p + 2 + consumed, (size_t)-1);
                s->ver = 1;
                s->sent_ver = sent ? 1 : 0;
            }
        }
    }
    free(txt);
    return ok ? 0 : -1;
}
