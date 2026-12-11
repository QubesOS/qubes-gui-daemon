/*
 * Unit test for shmoverride.c without Xen: the Xen libraries are replaced
 * by stubs and /dev/xen/gntdev by /dev/zero.  Needs a writable
 * /var/run/qubes (for the shm.id files).
 *
 * Without arguments the program runs each case in a child process, since
 * shmoverride initializes itself in a constructor.
 */
#define _GNU_SOURCE 1
#define XC_WANT_COMPAT_MAP_FOREIGN_API
#include <stdarg.h>
#include <stdlib.h>
#include <inttypes.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <sys/file.h>
#include <unistd.h>
#include <xenctrl.h>
#include <xengnttab.h>

static int test_open(const char *path, int flags, ...)
{
    mode_t mode = 0;

    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (!strcmp(path, "/dev/xen/gntdev"))
        path = "/dev/zero";
    return open(path, flags, mode);
}
#define open test_open

#include "shmoverride.c"

static char fake_xc, fake_xgt;
static int xc_close_calls, map_foreign_calls;
static uint8_t foreign_page[XC_PAGE_SIZE] __attribute__((aligned(4096)));

xc_interface *xc_interface_open(xentoollog_logger *logger,
                                xentoollog_logger *dombuild_logger,
                                unsigned open_flags)
{
    (void)logger;
    (void)dombuild_logger;
    (void)open_flags;
    if (getenv("TEST_NO_PRIVCMD")) {
        errno = EACCES;
        return NULL;
    }
    return (xc_interface *)&fake_xc;
}

int xc_interface_close(xc_interface *xch)
{
    if (xch == (xc_interface *)&fake_xc)
        xc_close_calls++;
    return 0;
}

void *xc_map_foreign_pages(xc_interface *xch, uint32_t dom, int prot,
                           const xen_pfn_t *arr, int num)
{
    (void)dom;
    (void)prot;
    (void)arr;
    (void)num;
    map_foreign_calls++;
    if (xch != (xc_interface *)&fake_xc) {
        errno = EBADF;
        return NULL;
    }
    return foreign_page;
}

xengnttab_handle *xengnttab_open(struct xentoollog_logger *logger,
                                 unsigned open_flags)
{
    (void)logger;
    (void)open_flags;
    return (xengnttab_handle *)&fake_xgt;
}

int xengnttab_close(xengnttab_handle *xgt_)
{
    (void)xgt_;
    return 0;
}

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        return 1; \
    } \
} while (0)

static void *map_gntdev(uint32_t type)
{
    void *p;
    size_t len = XC_PAGE_SIZE;
    int fd = open("/dev/xen/gntdev", O_RDONLY | O_CLOEXEC);

    if (fd < 0)
        return MAP_FAILED;
    shm_args->domid = 1;
    shm_args->type = type;
    if (type == SHM_ARGS_TYPE_MFNS) {
        struct shm_args_mfns *m = (struct shm_args_mfns *)(shm_args + 1);
        m->count = 1;
        m->off = 0;
        m->mfns[0] = 1234;
    } else {
        struct shm_args_grant_refs *g =
            (struct shm_args_grant_refs *)(shm_args + 1);
        g->count = 1;
        g->off = 0;
        g->refs[0] = 8;
    }
    errno = 0;
    p = mmap(NULL, len, PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    return p;
}

/* privcmd available: both mapping types work */
static int case_privcmd(void)
{
    void *p;

    CHECK(shm_args != NULL);
    p = map_gntdev(SHM_ARGS_TYPE_GRANT_REFS);
    CHECK(p != MAP_FAILED);
    p = map_gntdev(SHM_ARGS_TYPE_MFNS);
    CHECK(p == foreign_page);
    CHECK(map_foreign_calls == 1);
    return 0;
}

/* privcmd not accessible: grant refs still work, MFNs fail cleanly */
static int case_no_privcmd(void)
{
    void *p;

    CHECK(shm_args != NULL);
    p = map_gntdev(SHM_ARGS_TYPE_GRANT_REFS);
    CHECK(p != MAP_FAILED);
    CHECK(munmap(p, XC_PAGE_SIZE) == 0);
    p = map_gntdev(SHM_ARGS_TYPE_MFNS);
    CHECK(p == MAP_FAILED);
    CHECK(errno == EINVAL);
    CHECK(map_foreign_calls == 0);
    return 0;
}

/* shm.id file locked by another process: init fails, privcmd is closed */
static int case_locked(void)
{
    CHECK(shm_args == NULL);
    CHECK(xc_close_calls == 1);
    CHECK(xc_hnd == NULL);
    return 0;
}

static int run_case(const char *name, const char *display, int no_privcmd)
{
    pid_t pid = fork();
    int status;

    if (pid < 0)
        return 1;
    if (pid == 0) {
        if (no_privcmd)
            setenv("TEST_NO_PRIVCMD", "1", 1);
        execl("/proc/self/exe", "test-shmoverride", display, name,
              (char *)NULL);
        _exit(127);
    }
    if (waitpid(pid, &status, 0) != pid)
        return 1;
    status = WIFEXITED(status) ? WEXITSTATUS(status) : 1;
    printf("%s: %s\n", status ? "FAIL" : "PASS", name);
    return status;
}

int main(int argc, char **argv)
{
    int failed = 0;

    if (argc == 3) {
        if (!strcmp(argv[2], "privcmd"))
            return case_privcmd();
        if (!strcmp(argv[2], "no-privcmd"))
            return case_no_privcmd();
        if (!strcmp(argv[2], "locked"))
            return case_locked();
        return 2;
    }

    /* this process holds the lock on shm.id.0 */
    if (!shm_args) {
        fprintf(stderr, "shmoverride did not initialize\n");
        return 1;
    }
    failed |= run_case("privcmd", ":1", 0);
    failed |= run_case("no-privcmd", ":2", 1);
    failed |= run_case("locked", ":0", 0);
    return failed;
}
