/* hamib: tiny JSON writer (bounded buffer) and a non-allocating reader. */
#ifndef HAMIB_JSON_H
#define HAMIB_JSON_H

#include <stddef.h>

/* ---- writer ---- */
struct jw {
    char *b;
    size_t sz, n;
    int err;                   /* set on overflow; output is then unusable */
    int need_comma;
};

void jw_init(struct jw *w, char *buf, size_t sz);
void jw_raw(struct jw *w, const char *s);
void jw_str(struct jw *w, const char *s);          /* quoted + escaped */
void jw_obj_open(struct jw *w);                   /* '{' */
void jw_obj_close(struct jw *w);                  /* '}' */
void jw_arr_open(struct jw *w);
void jw_arr_close(struct jw *w);
void jw_key(struct jw *w, const char *k);         /* [,]"k": */
void jw_kv_str(struct jw *w, const char *k, const char *v);
void jw_kv_raw(struct jw *w, const char *k, const char *v);
void jw_kv_uint(struct jw *w, const char *k, unsigned long v);
void jw_elem(struct jw *w);                       /* comma before an array element */

/* ---- reader ---- */
struct jv {
    const char *p;             /* first char of the value */
    const char *e;             /* one past its last char */
};

/* Parse the top-level value of a document (validates the whole thing). 0 or -1. */
int jr_root(const char *s, size_t n, struct jv *out);
/* Object member lookup. 0 found, -1 not found / not an object. */
int jr_get(const struct jv *obj, const char *key, struct jv *out);
/* Array iteration: *it starts NULL; returns 1 with *elem set, 0 at the end, -1 error. */
int jr_next(const struct jv *arr, const char **it, struct jv *elem);
/* Object iteration: key (decoded) + value. */
int jr_next_kv(const struct jv *obj, const char **it, char *key, size_t ksz, struct jv *val);
int jr_type(const struct jv *v);   /* '{' '[' '"' 'n'(number) 't' 'f' 'z'(null) or 0 */
/* Decode a string value into out (UTF-8, NUL-terminated, truncated). 0 or -1. */
int jr_str(const struct jv *v, char *out, size_t osz);
int jr_num(const struct jv *v, double *out);
int jr_bool(const struct jv *v, int *out);

#endif
