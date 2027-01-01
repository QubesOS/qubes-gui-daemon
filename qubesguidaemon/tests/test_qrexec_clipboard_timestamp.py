# -*- encoding: utf-8 -*-
#
# The Qubes OS Project, http://www.qubes-os.org
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <http://www.gnu.org/licenses/>.
"""Test the qrexec clipboard timestamp check in xside.c."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = str(Path(__file__).resolve().parents[2])
PKGS = "x11 x11-xcb xcb xcb-shm xcb-aux glib-2.0 vchan-xen libpng libnotify libconfig"
PKG = shutil.which("pkg-config")


def pkg_output(flag):
    """Return the pkg-config output for one flag over PKGS."""
    return subprocess.check_output(
        [PKG, flag] + PKGS.split(), text=True
    ).split()


SOURCES = (
    "gui-daemon/png.c gui-daemon/trayicon.c gui-common/double-buffer.c "
    "gui-common/txrx-vchan.c gui-common/error.c common/list.c"
).split()
DRIVER = """#include "xside_real.c"
#undef main
int __wrap_execl(const char *p, const char *a, ...)
{
    const char *unlink_path = getenv("MOCK_UNLINK");
    (void)p; (void)a;
    fputs(getenv("MOCK_CLIP_DATA"), stdout);
    fflush(stdout);
    if (unlink_path && *unlink_path)
        unlink(unlink_path);
    _exit(atoi(getenv("MOCK_CLIP_EXIT")));
}
int main(int argc, char **argv)
{
    int fd;
    (void)argc;
    ghandles.inter_appviewer_lock_fd = open(getenv("MOCK_LOCK_PATH"), O_RDWR | O_CREAT, 0660);
    strcpy(ghandles.vmname, "hvm");
    ghandles.clipboard_buffer_size = 64000;
    ghandles.protocol_version = PROTOCOL_VERSION(1, 9);
    ghandles.qrexec_clipboard = 1;
    ghandles.last_copy_xevent_time = (uint32_t)strtoul(argv[1], NULL, 0);
    setenv("MOCK_CLIP_DATA", argv[2], 1);
    setenv("MOCK_CLIP_EXIT", argv[3], 1);
    setenv("MOCK_UNLINK", argv[4], 1);
    int ret = fetch_qubes_clipboard_using_qrexec(&ghandles);
    fd = open(getenv("MOCK_LOCK_PATH"), O_RDWR | O_CREAT, 0660);
    int unlocked = fd >= 0 && flock(fd, LOCK_EX | LOCK_NB) == 0;
    if (fd >= 0) close(fd);
    fprintf(stderr, "ret=%d unlocked=%d\\n", ret, unlocked);
    return 0;
}
"""
WRAPPER = (
    '#include_next "xside.h"\n'
    "#undef QUBES_CLIPBOARD_FILENAME\n"
    "#undef QUBES_CLIPBOARD_IMAGE_FILENAME\n"
    "#define QUBES_CLIPBOARD_FILENAME TEST_CLIP_PATH\n"
    '#define QUBES_CLIPBOARD_IMAGE_FILENAME TEST_CLIP_PATH ".image"\n'
)
META = (
    '{\n"vmname":"vault",\n"xevent_timestamp":%d,\n"successful":1,\n'
    '"copy_action":1,\n"sent_size":%d,\n"cleared":0,\n"data_type":0,\n'
    '"protocol_version_xside":65545,\n"protocol_version_vmside":65545\n}\n'
)
CASES = """
20000 10000 HVM 0 none | VAULT|PIXELS|vault|20000|20000|5|1|0|ret=0 unlocked=1
20000 20000 HVM 0 none | VAULT|PIXELS|vault|20000|20000|5|1|0|ret=0 unlocked=1
20000 10000 HVM 1 none | VAULT|PIXELS|vault|20000|20000|5|1|0|ret=0 unlocked=1
100 4294967040 HVM 0 none | VAULT|PIXELS|vault|100|100|5|1|0|ret=0 unlocked=1
4294967040 100 HVM 0 none | HVM||hvm|100|100|3|1|0|ret=1 unlocked=1
20000 30000 HVM 1 none | |||20000|30000|0|0|1|ret=0 unlocked=1
20000 30000 FRESH 0 bad_image | |||20000|30000|0|0|1|ret=0 unlocked=1
20000 30000 FRESH 0 bad_metadata | VAULT|PIXELS|vault|20000|-1|-1|-1|-1|ret=0 unlocked=1
20000 30000 FRESH 0 unlink | |||20000|30000|0|0|1|ret=0 unlocked=1
20000 30000 FRESH 0 no_metadata | FRESH||hvm|30000|30000|5|1|0|ret=1 unlocked=1
"""


class TestQrexecClipboardTimestamp(unittest.TestCase):
    """Run fetch_qubes_clipboard_using_qrexec() on a scratch clipboard."""

    @classmethod
    def setUpClass(cls):
        if not PKG or subprocess.call([PKG, "--exists", "vchan-xen"]):
            raise unittest.SkipTest("vchan-xen development files not installed")
        tmp = cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        cls.clip = tmp + "/qubes-clipboard.bin"
        cls.lock = tmp + "/appviewer.lock"
        for n, text in (("xside.h", WRAPPER), ("driver.c", DRIVER)):
            Path(tmp, n).write_text(text)
        shutil.copy(REPO + "/gui-daemon/xside.c", tmp + "/xside_real.c")

        flags = pkg_output("--cflags") + "-D_GNU_SOURCE -Wall -Wextra".split()
        flags += ["-I" + REPO + "/include", "-Werror", "-Wno-unused-function"]
        libs = pkg_output("--libs") + "-lm -lqubes-pure".split()
        drv = ["-Dmain=xside_main", "-I" + tmp, "-I" + REPO + "/gui-daemon"]
        drv += ['-DTEST_CLIP_PATH="' + cls.clip + '"']
        srcs = [(tmp + "/driver.c", drv)] + [
            (REPO + "/" + p, []) for p in SOURCES
        ]
        objs = []
        for path, extra in srcs:
            obj = tmp + "/" + os.path.basename(path) + ".o"
            subprocess.check_call(
                ["gcc", "-c", "-o", obj, path] + extra + flags
            )
            objs.append(obj)
        cls.bin = tmp + "/drv"
        subprocess.check_call(
            ["gcc", "-Wl,--wrap=execl", "-o", cls.bin] + objs + libs
        )

    def seed(self, data, image, ts, metadata=None):
        """Write clipboard files and metadata for one test case."""
        for p in Path(self.clip).parent.glob("qubes-clipboard.bin*"):
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
        files = [
            ("", data),
            (".image", image),
            (".source", "vault"),
            (".xevent", f"{ts}\n"),
            (".metadata", metadata or META % (ts, len(data))),
        ]
        for suffix, text in files:
            Path(self.clip + suffix).write_text(text)

    def fetch(self, file_ts, copy_ts, data, exit_code, mod="none"):
        """Run a copy with the given clipboard state and return results."""
        meta = "{" * 2 if mod == "bad_metadata" else None
        self.seed("VAULT", "PIXELS", file_ts, meta)
        if mod == "bad_image":
            os.unlink(self.clip + ".image")
            os.mkdir(self.clip + ".image")
        elif mod == "no_metadata":
            os.unlink(self.clip + ".metadata")
        cmd = [self.bin, str(copy_ts), data, str(exit_code)]
        proc = subprocess.run(
            cmd + [self.clip if mod == "unlink" else ""],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
            env=dict(os.environ, MOCK_LOCK_PATH=self.lock),
        )

        def read(s):
            p = Path(self.clip + s)
            return p.read_text() if p.is_file() else ""

        fields = dict(re.findall(r'"(\w+)":(\d+)', read(".metadata")))
        parts = [read(s) for s in ("", ".image", ".source", ".xevent")]
        for k in ("xevent_timestamp", "sent_size", "successful", "cleared"):
            parts.append(fields.get(k, "-1"))
        parts += [proc.stderr.splitlines()[-1]]
        return "|".join(parts).replace("\n", "")

    def test_000_clipboard_copy_timestamp(self):
        """Check timestamp, truncation and error handling for copies."""
        for line in CASES.strip().splitlines():
            spec, expected = line.split(" | ")
            ts1, ts2, data, code, mod = spec.split()
            args = (int(ts1), int(ts2), data, int(code), mod)
            with self.subTest(args=args):
                self.assertEqual(self.fetch(*args), expected)


if __name__ == "__main__":
    unittest.main()
