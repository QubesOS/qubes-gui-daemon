/*
 * Unit test of the double-buffered vchan writes of the GUI daemon
 * (write_data() and wait_for_vchan_or_argfd_once() in txrx-vchan.c).
 *
 * The vchan is a model of the daemon->agent ring, and agent_read() plays the
 * GUI agent.  With BACKEND_VMM_xen the model follows libxenvchan: every
 * libvchan_buffer_space() call, and every write that does not fit into the
 * ring, asks the agent to send an event after it next reads ("notify read");
 * the agent sends one event per request.  Otherwise it follows the socket
 * backend, which has no such requests.
 */
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <libvchan.h>
#include <double-buffer.h>
#include "txrx.h"

#define RING_MAX 4096
#define STREAM_MAX (4 << 20)

struct libvchan {
    char ring[RING_MAX];
    size_t ring_size;
    unsigned long prod, cons;
    bool open;
    bool blocking;
    bool notify_read;      /* the daemon asked for an event after the next read */
    bool event_pending;    /* an event is waiting for the daemon */
    int evtchn[2];         /* pipe, readable while an event is pending */
    unsigned long notify_requests, events, writes, partial_writes;
};

static const char *test_name;
static int failures;
static bool finished;
static int at_eof_calls;
static char *expected, *received;
static size_t expected_len, received_len;
static uint64_t rng_state;

#define CHECK(cond, ...)                                                \
    do {                                                                \
        if (!(cond)) {                                                  \
            printf("FAIL: %s: ", test_name);                            \
            printf(__VA_ARGS__);                                        \
            printf("\n");                                               \
            failures++;                                                 \
        }                                                               \
    } while (0)

/* model of the vchan library */

static size_t ring_space(struct libvchan *v)
{
    return v->ring_size - (v->prod - v->cons);
}

#ifdef BACKEND_VMM_xen
static void request_notify_read(struct libvchan *v)
{
    v->notify_read = true;
    v->notify_requests++;
}
#endif

static void signal_event(struct libvchan *v)
{
    if (!v->event_pending && write(v->evtchn[1], "e", 1) != 1)
        abort();
    v->event_pending = true;
}

static int do_send(struct libvchan *v, const void *data, size_t size)
{
    for (size_t i = 0; i < size; i++)
        v->ring[(v->prod + i) % v->ring_size] = ((const char *)data)[i];
    v->prod += size;
    v->writes++;
    return (int)size;
}

int libvchan_buffer_space(libvchan_t *v)
{
#ifdef BACKEND_VMM_xen
    /* libxenvchan_buffer_space() always asks for an event */
    request_notify_read(v);
#endif
    return (int)ring_space(v);
}

static void fatal(const char *msg)
{
    printf("FAIL: %s: %s\n", test_name, msg);
    _exit(1);
}

int libvchan_write(libvchan_t *v, const void *data, size_t size)
{
    size_t space = ring_space(v);

    if (!v->open)
        return -1;
#ifdef BACKEND_VMM_xen
    /* fast_get_buffer_space(): ask for an event only if the data does not fit */
    if (space < size)
        request_notify_read(v);
    if (v->blocking && space < size)
        fatal("blocking write would wait for the agent");
#else
    /* the socket backend waits for room for at least one byte */
    if (size > 0 && space == 0)
        fatal("blocking write would wait for the agent");
#endif
    if (size > space) {
        if (space > 0)
            v->partial_writes++;
        size = space;
    }
    return size ? do_send(v, data, size) : 0;
}

#ifdef BACKEND_VMM_xen
void libvchan_set_blocking(libvchan_t *v, bool blocking)
{
    v->blocking = blocking;
}
#endif

int libvchan_read(libvchan_t *v, void *data, size_t size)
{
    (void)v;
    (void)data;
    (void)size;
    fatal("unexpected libvchan_read()");
    return -1;
}

int libvchan_data_ready(libvchan_t *v)
{
    (void)v;
    return 0;
}

