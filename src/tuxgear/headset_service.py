"""A50 X settings (sidetone, noise gate, base station brightness), written on click off the GUI thread.

The base reports none of these values, so the last value TuxGear set is kept in the ProfileStore and shown.
Device calls run on a serial worker per base; results come back to the GUI thread as closures, so the
ProfileStore and all public signals stay on the GUI thread. Only set_sidetone, set_noise_gate and set_brightness
write.
"""
import errno
import logging
import os
import time
from dataclasses import dataclass, replace

from PyQt6.QtCore import QObject, pyqtSignal

from tuxgear.controls.astro_a50x import (CommandRefused, HeadsetLink, HeadsetRef, NoAck, find_headsets,
                                         set_brightness, set_noise_gate, set_sidetone)
from tuxgear import headsetcontrol
from tuxgear.headsetcontrol import CAP_LIGHTS, CAP_SIDETONE, NotConfirmed, HcHeadset
from tuxgear.hidraw import transact
from tuxgear.i18n import tr
from tuxgear.mouse_service import Serial
from tuxgear.profiles import ProfileStore, ProfileStoreError, store_problem

log = logging.getLogger(__name__)

# shortcut: one base per user, so all A50 X bases share these values; key by serial once the base reports one.
HEADSET_KEY = "046d:0b0b"
DEVICE_ERRORS = (NoAck, OSError, CommandRefused, NotConfirmed)


@dataclass(frozen=True)
class HeadsetState:
    ref: HeadsetRef
    sidetone: int | None  # None: unknown, TuxGear has not set it yet
    brightness: int | None
    noise_gate: int | None = None
    writable: bool = True


def headsetcontrol_refs(heads: list[HcHeadset]) -> list[HeadsetRef]:
    """A ref per headset HeadsetControl reports with a setting we offer; the others get no page settings."""
    refs = []
    for h in heads:
        settings = tuple(s for cap, s in ((CAP_SIDETONE, "sidetone"), (CAP_LIGHTS, "brightness")) if cap in h.caps)
        if settings:
            key = f"{h.vid:04x}:{h.pid:04x}"
            refs.append(HeadsetRef(h.name, f"headsetcontrol:{key}", key, settings, (0, 100), "headsetcontrol"))
    return refs


def explain(e: Exception) -> str:
    """One translated line for a failed write."""
    if isinstance(e, NotConfirmed):
        return tr("The headset did not confirm the change.")
    if isinstance(e, NoAck):
        return tr("The base station did not confirm the change.")
    if isinstance(e, PermissionError):
        return tr("No permission to open the device. Install the udev rule, see README.")
    if isinstance(e, OSError):
        return tr("The base station is not reachable ({error}).").format(error=e)
    return tr("TuxGear does not send this command ({error}).").format(error=e)


