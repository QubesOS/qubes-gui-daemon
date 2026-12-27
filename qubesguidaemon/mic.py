# -*- encoding: utf-8 -*-
#
# The Qubes OS Project, http://www.qubes-os.org
#
# Copyright (C) 2017 Marek Marczykowski-Górecki
#                               <marmarek@invisiblethingslab.com>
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

"""Microphone control extension"""

import asyncio
import subprocess
import sys
import time

import qubes.ext
import qubes.vm.adminvm
from qubes.device_protocol import Port, DeviceInterface, DeviceInfo


class MicDevice(DeviceInfo):
    """Microphone device info class"""

    # pylint: disable=too-few-public-methods)

    def __init__(self, backend_domain, product, manufacturer):
        port = Port(
            backend_domain=backend_domain, port_id="mic", devclass="mic"
        )
        super().__init__(
            port,
            product=product,
            manufacturer=manufacturer,
        )
        self._interfaces = [DeviceInterface("000000", devclass="mic")]

    @property
    def device_id(self) -> str:
        """
        Get identification of a device not related to port.
        """
        return "dom0:mic::m000000"


class MicDeviceExtension(qubes.ext.Extension):
    """
    Extension to control microphone access
    """

    #: minimum time (in seconds) between two audio-input-blocked events for
    #: the same qube
    blocked_event_interval = 10

    def __init__(self):
        super().__init__()
        self.last_blocked_event = {}

    @staticmethod
    def get_device(app):
        return MicDevice(
            app.domains[0], product="microphone", manufacturer="default"
        )

    @qubes.ext.handler("device-list:mic")
    def on_device_list_mic(self, vm, event):
        """List microphone device

        Currently, this assumes audio being handled in dom0. When adding support
        for GUI domain, this needs to be changed
        """
        return self.on_device_get_mic(vm, event, "mic")

    @qubes.ext.handler("device-get:mic")
    def on_device_get_mic(self, vm, event, port_id):
        """Get microphone device

        Currently, this assumes audio being handled in dom0. When adding support
        for GUI domain, this needs to be changed
        """
        # pylint: disable=unused-argument

        if not isinstance(vm, qubes.vm.adminvm.AdminVM):
            return

        if port_id != "mic":
            return

        yield self.get_device(vm.app)

    @qubes.ext.handler("device-list-attached:mic")
    def on_device_list_attached_mic(self, vm, event, persistent=None):
        """List attached microphone to the VM"""
        # pylint: disable=unused-argument

        if persistent is True:
            return

        audiovm = getattr(vm, "audiovm", None)

        if audiovm is None or not audiovm.is_running():
            return

        # An AudioVM can forge or hide the entry in its QubesDB, so ask dom0.
        # For dom0 itself the entry is the one its recording reads.
        dom0 = vm.app.domains[0]
        if audiovm == dom0:
            path = f"/audio-input-config/{vm.name}"
        else:
            path = f"/audio-input-allowed/{vm.name}"
        if dom0.untrusted_qdb.read(path) == b"1":
            # (device, options)
            yield self.get_device(vm.app), {}

    @qubes.ext.handler("device-pre-attach:mic")
    async def on_device_pre_attach_mic(self, vm, event, device, options):
        """Attach microphone to the VM"""
        # pylint: disable=unused-argument

        # there is only one microphone
        assert device == self.get_device(vm.app)
        if options:
            raise qubes.exc.QubesException(
                "Microphone assignment does not support user options"
            )

        audiovm = getattr(vm, "audiovm", None)

        if audiovm is None:
            raise qubes.exc.QubesException(f"VM {vm} has no AudioVM set")

        if not audiovm.is_running():
            raise qubes.exc.QubesVMNotRunningError(
                audiovm, f"Audio VM {audiovm} isn't running"
            )

        if audiovm.features.check_with_netvm(
            "supported-rpc.qubes.AudioInputEnable", False
        ):
            try:
                await audiovm.run_service_for_stdio(
                    f"qubes.AudioInputEnable+{vm.name}"
                )
            except subprocess.CalledProcessError:
                # pylint: disable=raise-missing-from
                raise qubes.exc.QubesVMError(
                    vm,
                    f"Failed to attach audio input from {audiovm} to {vm}: "
                    "pulseaudio agent not running",
                )
        else:
            audiovm.untrusted_qdb.write(f"/audio-input-config/{vm.name}", "1")
        vm.app.domains[0].untrusted_qdb.write(
            f"/audio-input-allowed/{vm.name}", "1"
        )

    # pylint: disable=unused-argument
    @qubes.ext.handler("device-pre-detach:mic")
    async def on_device_pre_detach_mic(self, vm, event, port):
        """Detach microphone from the VM"""

        # there is only one microphone
        assert port == self.get_device(vm.app).port

        audiovm = getattr(vm, "audiovm", None)

        if audiovm is None:
            raise qubes.exc.QubesException(f"VM {vm} has no AudioVM set")

        if not audiovm.is_running():
            raise qubes.exc.QubesVMNotRunningError(
                audiovm, f"Audio VM {audiovm} isn't running"
            )

        if audiovm.features.check_with_netvm(
            "supported-rpc.qubes.AudioInputDisable", False
        ):
            try:
                await audiovm.run_service_for_stdio(
                    f"qubes.AudioInputDisable+{vm.name}"
                )
            except subprocess.CalledProcessError:
                # pylint: disable=raise-missing-from
                raise qubes.exc.QubesVMError(
                    vm,
                    f"Failed to detach audio input from {audiovm} to {vm}: "
                    "pulseaudio agent not running",
                )
        else:
            audiovm.untrusted_qdb.write(f"/audio-input-config/{vm.name}", "0")
        vm.app.domains[0].untrusted_qdb.write(
            f"/audio-input-allowed/{vm.name}", "0"
        )

    @qubes.ext.handler("device-pre-assign:mic")
    async def on_device_assign_mic(self, vm, event, device, options):
        # pylint: disable=unused-argument

        if options:
            raise qubes.exc.QubesException(
                "Microphone assignment does not support user options"
            )

    @qubes.ext.handler("property-set:audiovm")
    def on_property_set(self, subject, event, name, newvalue, oldvalue=None):
        # pylint: disable=too-many-arguments
        if not subject.is_running() or newvalue == oldvalue:
            return
        old_running = oldvalue and oldvalue.is_running()
        new_running = newvalue and newvalue.is_running()
        if newvalue and not new_running:
            subject.log.warning(
                f"Cannot attach mic to {subject}: "
                f"AudioVM '{newvalue}' is powered off."
            )
        dom0 = subject.app.domains[0]
        allowed = f"/audio-input-allowed/{subject.name}"
        config = f"/audio-input-config/{subject.name}"
        mic_allowed = "0"
        if old_running and new_running:
            # Take the state from dom0: an AudioVM is untrusted and may forge
            # the entry to get access to the physical microphone.
            if dom0.untrusted_qdb.read(allowed) == b"1":
                mic_allowed = "1"
        else:
            # The microphone does not move, so forget the authorization: it
            # must not come back on a later switch.
            dom0.untrusted_qdb.rm(allowed)
        if oldvalue == dom0:
            # dom0 stops serving the qube, do not leave its recording armed
            dom0.untrusted_qdb.write(config, "0")
        if new_running:
            newvalue.untrusted_qdb.write(config, mic_allowed)

    @qubes.ext.handler("property-reset:audiovm")
    def on_property_reset(self, subject, event, name, oldvalue=None):
        self.on_property_set(subject, event, name, subject.audiovm, oldvalue)

    @qubes.ext.handler("domain-init", "domain-load")
    def on_domain_init_load(self, vm, event):
        """Watch recording requests, in case this qube is an AudioVM"""
        # pylint: disable=unused-argument
        vm.watch_qdb_path("/audio-input-request/")

    @qubes.ext.handler("domain-qdb-change:/audio-input-request/")
    def on_audio_input_request(self, vm, event, path):
        """A qube asked its AudioVM (*vm*) to start recording.

        If the microphone is not attached to that qube, fire
        ``audio-input-blocked`` event on it, so the GUI can tell the user.

        .. event:: audio-input-blocked (subject, event)

            A qube tried to record audio, but the microphone is not attached
            to it. Fired at most once every
            :py:attr:`blocked_event_interval` seconds for the same qube.
        """
        # pylint: disable=unused-argument
        untrusted_name = path[len("/audio-input-request/") :]
        try:
            target = vm.app.domains[untrusted_name]
        except KeyError:
            return
        # the AudioVM can only report about qubes it serves
        if getattr(target, "audiovm", None) != vm:
            return
        qdb = vm.untrusted_qdb
        if qdb is None or qdb.read(path) != b"1":
            return
        if qdb.read(f"/audio-input-config/{target.name}") == b"1":
            # microphone is attached
            return
        now = time.monotonic()
        last = self.last_blocked_event.get(target.name)
        if last is not None and now - last < self.blocked_event_interval:
            return
        self.last_blocked_event[target.name] = now
        target.fire_event("audio-input-blocked")

    @qubes.ext.handler("domain-qdb-create")
    def on_domain_qdb_create(self, vm, event):
        dom0 = vm.app.domains[0]
        # a new QubesDB has no microphone attached: not the one of this qube,
        # and not those of the qubes this AudioVM serves
        for qube in vm.app.domains:
            if qube == vm or getattr(qube, "audiovm", None) == vm:
                dom0.untrusted_qdb.rm(f"/audio-input-allowed/{qube.name}")
        if vm.audiovm != dom0:
            # do not leave a recording armed from an earlier start
            dom0.untrusted_qdb.rm(f"/audio-input-config/{vm.name}")
        if vm.audiovm and vm.audiovm.is_running():
            # Remove previous config, status and request entries on audiovm start
            vm.audiovm.untrusted_qdb.rm(f"/audio-input-config/{vm.name}")
            vm.audiovm.untrusted_qdb.rm(f"/audio-input/{vm.name}")
            vm.audiovm.untrusted_qdb.rm(f"/audio-input-request/{vm.name}")

    async def attach_and_notify(self, vm, assignment):
        # bypass DeviceCollection logic preventing double attach
        device = assignment.device
        if assignment.mode.value == "ask-to-attach":
            allowed = await qubes.ext.utils.confirm_device_attachment(
                device, {vm: assignment}
            )
            allowed = allowed.strip()
            if vm.name != allowed:
                return
        await self.on_device_pre_attach_mic(
            vm, "device-pre-attach:mic", device, assignment.options
        )
        await vm.fire_event_async(
            "device-attach:mic", device=device, options=assignment.options
        )

    @qubes.ext.handler("domain-start")
    async def on_domain_start(self, vm, _event, **_kwargs):
        # pylint: disable=unused-argument
        to_attach = {}
        assignments = vm.devices["mic"].get_assigned_devices()
        # the most specific assignments first
        for assignment in reversed(sorted(assignments)):
            for device in assignment.devices:
                if isinstance(device, qubes.device_protocol.UnknownDevice):
                    continue
                if device.attachment:
                    continue
                if not assignment.matches(device):
                    print(
                        "Unrecognized identity, skipping attachment of device "
                        f"from the port {assignment}",
                        file=sys.stderr,
                    )
                    continue
                # chose first assignment (the most specific) and ignore rest
                if device not in to_attach:
                    # make it unique
                    to_attach[device] = assignment.clone(device=device)
        for assignment in to_attach.values():
            asyncio.ensure_future(self.attach_and_notify(vm, assignment))

    @qubes.ext.handler("domain-shutdown")
    async def on_domain_shutdown(self, vm, _event, **_kwargs):
        # pylint: disable=unused-argument
        mic = self.get_device(vm.app)
        if mic in vm.devices["mic"].get_attached_devices():
            asyncio.ensure_future(
                vm.fire_event_async("device-detach:mic", port=mic.port)
            )
