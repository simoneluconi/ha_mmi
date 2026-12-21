/*
 * hamib: DSITracer telnet line parser (zero-copy, no allocation).
 *
 * Line:  <n>#<interface FQN>#<method>#<ms>|<arg>|<arg>...      (CRLF stripped by caller)
 * Arg:   '$'                      not available
 *        type ':' value           typed scalar (int:5, boolean:1, java.lang.String:<base64>)
 *        '{' head (':' item)* '}' struct (head = class) or array (head ends in "[]")
 * Item:  '{' ... '}' | '$' | bare token (untyped; floats/doubles appear as IEEE bit patterns)
 */
#ifndef HAMIB_DSI_H
#define HAMIB_DSI_H

#include <stddef.h>

#define DSI_MAX_ARGS 16
#define DSI_MAX_DEPTH 8

struct span {
    const char *p;
    size_t n;
};

struct dsi_line {
    struct span iface;        /* full FQN */
    struct span iface_short;  /* last dotted component */
    struct span method;
    long ms;
    int nargs;
    struct span arg[DSI_MAX_ARGS];
    int valid;                /* 0 if update* with trailing validity int:2 (not available) */
};

enum { DSI_NA = 0, DSI_SCALAR = 1, DSI_BLOCK = 2 };

struct dsi_val {
    int kind;
    struct span type;         /* scalar type ("int", "java.lang.String") or block head; may be empty */
    struct span v;            /* scalar text, or block body after the head (items, ':'-separated) */
};

/* Parse a line in place (no modification). Returns 0 on success, -1 if not a trace line. */
int dsi_parse_line(const char *line, size_t len, struct dsi_line *out);
/* Classify a top-level argument. Returns 0, or -1 if malformed. */
int dsi_arg(struct span arg, struct dsi_val *out);
/* Follow an index path into blocks. depth 0 = the value itself. Returns 0 or -1 (no such field). */
int dsi_path(struct span arg, const int *path, int depth, struct dsi_val *out);
/* Path string "0.1.2", "" or "-" -> ints. Returns depth or -1. */
int dsi_parse_path(const char *s, int *path, int max);

#endif