class HeadsetService(QObject):
    headsets = pyqtSignal(object)  # list[HeadsetState] found by the latest discovery
    changed = pyqtSignal(object)  # HeadsetState after a confirmed write
    problem = pyqtSignal(str, str)  # node, translated message
    _gui = pyqtSignal(object)  # a closure to run on the GUI thread

    def __init__(self, store: ProfileStore, find=find_headsets, transport=transact, experimental=lambda: False,
                 hc_write=headsetcontrol.write):
        super().__init__()
        self.store, self._find, self._transport = store, find, transport
        self._experimental, self._hc_write = experimental, hc_write
        self._states: dict[str, HeadsetState] = {}  # node -> confirmed values, every base seen this session
        self._wanted: dict[str, dict[str, int]] = {}  # node -> setting -> value clicked, not confirmed yet
        self._confirmed: dict[str, dict[str, int]] = {}  # key -> setting -> value acknowledged this session
        self._workers: dict[str | None, Serial] = {}  # None = discovery
        # shortcut: one worker per node seen this session; prune when bases come and go often.
        self._stopped = False
        self._gui.connect(self._run)

    def _run(self, fn) -> None:
        fn()

    def _post(self, owner: str | None, key: str, job) -> None:
        if self._stopped:
            return
        worker = self._workers.get(owner)
        if worker is None:
            worker = self._workers[owner] = Serial("tuxgear-headset")
            worker.start()
        worker.put(key, job)

    def stop(self) -> None:
        self._stopped = True
        workers = list(self._workers.values())
        for w in workers:
            w.stop()
        deadline = time.monotonic() + 3
        for w in workers:
            w.join(max(0.0, deadline - time.monotonic()))

    def discover(self) -> None:
        """Find the bases. Reads nothing from them: they report neither value."""
        def work():
            refs = self._find()
            self._gui.emit(lambda: self._found(refs))
        self._post(None, "discover", work)

    def _found(self, refs: list[HeadsetRef]) -> None:
        if self._stopped:
            return
        found = []
        for r in refs:
            values = {**self.store.headset(r.key), **self._confirmed.get(r.key, {})}
            found.append(HeadsetState(r, values.get("sidetone"), values.get("brightness"), values.get("noise_gate"),
                                      r.via == "hidraw" or bool(self._experimental())))
        self._states.update((s.ref.node, s) for s in found)
        self.headsets.emit(found)

    def requested(self, node: str) -> HeadsetState | None:
        """The confirmed values with the clicked ones not confirmed yet; None for a base never found."""
        state = self._states.get(node)
        return state and replace(state, **self._wanted.get(node, {}))

    def set_sidetone(self, node: str, value: int) -> None:
        self._set(node, "sidetone", value, set_sidetone)

    def set_brightness(self, node: str, value: int) -> None:
        self._set(node, "brightness", value, set_brightness)

    def set_noise_gate(self, node: str, value: int) -> None:
        self._set(node, "noise_gate", value, set_noise_gate)

    def _set(self, node: str, name: str, value: int, write) -> None:
        state = self.requested(node)
        if state is None or getattr(state, name) == value:
            return  # never found, or nothing to change: nothing is sent
        if not state.writable or (state.ref.via == "headsetcontrol" and not self._experimental()):
            self.problem.emit(node, tr('Changing settings on this headset needs "Allow changes on untested devices".'))
            return
        self._wanted.setdefault(node, {})[name] = value
        ref = state.ref
        link = HeadsetLink(ref, self._transport)

        def work():
            try:
                if ref.via == "headsetcontrol":
                    vid, pid = (int(x, 16) for x in ref.key.split(":"))
                    if name == "sidetone":
                        self._hc_write(vid, pid, "-s", round(value * 128 / 6))
                    else:
                        self._hc_write(vid, pid, "-l", 1 if value else 0)
                else:
                    # a hidraw number freed by an unplugged base can belong to another device by now
                    if node not in {r.node for r in self._find()}:
                        raise OSError(errno.ENODEV, os.strerror(errno.ENODEV))
                    write(link, value)
                error = None
            except DEVICE_ERRORS as e:
                error = explain(e)
            except Exception:  # a bug must still settle the click, or the request stays stuck
                log.debug("headset write failed", exc_info=True)
                error = explain(NoAck())
            self._gui.emit(lambda: self._settled(node, name, value, error))
        self._post(node, name, work)  # a click still pending for this setting is replaced

    def _settled(self, node: str, name: str, value: int, error: str | None) -> None:
        if self._wanted[node].get(name) == value:
            del self._wanted[node][name]  # a newer click stays requested until its own answer
        if error is not None:
            self.problem.emit(node, error)
            return
        key = self._states[node].ref.key
        self._confirmed.setdefault(key, {})[name] = value
        try:
            self.store.set_headset_value(key, name, value)
            line = None
        except ProfileStoreError as e:
            line = store_problem(str(e), unreadable=self.store.broken)
        state = self._states[node] = replace(self._states[node], **{name: value})  # the base has it now
        self.changed.emit(state)
        if line is not None:
            self.problem.emit(node, line)
