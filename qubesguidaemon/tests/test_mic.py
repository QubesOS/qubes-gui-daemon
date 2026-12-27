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

"""Tests for the microphone extension"""

import asyncio
import unittest
from unittest import mock

from qubesguidaemon import mic


class TestAudioInputRequest(unittest.TestCase):
    def setUp(self):
        self.ext = mic.MicDeviceExtension()
        self.ext.last_blocked_event.clear()
        self.qdb = {}
        self.audiovm = mock.Mock()
        self.audiovm.untrusted_qdb.read.side_effect = self.qdb.get
        self.vm = mock.Mock()
        self.vm.name = "work"
        self.vm.audiovm = self.audiovm
        self.other_vm = mock.Mock()
        self.other_vm.name = "other"
        self.other_vm.audiovm = mock.Mock()
        domains = {"work": self.vm, "other": self.other_vm}
        self.audiovm.app.domains = domains

    def request(self, name="work"):
        path = "/audio-input-request/" + name
        self.ext.on_audio_input_request(
            self.audiovm, "domain-qdb-change:/audio-input-request/", path
        )

    def test_000_not_attached(self):
        self.qdb["/audio-input-request/work"] = b"1"
        self.request()
        self.vm.fire_event.assert_called_once_with("audio-input-blocked")

    def test_001_attached(self):
        self.qdb["/audio-input-request/work"] = b"1"
        self.qdb["/audio-input-config/work"] = b"1"
        self.request()
        self.vm.fire_event.assert_not_called()

    def test_002_detached(self):
        self.qdb["/audio-input-request/work"] = b"1"
        self.qdb["/audio-input-config/work"] = b"0"
        self.request()
        self.vm.fire_event.assert_called_once_with("audio-input-blocked")

    def test_003_stop(self):
        self.qdb["/audio-input-request/work"] = b"0"
        self.request()
        self.qdb.pop("/audio-input-request/work")
        self.request()
        self.vm.fire_event.assert_not_called()

    def test_004_unknown_vm(self):
        self.qdb["/audio-input-request/nonexistent"] = b"1"
        self.request("nonexistent")
        self.vm.fire_event.assert_not_called()

    def test_005_other_audiovm(self):
        self.qdb["/audio-input-request/other"] = b"1"
        self.request("other")
        self.other_vm.fire_event.assert_not_called()

    def test_006_rate_limit(self):
        self.qdb["/audio-input-request/work"] = b"1"
        with mock.patch("time.monotonic", return_value=100):
            self.request()
            self.request()
        self.assertEqual(self.vm.fire_event.call_count, 1)
        with mock.patch("time.monotonic", return_value=105):
            self.request()
        self.assertEqual(self.vm.fire_event.call_count, 1)
        with mock.patch("time.monotonic", return_value=111):
            self.request()
        self.assertEqual(self.vm.fire_event.call_count, 2)

    def test_007_no_qdb(self):
        self.audiovm.untrusted_qdb = None
        self.request()
        self.vm.fire_event.assert_not_called()

    def test_010_watch(self):
        vm = mock.Mock()
        self.ext.on_domain_init_load(vm, "domain-load")
        vm.watch_qdb_path.assert_called_once_with("/audio-input-request/")


ALLOWED = "/audio-input-allowed/work"
CONFIG = "/audio-input-config/work"


class FakeQubesDB(dict):
    read = dict.get

    def __init__(self):
        super().__init__()
        self.calls = []

    def write(self, path, value):
        self.calls.append(("write", path))
        self[path] = value.encode()

    def rm(self, path):
        self.calls.append(("rm", path))
        self.pop(path, None)


