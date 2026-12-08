/*
 * The libvchan API used by txrx-vchan.c, for its unit test.  The functions
 * are implemented by a model in test-txrx-vchan.c.
 */
#ifndef TEST_LIBVCHAN_H
#define TEST_LIBVCHAN_H

#include <stdbool.h>
#include <stddef.h>

typedef int EVTCHN;

#define VCHAN_DISCONNECTED 0
#define VCHAN_CONNECTED 1
#define VCHAN_WAITING 2

typedef struct libvchan libvchan_t;

int libvchan_write(libvchan_t *ctrl, const void *data, size_t size);
int libvchan_read(libvchan_t *ctrl, void *data, size_t size);
int libvchan_wait(libvchan_t *ctrl);
void libvchan_close(libvchan_t *ctrl);
EVTCHN libvchan_fd_for_select(libvchan_t *ctrl);
int libvchan_is_open(libvchan_t *ctrl);
int libvchan_data_ready(libvchan_t *ctrl);
int libvchan_buffer_space(libvchan_t *ctrl);
#ifdef BACKEND_VMM_xen
/* the socket backend does not have this one */
void libvchan_set_blocking(libvchan_t *ctrl, bool blocking);
#endif

#endif
