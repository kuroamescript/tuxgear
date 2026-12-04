"""Mouse settings off the GUI thread, and re-applying the saved profile when a mouse connects.

Every device call runs on a serial worker thread per mouse. Results come back to the GUI thread as
closures through one queued signal, so the ProfileStore and all public signals stay on the GUI thread.
"""
import logging
import os
import select
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace

from PyQt6.QtCore import QObject, pyqtSignal

from tuxgear.controls.hidpp_mouse import (
    ANALOG, LOD_CHOICES, ONBOARD, RATE, VERIFIED_MICE, CommandRefused, HidppError, Mismatch, MouseLink, MouseRef,
    NoAnswer, UnusableValue, analog_caps, analog_text, apply_profile, attempt, check_unit, dpi_choices, dpi_setting, dpi_text,
    find_mice, onboard, rate_choices, read_analog, read_dpi, read_rate, restore_mouse_profile, value_text, write_analog,
    write_dpi)
from tuxgear.drivers.hidpp import LONG, SHORT
from tuxgear.hidraw import transact
from tuxgear.i18n import tr
from tuxgear.profiles import MAX_STAGES, Analog, Profile, ProfileStore, ProfileStoreError

log = logging.getLogger(__name__)
RECONFIGURE = 0x1D4B  # its event with byte 5 == 1 asks the host to set the device up again
BURST_S = 2.0  # one apply per connect burst (receiver link notification, then the 0x1D4B event)
# A plain ValueError is a bug: it reaches the worker's log instead of turning into a problem line.
DEVICE_ERRORS = (NoAnswer, HidppError, OSError, CommandRefused, UnusableValue)  # Mismatch is an UnusableValue


@dataclass(frozen=True)
class MouseState:
    ref: MouseRef
    onboard: bool
    dpi: int
    lod: int
    rate_hz: int  # shown read-only: the measured mouse acknowledges rate writes but keeps its rate
    dpi_choices: tuple[int, ...]
    rate_choices: tuple[int, ...]
    analog: tuple[Analog, ...]
    analog_limits: tuple[int, int, int]  # max actuation, rapid trigger, haptics
    writable: bool
    onboard_profiles: bool = True  # the mouse has 0x8100
    answering: bool = True  # False: known and its node is still there, but the last discovery got no answer


def explain(e: Exception) -> str:
    """One translated line for a failed device call."""
    if isinstance(e, NoAnswer):
        return tr("The mouse did not answer.")
    if isinstance(e, HidppError):
        return tr("The mouse refused the request (HID++ error 0x{code:02X}).").format(code=e.code)
    if isinstance(e, Mismatch):
        return tr("The mouse reports {value}.").format(value=value_text(e.value))
    if isinstance(e, PermissionError):
        return tr("No permission to open the device. Install the udev rule, see README.")
    if isinstance(e, OSError):
        return tr("The mouse is not reachable ({error}).").format(error=e)
    if isinstance(e, CommandRefused):
        return tr("TuxGear does not send this command ({error}).").format(error=e)
    return tr("The mouse sent a value TuxGear cannot use ({error}).").format(error=e)


def connect_slot(f: bytes, reconfigure: dict[int, int]) -> int | None:
    """The receiver slot a frame announces as (re)connected, else None."""
    if len(f) >= 5 and f[0] == SHORT and f[2] == 0x41 and not f[4] & 0x40:  # bit 6 clear: link established
        return f[1]
    if len(f) >= 6 and f[0] == LONG and f[3] == 0 and f[5] == 1 and f[2] and reconfigure.get(f[1]) == f[2]:
        return f[1]
    return None