int libvchan_wait(libvchan_t *v)
{
    char buf[16];

    while (read(v->evtchn[0], buf, sizeof(buf)) > 0)
        ;
    v->event_pending = false;
    return 0;
}

EVTCHN libvchan_fd_for_select(libvchan_t *v)
{
    return v->evtchn[0];
}

int libvchan_is_open(libvchan_t *v)
{
    return v->open ? VCHAN_CONNECTED : VCHAN_DISCONNECTED;
}

void libvchan_close(libvchan_t *v)
{
    (void)v;
}

/* the GUI agent */

static size_t agent_read(struct libvchan *v, size_t size)
{
    size_t avail = v->prod - v->cons;

    if (size > avail)
        size = avail;
    if (received_len + size > STREAM_MAX)
        abort();
    for (size_t i = 0; i < size; i++)
        received[received_len++] = v->ring[(v->cons + i) % v->ring_size];
    v->cons += size;
    /* send_notify(VCHAN_NOTIFY_READ) of libxenvchan */
    if (size && v->notify_read) {
        v->notify_read = false;
        v->events++;
        signal_event(v);
    }
    return size;
}

static void agent_close(struct libvchan *v)
{
    v->open = false;
    signal_event(v);
}

/* helpers */

static uint32_t rnd(void)
{
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 7;
    rng_state ^= rng_state << 17;
    return (uint32_t)(rng_state >> 32);
}

static void start_test(const char *name, struct libvchan *v, size_t ring_size)
{
    test_name = name;
    memset(v, 0, sizeof(*v));
    v->ring_size = ring_size;
    v->open = true;
    v->blocking = true; /* as set up by libvchan_client_init() */
    if (pipe(v->evtchn) || fcntl(v->evtchn[0], F_SETFL, O_NONBLOCK))
        abort();
    expected_len = received_len = 0;
    at_eof_calls = 0;
}

static void end_test(struct libvchan *v, int failures_before)
{
    /* the double buffer outlives a closed vchan, empty it */
    double_buffer_substract(double_buffer_datacount());
    close(v->evtchn[0]);
    close(v->evtchn[1]);
    if (failures == failures_before)
        printf("ok: %s\n", test_name);
}

static void send_message(struct libvchan *v, size_t hdr_len, size_t body_len)
{
    char *msg = expected + expected_len;

    if (expected_len + hdr_len + body_len > STREAM_MAX)
        abort();
    for (size_t i = 0; i < hdr_len + body_len; i++)
        msg[i] = (char)rnd();
    expected_len += hdr_len + body_len;
    real_write_message(v, msg, (int)hdr_len, msg + hdr_len, (int)body_len);
}

static void main_loop_iteration(struct libvchan *v)
{
    wait_for_vchan_or_argfd_once(v, -1, 0);
}

static void at_eof(void)
{
    at_eof_calls++;
}

static void exit_check(void)
{
    if (!finished) {
        printf("FAIL: %s: the daemon exited instead of returning to its "
               "main loop\n", test_name);
        fflush(stdout);
        _exit(1);
    }
}

/* tests */

/*
 * The agent keeps up (the usual case): a message must not make the agent
 * send an event back to the daemon.
 */
static void test_messages_without_events(void)
{
    struct libvchan v;
    int failures_before = failures;
    const int messages = 1000;

    start_test("ring with room: no event from the agent per message", &v,
               RING_MAX);
    for (int i = 0; i < messages; i++) {
        /* struct msg_hdr and the body of MSG_MOTION */
        send_message(&v, 12, 16);
        agent_read(&v, RING_MAX);
        main_loop_iteration(&v);
    }
    printf("  %d messages: %lu event requests, %lu events from the agent\n",
           messages, v.notify_requests, v.events);
    CHECK(v.events == 0, "the agent sent %lu events (%.2f per message)",
          v.events, (double)v.events / messages);
    CHECK(v.notify_requests == 0, "%lu event requests (%.2f per message)",
          v.notify_requests, (double)v.notify_requests / messages);
    CHECK(received_len == expected_len &&
          memcmp(received, expected, expected_len) == 0,
          "the agent did not receive the messages");
    end_test(&v, failures_before);
}

