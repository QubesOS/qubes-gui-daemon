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

"""Tests for the key state that qubes-guid sends to a qube"""

import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
PKGS = (
    "x11 x11-xcb xcb xcb-shm xcb-aux glib-2.0 libpng libnotify libconfig xtst"
).split()
PKGS.append(os.environ.get("VCHAN_PKG", "vchan"))
SOURCES = (
    "qubesguidaemon/tests/keymap_harness.c gui-daemon/png.c "
    "gui-daemon/trayicon.c gui-common/double-buffer.c "
    "gui-common/txrx-vchan.c gui-common/error.c common/list.c"
).split()


@unittest.skipUnless(
    all(map(shutil.which, ["xvfb-run", "gcc", "pkg-config"])),
    "needs xvfb-run, gcc and pkg-config",
)
class TestKeymapNotify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        libs = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", *PKGS], text=True
        )
        cls.harness = os.path.join(tempfile.mkdtemp(), "keymap_harness")
        cls.addClassCleanup(shutil.rmtree, os.path.dirname(cls.harness))
        # CFLAGS="-fsanitize=address,undefined -fno-sanitize-recover=all" runs
        # the handlers under the sanitizers, with ASAN_OPTIONS=detect_leaks=0
        # because the harness exits without freeing its windows
        subprocess.check_call(
            ["gcc", "-g", "-D_GNU_SOURCE", "-I" + ROOT + "/include"]
            + os.environ.get("CFLAGS", "").split()
            + ["-o", cls.harness]
            + [os.path.join(ROOT, source) for source in SOURCES]
            + libs.split()
            + ["-lqubes-pure", "-lm"]
        )

    def assert_sent(self, commands, expected):
        out = subprocess.check_output(
            ["xvfb-run", "-a", self.harness, *commands.split(", ")],
            text=True,
            timeout=60,
        )
        self.assertEqual(out.splitlines(), expected.split(", "))

    def test_000_unfocused_enter_sends_only_modifiers(self):
        self.assert_sent(
            "down Shift_L, down s, down e, down c, point vm",
            "keymap Shift_L, enter 0",
        )

    def test_001_modifiers_survive_leaving_and_the_focus_loss(self):
        self.assert_sent(
            "focus vm, down Shift_L, focus other, point vm2, point other, "
            "point vm",
            "keymap, focus in, press Shift_L, focus out, keymap Shift_L, "
            "enter 0, leave 0, keymap Shift_L, enter 0",
        )

    def test_002_grabbed_keyboard_sends_only_modifiers(self):
        self.assert_sent(
            "focus vm, grab, down Shift_L, down s, down e, down c, point vm, "
            "focus vm2, ungrab, point other, point vm",
            "keymap, focus in, keymap Shift_L, enter 1, focus out, "
            "keymap Shift_L, focus in, leave 0, keymap e s Shift_L c, enter 0",
        )

    def test_003_focused_qube_gets_all_keys(self):
        self.assert_sent(
            "down x, focus vm, point vm2",
            "keymap x, focus in, keymap x, enter 0",
        )

    def test_004_embedded_window_follows_the_focus(self):
        self.assert_sent(
            "down x, xembed, focus vm, xembed",
            "keymap, focus in, keymap x, focus in, keymap x, focus in",
        )

    def test_005_focus_is_read_when_the_event_is_handled(self):
        self.assert_sent(
            "down s, +focus vm, focus other", "keymap, focus in, focus out"
        )