class ConnectionWatcher(threading.Thread):
    """Listens on a hidraw node for connect notifications; ends quietly when the node goes away."""

    def __init__(self, node: str, on_event: Callable[[int], None], opener=os.open,
                 reconfigure: dict[int, int] | None = None):
        super().__init__(name="tuxgear-watch", daemon=True)
        self.node, self._on_event, self._opener = node, on_event, opener
        self.reconfigure = {} if reconfigure is None else reconfigure  # slot -> 0x1D4B feature index
        self._stop_flag = threading.Event()

    def stop(self) -> None:
        self._stop_flag.set()

    def run(self) -> None:
        try:
            fd = self._opener(self.node, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            return
        try:
            while not self._stop_flag.is_set():
                if not select.select([fd], [], [], 0.5)[0]:
                    continue
                try:
                    f = os.read(fd, 64)
                except BlockingIOError:
                    continue
                if not f:
                    return  # node gone
                if (slot := connect_slot(f, self.reconfigure)) is not None:
                    self._on_event(slot)
        except OSError:
            return  # node gone; a later discovery starts a new watcher
        finally:
            os.close(fd)


class Serial(threading.Thread):
    """Runs queued jobs one at a time. A job queued under a key that is still pending replaces it."""

    def __init__(self, name: str = "tuxgear-mouse") -> None:
        super().__init__(name=name, daemon=True)
        self._cond = threading.Condition()
        self._pending: dict = {}
        self._stopped = False

    def put(self, key, job: Callable[[], None], clear: bool = False) -> None:
        with self._cond:
            if clear:
                self._pending.clear()
            self._pending[key] = job
            self._cond.notify()

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._pending.clear()
            self._cond.notify()

    def run(self) -> None:
        while True:
            with self._cond:
                while not self._pending and not self._stopped:
                    self._cond.wait()
                if self._stopped:
                    return
                job = self._pending.pop(next(iter(self._pending)))
            try:
                job()
            except Exception:  # a bug in one job must not stop the device's worker
                log.exception("%s job failed", self.name)


def _feature_index(link: MouseLink, feature: int) -> int | None:
    try:
        return link.call(0x0000, 0, feature.to_bytes(2, "big"))[0]
    except HidppError as e:
        return None if e.code == 0x08 else 0  # busy says nothing about the feature


def _with(t: tuple, i: int, v) -> tuple:
    return t[:i] + (v,) + t[i + 1:]


class MouseService(QObject):
    mice = pyqtSignal(object)  # list[MouseState] found by the latest discovery
    changed = pyqtSignal(object)  # MouseState after a confirmed write or apply
    problem = pyqtSignal(str, str)  # unit id, translated message
    store_error = pyqtSignal(str)
    discover_failed = pyqtSignal(str)  # translated cause
    _gui = pyqtSignal(object)  # a closure to run on the GUI thread

    def __init__(self, store: ProfileStore, experimental: Callable[[], bool], find=find_mice, transport=transact,
                 opener=os.open):
        super().__init__()
        self.store, self._experimental = store, experimental
        self._find, self._transport, self._opener = find, transport, opener
        self._states: dict[str, MouseState] = {}  # every mouse seen in this session
        self._present: set[str] = set()  # unit ids found by the latest discovery
        self._wanted: dict[str, Profile] = {}  # active profile plus edits not yet confirmed
        self._switches: dict[str, int] = {}  # unit id -> profile activations; an edit saves only where it was made
        # shortcut: workers live until stop(), one per mouse ever seen; prune them if many mice come and go.
        self._workers: dict[str | None, Serial] = {}  # None = discovery
        self._locks: dict[str, threading.Lock] = {}  # unit id -> held by each job and by discovery's reads of it
        self._watchers: dict[str, ConnectionWatcher] = {}
        self._reconfigure: dict[str, dict[int, int]] = {}  # node -> slot -> 0x1D4B index
        self._applied: dict[str, float] = {}  # unit id -> last background apply; only its worker touches it
        self._clock = time.monotonic
        self._stopped = False
        self._gui.connect(self._run)

    def _run(self, fn) -> None:
        fn()

    # --- threads -------------------------------------------------------------------------------

    def _post(self, owner: str | None, key, job: Callable[[], None], clear: bool = False) -> None:
        if self._stopped:
            return
        worker = self._workers.get(owner)
        if worker is None:
            worker = self._workers[owner] = Serial()
            worker.start()
        worker.put(key, job, clear)

    def _lock(self, uid: str) -> threading.Lock:
        return self._locks.setdefault(uid, threading.Lock())  # setdefault is atomic: one lock per mouse, any thread

    def _job(self, uid: str, work: Callable[[], Callable[[], None] | None]) -> Callable[[], None]:
        """Run work on the worker; its returned closure, or the error as a problem line, goes to the GUI."""
        lock = self._lock(uid)

        def run() -> None:
            with lock:
                if self._stopped:
                    return  # it waited for the lock past stop(): no device I/O after that
                try:
                    then = work()
                except DEVICE_ERRORS as e:
                    msg = explain(e)
                    self._gui.emit(lambda: self.problem.emit(uid, msg))
                    return
                if then is not None:
                    self._gui.emit(then)
        return run

    def stop(self) -> None:
        self._stopped = True
        threads = [*self._workers.values(), *self._watchers.values()]
        for t in threads:
            t.stop()
        deadline = time.monotonic() + 3
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))

    # --- reading -------------------------------------------------------------------------------

    def _writable(self, ref: MouseRef) -> bool:
        return ref.model in VERIFIED_MICE or bool(self._experimental())

    def _read(self, link: MouseLink) -> MouseState:
        """Worker side: the mouse's current values."""
        check_unit(link)  # its last node and slot may belong to another device now
        x, _, lod = read_dpi(link)
        buttons, *limits = analog_caps(link) if link.has(ANALOG) else (0, 0, 0, 0)
        has_rate = link.has(RATE)
        return MouseState(link.ref, link.has(ONBOARD) and onboard(link), x, lod,
                          read_rate(link) if has_rate else 0, tuple(dpi_choices(link)),
                          tuple(rate_choices(link)) if has_rate else (),
                          tuple(read_analog(link, b) for b in range(buttons)), tuple(limits),
                          self._writable(link.ref), link.has(ONBOARD))

    def _reread(self, uid: str, link: MouseLink, lines: list[str]) -> Callable[[], None]:
        """Worker side: read the values back after a write; the closure reports lines and the new state."""
        try:
            fresh = self._read(link)
        except DEVICE_ERRORS as e:
            fresh, lines = None, lines or [explain(e)]
        return lambda: self._settled(uid, lines, fresh)

    def _settled(self, uid: str, lines: list[str], fresh: MouseState | None) -> None:
        if fresh is not None:
            self._states[uid] = fresh
            self.changed.emit(fresh)
        # after `changed`: a `changed` ends a shown problem (tray), so the new lines must come last
        for line in lines:
            self.problem.emit(uid, line)

    def discover(self) -> None:
        known = dict(self._states)  # taken here: _states belongs to the GUI thread
        self._post(None, "discover", lambda: self._discover(known))

    def _discover(self, known: dict[str, MouseState]) -> None:
        try:
            refs = self._find(transport=self._transport)
        except OSError as e:  # e.g. no permission on a receiver node; the known mice stay as they are
            msg = explain(e)
            self._gui.emit(lambda: self.discover_failed.emit(msg))
            return
        found, errors, done = [], {}, set()
        # Each mouse's lock is held from its read until `mice` is on its way: the read never runs beside one of
        # the mouse's jobs, and no later job's result reaches the GUI before this older read.
        with ExitStack() as held:
            # A known mouse that still answers at its last place stays, even when find missed it or found it
            # only on a node that fails.
            for ref in dict.fromkeys([*refs, *(s.ref for s in known.values())]):
                if ref.unit_id in done:
                    continue
                if ref.unit_id not in errors:  # its first place; a failed one stays in errors, still locked
                    held.enter_context(self._lock(ref.unit_id))
                if self._stopped:
                    return  # it waited for the lock past stop(): no device I/O after that
                link = MouseLink(ref, self._transport)
                try:
                    found.append((self._read(link), _feature_index(link, RECONFIGURE)))
                    done.add(ref.unit_id)
                except DEVICE_ERRORS as e:
                    errors.setdefault(ref.unit_id, explain(e))
            # One that answers nowhere stays as not answering while its node exists (switched off, out of range),
            # so its page and profiles stay; without the node (receiver unplugged) it is gone.
            for uid, state in known.items():
                if uid not in done and os.path.exists(state.ref.node):
                    found.append((replace(state, answering=False), None))
            self._gui.emit(lambda: self._found(found, errors))

    def _found(self, found: list[tuple[MouseState, int | None]], errors: dict[str, str]) -> None:
        if self._stopped:
            return
        appeared, lines, back = [], [], []
        for state, index in found:
            uid, ref = state.ref.unit_id, state.ref
            prev = self._states.get(uid)  # never newer than this read: its jobs waited until this call was queued
            self._states[uid] = state
            reconfigure = self._reconfigure.setdefault(ref.node, {})
            if index is not None:  # None: not answering or busy, the index found before still holds
                reconfigure[ref.dev] = index
            self._watch(ref.node)
            if not state.answering:
                if prev is None or prev.answering:  # the cause once, when it stops answering
                    lines.append((uid, errors.get(uid, tr("The mouse did not answer."))))
                continue
            if prev is not None and not prev.answering:
                back.append(state)
            # Only onboard values are the mouse's own (a mouse without 0x8100 always is): the snapshot
            # "Mouse profile" restores later.
            if (not self.store.broken and (state.onboard or not state.onboard_profiles) and state.analog
                    and self.store.snapshot(uid) is None):
                try:
                    self.store.set_snapshot(uid, state.analog)
                except ProfileStoreError as e:
                    self.store_error.emit(str(e))
            # Onboard after host mode, or on another node: it was replugged or switched off and lost the
            # profile, maybe without an event we saw. A refused host mode stays onboard, so this never loops.
            if state.onboard and (uid not in self._present or not prev.onboard or prev.ref.node != ref.node):
                appeared.append(uid)
            elif not state.onboard_profiles and uid not in self._present:
                appeared.append(uid)  # no mode to read: first discovery, or back after being gone
        self._present = {s.ref.unit_id for s, _ in found if s.answering}
        self.mice.emit([s for s, _ in found])
        # after `mice`, so the lines reach the controls built for this list
        for uid, line in lines:
            self.problem.emit(uid, line)
        for state in back:
            self.changed.emit(state)  # answering again: a confirmed state that ends the "no answer" line
        # A mouse that connected before TuxGear ran (or while it missed the event) gets its profile now.
        for uid in appeared:
            self._auto_apply(uid)

    # --- connect events --------------------------------------------------------------------------

    def _watch(self, node: str) -> None:
        w = self._watchers.get(node)
        if w is None or not w.is_alive():
            w = ConnectionWatcher(node, lambda slot: self._gui.emit(lambda: self._on_event(node, slot)),
                                  self._opener, self._reconfigure[node])
            self._watchers[node] = w
            w.start()

    def _on_event(self, node: str, slot: int) -> None:
        if self._stopped:
            return
        # the mouse found there last, not an older one that used the same slot before
        uid = next((u for u, s in self._states.items()
                    if (s.ref.node, s.ref.dev) == (node, slot) and u in self._present), None)
        if uid is None or not self._states[uid].answering:
            self.discover()  # a mouse not read (again) yet: discovery applies its profile in onboard mode
        else:
            self._auto_apply(uid)

    def _auto_apply(self, uid: str) -> None:
        state = self._states[uid]
        # wanted includes edits queued before this job, so applying it never undoes them
        profile = self._wanted.get(uid) or self.store.active(uid)
        if self.store.broken or not self.store.auto_apply or profile is None or not self._writable(state.ref):
            return
        link = MouseLink(state.ref, self._transport)

        def work():
            if uid in self._applied and self._clock() - self._applied[uid] < BURST_S:
                return None  # the second event of the same connect burst
            try:
                check_unit(link)
                read_dpi(link)  # the readiness check verified on the device: 0x2202 must answer before an apply
            except DEVICE_ERRORS:
                return None  # not answering (yet), or another device took its slot: the next event tries again
            lines = apply_profile(link, profile)
            self._applied[uid] = self._clock()
            return self._reread(uid, link, lines)
        # its own key: a background apply must never replace the user's pending "activate"
        self._post(uid, "auto", self._job(uid, work))

    # --- user actions --------------------------------------------------------------------------

    def _ready(self, uid: str) -> MouseState | None:
        state = self._states.get(uid)
        if state is not None and not self._writable(state.ref):
            self.problem.emit(uid, tr('Changing settings on this mouse needs "Allow changes on untested devices".'))
            return None
        return state

    def requested(self, unit_id: str) -> Profile | None:
        """The active profile with the edits not confirmed yet; None while "Mouse profile" is active."""
        return self._wanted.get(unit_id) or self.store.active(unit_id)

    def set_auto_apply(self, value: bool) -> None:
        try:
            self.store.set_auto_apply(value)
        except ProfileStoreError as e:
            self.store_error.emit(str(e))

    def activate(self, unit_id: str, name: str | None) -> None:
        # "Mouse profile" is the way back and must always work, so only a saved profile needs writable
        state = self._ready(unit_id) if name is not None else self._states.get(unit_id)
        if state is None:
            return
        try:
            self.store.set_active(unit_id, name)
        except ValueError:  # no such profile (e.g. deleted meanwhile)
            self.problem.emit(unit_id, tr('There is no profile "{name}".').format(name=name))
            return
        except ProfileStoreError as e:
            self.store_error.emit(str(e))
            if name is not None:
                return  # "Mouse profile" is the way back, so it still restores with a broken file
        self._wanted.pop(unit_id, None)
        self._switches[unit_id] = self._switches.get(unit_id, 0) + 1
        link = MouseLink(state.ref, self._transport)
        if name is None:
            snapshot = self.store.snapshot(unit_id)

            def work():
                check_unit(link)
                try:
                    restore_mouse_profile(link, snapshot)
                    lines = []
                except DEVICE_ERRORS as e:
                    lines = [explain(e)]
                return self._reread(unit_id, link, lines)
        else:
            profile = self.store.active(unit_id)

            def work():
                check_unit(link)
                return self._reread(unit_id, link, apply_profile(link, profile))
        # edits queued for the previous profile are dropped
        self._post(unit_id, "activate", self._job(unit_id, work), clear=True)

    def set_stage(self, unit_id: str, index: int) -> None:
        self._edit(unit_id, "dpi", lambda p: replace(p, active_stage=index))

    def set_stages(self, unit_id: str, stages: tuple[int, ...], active: int) -> None:
        self._edit(unit_id, "dpi", lambda p: replace(p, dpi_stages=tuple(stages), active_stage=active))

    def set_lod(self, unit_id: str, lod: int) -> None:
        self._edit(unit_id, "dpi", lambda p: replace(p, lod=lod))

    def set_analog(self, unit_id: str, button: int, value: Analog) -> None:
        self._edit(unit_id, ("analog", button), lambda p: replace(p, analog=_with(p.analog, button, value)))

    def _own_profile(self, uid: str, own: Profile) -> Profile | None:
        """First edit on "Mouse profile": save the current values as a new profile and activate it."""
        taken = {p.name for p in self.store.profiles(uid)}
        name, n = own.name, 2
        while name in taken:  # never overwrite a profile the user kept
            name, n = f"{own.name} {n}", n + 1
        try:
            self.store.put(uid, replace(own, name=name))
        except ProfileStoreError as e:
            self.store_error.emit(str(e))
            return None
        self.activate(uid, name)
        own = self.store.active(uid)
        if own is not None:
            self.problem.emit(uid, tr('New profile "{name}" created. Go back with Mouse profile.').format(name=name))
        return own

    def _edit(self, uid: str, key, change: Callable[[Profile], Profile]) -> None:
        state = self._ready(uid)
        if state is None:
            return
        if key == "dpi":
            setting = dpi_setting(state.lod in LOD_CHOICES)
        else:
            b = key[1]
            setting = (tr("Left button"), tr("Right button"))[b] if 0 <= b < 2 else tr("Buttons")
        base = self._wanted.get(uid) or self.store.active(uid)
        own = base is None
        if own:  # "Mouse profile" is active: the edit starts an own profile from the current values
            base = Profile(tr("Own profile"), (state.dpi,), 0, state.rate_hz, state.lod, state.analog)
        w = change(base)
        if w == base:  # e.g. the active stage clicked again: no "Own profile", no host mode, nothing sent
            return
        # Validate before anything is saved or sent; a bad value is a problem line, never an exception.
        if (not 1 <= len(w.dpi_stages) <= MAX_STAGES or not 0 <= w.active_stage < len(w.dpi_stages)
                or len(w.analog) != len(base.analog) or (w.lod != base.lod and w.lod not in LOD_CHOICES)):
            self.problem.emit(uid, tr("{setting}: the mouse does not support this value.").format(setting=setting))
            return
        if own:
            created = self._own_profile(uid, base)
            if created is None:
                return  # the store refused the new profile; store_error says why
            w = replace(w, name=created.name)
        self._wanted[uid] = w
        switch = self._switches.get(uid, 0)
        link = MouseLink(state.ref, self._transport)
        if key == "dpi":
            dpi = w.dpi_stages[w.active_stage]
            write, show = lambda: write_dpi(link, dpi, w.lod), dpi_text
        else:
            write, show = lambda: write_analog(link, b, w.analog[b]), analog_text

        def work():
            lines: list[str] = []
            try:
                check_unit(link)
                if attempt(lines, setting, write, show):
                    return lambda: self._confirm(uid, key, w, switch)
                settle = self._reread(uid, link, lines)  # the control snaps back to what the mouse reports
            except DEVICE_ERRORS as e:  # no answer or node gone: nothing to read back
                msg = explain(e)
                settle = lambda: self._settled(uid, [msg], None)  # noqa: E731

            def rejected():
                if self._wanted.get(uid) is w:  # a newer edit stays requested until its own answer
                    del self._wanted[uid]  # the next edit starts from the saved profile
                settle()
            return rejected
        self._post(uid, key, self._job(uid, work))

    def _confirm(self, uid: str, key, w: Profile, switch: int) -> None:
        if self._wanted.get(uid) is w:
            del self._wanted[uid]
        saved, state = self.store.active(uid), self._states[uid]
        if key == "dpi":
            new = saved and replace(saved, dpi_stages=w.dpi_stages, active_stage=w.active_stage, lod=w.lod)
            state = replace(state, dpi=w.dpi_stages[w.active_stage], lod=w.lod)
        else:
            b = key[1]
            new = saved and replace(saved, analog=_with(saved.analog, b, w.analog[b]))
            state = replace(state, analog=_with(state.analog, b, w.analog[b]))
        # not into a profile activated meanwhile; a rename of the active one keeps it the same profile
        if new is not None and self._switches.get(uid, 0) == switch:
            try:
                self.store.put(uid, new)
            except ProfileStoreError as e:
                self.store_error.emit(str(e))
        self._states[uid] = state
        self.changed.emit(state)
