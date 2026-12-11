/*
 * The Qubes OS Project, http://www.qubes-os.org
 *
 * Copyright (C) 2010  Rafal Wojtczuk  <rafal@invisiblethingslab.com>
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
 *
 */

#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <libvchan.h>
#include <errno.h>
#include <poll.h>
#include <assert.h>

#include <double-buffer.h>
#include "../include/txrx.h"

void (*vchan_at_eof)(void) = NULL;
int vchan_is_closed = 0;

/* double buffered in gui-daemon to deal with deadlock
 * during send large clipboard content
 */
int double_buffered = 1;

void vchan_register_at_eof(void (*new_vchan_at_eof)(void)) {
    vchan_at_eof = new_vchan_at_eof;
}

static void handle_vchan_error(libvchan_t *vchan, const char *op)
{
    if (!libvchan_is_open(vchan)) {
        fprintf(stderr, "EOF\n");
        exit(0);
    } else {
        fprintf(stderr, "Error while vchan %s\n, terminating", op);
        exit(1);
    }
}

static int write_data_exact(libvchan_t *vchan, char *buf, int size)
{
    int written = 0;
    int ret;

    while (written < size) {
        ret = libvchan_write(vchan, buf + written, size - written);
        if (ret <= 0)
            handle_vchan_error(vchan, "write data");
        written += ret;
    }
//      fprintf(stderr, "sent %d bytes\n", size);
    return size;
}

#ifdef BACKEND_VMM_xen
/*
 * Write as much of the data as fits into the vchan, without blocking.
 *
 * libvchan_buffer_space() of the Xen backend always asks the peer to signal
 * us after it reads, so the GUI agent would wake up the daemon after every
 * message it reads.  A non-blocking write asks for that signal only if the
 * data does not fit, that is when there is something left to write.
 */
static int write_data_nonblock(libvchan_t *vchan, char *buf, int size)
{
    int ret;

    libvchan_set_blocking(vchan, false);
    ret = libvchan_write(vchan, buf, size);
    libvchan_set_blocking(vchan, true);
    return ret;
}
#else
/* Write as much of the data as fits into the vchan, without blocking. */
static int write_data_nonblock(libvchan_t *vchan, char *buf, int size)
{
    int count = libvchan_buffer_space(vchan);

    if (count > size)
        count = size;
    if (count <= 0)
        return 0;
    return libvchan_write(vchan, buf, count);
}
#endif

int write_data(libvchan_t *vchan, char *buf, int size)
{
    int count;
    if (!double_buffered)
        return write_data_exact(vchan, buf, size); // this may block
    if (size != 0)
        double_buffer_append(buf, size);
    if (double_buffer_datacount() == 0)
        return size;
    // below, we write only as much data as possible without
    // blocking; remainder of data stays in the double buffer
    count = write_data_nonblock(vchan, double_buffer_data(),
                                double_buffer_datacount());
    if (count < 0) {
        // vchan closed: keep the data, wait_for_vchan_or_argfd_once()
        // notices the EOF and calls vchan_at_eof
        if (!libvchan_is_open(vchan))
            return size;
        handle_vchan_error(vchan, "write data");
    }
    double_buffer_substract(count);
    return size;
}

int real_write_message(libvchan_t *vchan, char *hdr, int size, char *data, int datasize)
{
    write_data(vchan, hdr, size);
    write_data(vchan, data, datasize);
    return 0;
}

int read_data(libvchan_t *vchan, char *buf, int size)
{
    int written = 0;
    int ret;
    while (written < size) {
        while (!libvchan_data_ready(vchan))
            wait_for_vchan_or_argfd_once(vchan, -1, 1000);
        ret = libvchan_read(vchan, buf + written, size - written);
        if (ret <= 0)
            handle_vchan_error(vchan, "read data");
        written += ret;
    }
//      fprintf(stderr, "read %d bytes\n", size);
    return size;
}

int wait_for_vchan_or_argfd_once(libvchan_t *vchan, int fd, int timeout)
{
    int ret;
    write_data(vchan, NULL, 0);    // trigger write of queued data, if any present
    struct pollfd fds[] = {
        { .fd = libvchan_fd_for_select(vchan), .events = POLLIN, .revents = 0 },
        { .fd = fd, .events = POLLIN, .revents = 0 },
    };
    ret = poll(fds, fd == -1 ? 1 : 2, timeout);
    if (ret < 0) {
        if (errno == EINTR)
            return -1;
        perror("poll");
        exit(1);
    }
    if (!libvchan_is_open(vchan)) {
        fprintf(stderr, "libvchan_is_eof\n");
        libvchan_close(vchan);
        if (vchan_at_eof != NULL) {
            vchan_at_eof();
            return -1;
        } else
            exit(0);
    }
    if (fds[0].revents) {
        // the following will never block; we need to do this to
        // clear libvchan_fd pending state 
        libvchan_wait(vchan);
    }
    return ret;
}