class TestAudioVMSwitch(unittest.TestCase):
    def setUp(self):
        self.ext = mic.MicDeviceExtension()
        self.vm = mock.Mock()
        self.vm.name = "work"
        self.dom0 = self.make_audiovm("dom0")
        self.dom0_qdb = self.dom0.untrusted_qdb
        self.audiovm = self.make_audiovm("sys-audio")
        self.vm.audiovm = self.audiovm
        self.vm.app.domains = [self.dom0, self.vm, self.audiovm]
        self.device = self.ext.get_device(self.vm.app)

    def make_audiovm(self, name, running=True):
        audiovm = mock.Mock()
        audiovm.name = name
        audiovm.app = self.vm.app
        audiovm.is_running.return_value = running
        audiovm.features.check_with_netvm.return_value = False
        audiovm.untrusted_qdb = FakeQubesDB() if running else None
        return audiovm

    def attach_mic(self):
        asyncio.run(
            self.ext.on_device_pre_attach_mic(
                self.vm, "device-pre-attach:mic", self.device, {}
            )
        )

    def detach_mic(self):
        asyncio.run(
            self.ext.on_device_pre_detach_mic(
                self.vm, "device-pre-detach:mic", self.device.port
            )
        )

    def switch(self, newvalue):
        oldvalue, self.vm.audiovm = self.vm.audiovm, newvalue
        self.ext.on_property_set(
            self.vm, "property-set:audiovm", "audiovm", newvalue, oldvalue
        )

    def attached(self):
        return any(
            self.ext.on_device_list_attached_mic(
                self.vm, "device-list-attached:mic"
            )
        )

    def test_000_forged_entry_not_copied(self):
        self.audiovm.untrusted_qdb[CONFIG] = b"1"
        new_audiovm = self.make_audiovm("sys-audio2")
        self.switch(new_audiovm)
        self.assertEqual(new_audiovm.untrusted_qdb, {CONFIG: b"0"})

    def test_001_attach_follows_switch(self):
        new_audiovm = self.make_audiovm("sys-audio2")
        self.attach_mic()
        self.assertEqual(self.audiovm.untrusted_qdb, {CONFIG: b"1"})
        self.assertEqual(self.dom0_qdb, {ALLOWED: b"1"})
        self.switch(new_audiovm)
        self.assertEqual(new_audiovm.untrusted_qdb, {CONFIG: b"1"})
        self.switch(self.dom0)
        self.assertEqual(self.dom0_qdb, {ALLOWED: b"1", CONFIG: b"1"})
        self.detach_mic()
        self.switch(self.audiovm)
        self.assertEqual(self.audiovm.untrusted_qdb, {CONFIG: b"0"})
        self.assertEqual(self.dom0_qdb, {ALLOWED: b"0", CONFIG: b"0"})

    def test_002_dom0_audiovm(self):
        new_audiovm = self.make_audiovm("sys-audio2")
        self.vm.audiovm = self.dom0
        self.dom0_qdb[CONFIG] = b"1"
        self.assertTrue(self.attached())
        self.attach_mic()
        self.detach_mic()
        self.assertEqual(self.dom0_qdb, {ALLOWED: b"0", CONFIG: b"0"})
        self.assertEqual(self.dom0_qdb.calls.count(("write", CONFIG)), 2)
        self.ext.on_domain_qdb_create(self.vm, "domain-qdb-create")
        self.assertEqual(self.dom0_qdb.calls.count(("rm", CONFIG)), 1)
        self.attach_mic()
        self.switch(new_audiovm)
        self.assertEqual(new_audiovm.untrusted_qdb, {CONFIG: b"1"})
        self.assertEqual(self.dom0_qdb, {ALLOWED: b"1", CONFIG: b"0"})

    def test_003_audiovm_cannot_change_listing(self):
        self.audiovm.untrusted_qdb[CONFIG] = b"1"
        self.assertFalse(self.attached())
        self.attach_mic()
        self.audiovm.untrusted_qdb[CONFIG] = b"0"
        self.assertTrue(self.attached())

    def assert_mic_forgotten(self):
        self.assertNotIn(ALLOWED, self.dom0_qdb)
        later = self.make_audiovm("sys-audio3")
        self.switch(later)
        self.switch(self.dom0)
        self.assertEqual(self.dom0_qdb[CONFIG], b"0")
        self.assertEqual(later.untrusted_qdb, {CONFIG: b"0"})

    def test_004_no_audiovm_forgets_mic(self):
        self.attach_mic()
        self.switch(None)
        self.assert_mic_forgotten()

    def test_005_halted_new_audiovm_forgets_mic(self):
        self.attach_mic()
        self.switch(self.make_audiovm("sys-audio2", running=False))
        self.assert_mic_forgotten()

    def test_006_halted_old_audiovm_forgets_mic(self):
        self.attach_mic()
        self.audiovm.is_running.return_value = False
        self.switch(self.make_audiovm("sys-audio2"))
        self.assert_mic_forgotten()

    def test_007_domain_qdb_create_clears_dom0_state(self):
        self.dom0_qdb.update({ALLOWED: b"1", CONFIG: b"1"})
        self.ext.on_domain_qdb_create(self.vm, "domain-qdb-create")
        self.assertEqual(self.dom0_qdb, {})
        self.dom0_qdb[ALLOWED] = b"1"
        self.ext.on_domain_qdb_create(self.audiovm, "domain-qdb-create")
        self.assertEqual(self.dom0_qdb, {})

    def test_008_reset_audiovm_like_set(self):
        self.attach_mic()
        self.vm.audiovm = self.dom0
        self.ext.on_property_reset(
            self.vm, "property-reset:audiovm", "audiovm", self.audiovm
        )
        self.assertEqual(self.dom0_qdb, {ALLOWED: b"1", CONFIG: b"1"})
