/* hamib: logging to stderr or to a size-capped file (one rotation: <path>.1). */
#ifndef HAMIB_LOG_H
#define HAMIB_LOG_H

enum { LOG_ERR = 0, LOG_WARN = 1, LOG_INFO = 2, LOG_DEBUG = 3 };

/* path NULL, "" or "-" = stderr. max_bytes <= 0 = no cap. */
void log_open(const char *path, long max_bytes, int level);
void log_close(void);
int log_level(void);
void log_msg(int level, const char *fmt, ...)
#if defined(__GNUC__)
    __attribute__((format(printf, 2, 3)))
#endif
    ;

#define LOGE(...) log_msg(LOG_ERR, __VA_ARGS__)
#define LOGW(...) log_msg(LOG_WARN, __VA_ARGS__)
#define LOGI(...) log_msg(LOG_INFO, __VA_ARGS__)
#define LOGD(...) do { if (log_level() >= LOG_DEBUG) log_msg(LOG_DEBUG, __VA_ARGS__); } while (0)

#endif