/*
 * The ring is often full (slow agent, large clipboard): the agent must
 * receive exactly the bytes in the order they were written, the daemon must
 * never wait inside write_data(), and while data is queued in the daemon the
 * agent must be asked to send an event when it reads (else the daemon would
 * sleep until its poll() timeout).
 */
static void test_congested_ring(uint64_t seed)
{
    struct libvchan v;
    int failures_before = failures;
    int lost_wakeups = 0;
    int i;

    start_test("full ring: byte order, no blocking, no lost wakeup", &v, 64);
    rng_state = seed;
    for (i = 0; i < 20000; i++) {
        switch (rnd() % 3) {
        case 0:
            send_message(&v, rnd() % 32 + 1, rnd() % 300);
            break;
        case 1:
            agent_read(&v, rnd() % 100);
            break;
        default:
            main_loop_iteration(&v);
        }
#ifdef BACKEND_VMM_xen
        if (double_buffer_datacount() > 0 && !v.notify_read &&
            !v.event_pending)
            lost_wakeups++;
#endif
    }
    for (i = 0; i < 100000; i++) {
        if (double_buffer_datacount() == 0 && v.prod == v.cons)
            break;
        agent_read(&v, RING_MAX);
        main_loop_iteration(&v);
    }
    printf("  seed %llu: %zu bytes, %lu writes (%lu partial), "
           "%lu event requests, %lu events from the agent\n",
           (unsigned long long)seed, expected_len, v.writes,
           v.partial_writes, v.notify_requests, v.events);
    CHECK(received_len == expected_len &&
          memcmp(received, expected, expected_len) == 0,
          "the agent received %zu bytes, %zu bytes were sent, or the order "
          "differs", received_len, expected_len);
    CHECK(lost_wakeups == 0, "%d times data was queued with no event to come",
          lost_wakeups);
    end_test(&v, failures_before);
}

/*
 * The agent closes the vchan while the daemon has queued data that does not
 * fit into the ring: the main loop must call vchan_at_eof (which restarts
 * the daemon), not exit.
 */
static void test_eof_ring_full(void)
{
    struct libvchan v;
    int failures_before = failures;

    start_test("agent closes the vchan, ring full: vchan_at_eof is called",
               &v, 64);
    send_message(&v, 12, 88);
    agent_close(&v);
    main_loop_iteration(&v);
    CHECK(at_eof_calls == 1, "vchan_at_eof called %d times", at_eof_calls);
    end_test(&v, failures_before);
}

/*
 * The same with room in the ring, and a new message (for example input
 * from dom0) after the agent closed the vchan.
 */
static void test_eof_new_message(void)
{
    struct libvchan v;
    int failures_before = failures;

    start_test("agent closes the vchan, new message: vchan_at_eof is called",
               &v, 64);
    send_message(&v, 12, 88);
    agent_read(&v, RING_MAX);
    agent_close(&v);
    send_message(&v, 12, 16);
    main_loop_iteration(&v);
    CHECK(at_eof_calls == 1, "vchan_at_eof called %d times", at_eof_calls);
    end_test(&v, failures_before);
}

int main(void)
{
    expected = malloc(STREAM_MAX);
    received = malloc(STREAM_MAX);
    if (!expected || !received)
        abort();
    setvbuf(stdout, NULL, _IONBF, 0);
    atexit(exit_check);
    double_buffer_init();
    vchan_register_at_eof(at_eof);

#ifdef BACKEND_VMM_xen
    printf("vchan model: Xen\n");
#else
    printf("vchan model: socket\n");
#endif
    test_messages_without_events();
    test_congested_ring(1);
    test_congested_ring(2);
    test_congested_ring(3);
    test_eof_ring_full();
    test_eof_new_message();

    finished = true;
    free(expected);
    free(received);
    if (failures) {
        printf("%d check(s) failed\n", failures);
        return 1;
    }
    printf("all tests passed\n");
    return 0;
}
