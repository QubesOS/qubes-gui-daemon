CC ?= gcc
SANITIZE ?= -fsanitize=address,undefined -fno-sanitize-recover=all
test_cflags = -g -O1 -Wall -Wextra -Werror -Werror=missing-prototypes \
	-I../include -Itests $(SANITIZE) $(CFLAGS)
test_srcs = tests/test-txrx-vchan.c txrx-vchan.c double-buffer.c
test_backends = xen socket

all:
	@echo Doing nothing.

# txrx-vchan.c against a model of the Xen and of the socket vchan backend
check: $(test_backends:%=tests/test-txrx-vchan-%)
	set -e; for t in $^; do ./$$t; done

tests/test-txrx-vchan-%: $(test_srcs) tests/libvchan.h ../include/txrx.h \
		../include/double-buffer.h
	$(CC) -o $@ $(test_cflags) -DBACKEND_VMM_$* $(test_srcs) $(LDFLAGS)

clean:
	rm -f *.o $(test_backends:%=tests/test-txrx-vchan-%)

.PHONY: all check clean
