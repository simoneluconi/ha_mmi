/* hamib: raw DSITracer recorder for test drives (`hamib record`). */
#ifndef HAMIB_RECORD_H
#define HAMIB_RECORD_H

#include "conf.h"

/* Record into dir (NULL = conf->rec_dir) until stopped. Returns the exit code. */
int record_main(const struct conf *c, const char *dir);
/* Stop a running recorder via its pid file. Returns the exit code. */
int record_stop(const struct conf *c);

#endif
