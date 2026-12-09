"""Equalizer, surround profiles and output switching for the connected Logitech USB headset, off the GUI thread.

Every pw-cli, pw-dump, pactl and systemctl call runs on one serial worker; results come back to the GUI
thread as closures, so the ProfileStore and all public signals stay on the GUI thread. The sound conf is
TuxGear's own file and is written on the GUI thread (file I/O only, at most once per second while a
slider moves). PipeWire is restarted only by restart_audio().
"""
import json
import logging
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from tuxgear.i18n import tr
from tuxgear.mouse_service import Serial
from tuxgear.profiles import ProfileStore, ProfileStoreError, store_problem
from tuxgear.sound_config import (
    A50X, CONF_PATH, DEFAULT_EXCEPTIONS, EQ_NODE, FREQS, GAIN_RANGE, NAME_MAX, PREAMP_RANGE, PRESETS, SoundSettings,
    SurroundProfile, Target, clamped, conf_target, live_params, node_name, pick_target, wav_problem, write_conf)

log = logging.getLogger(__name__)

TOOLS = ("pw-cli", "pw-dump", "pactl", "systemctl")
RESTART = ("systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber")
SINKS = ("pactl", "-f", "json", "list", "sinks")
WRITE_DELAY_MS = 1000
SINK_WAIT_S = 10  # how long restart_audio waits for the sinks to come back
DEFAULT = SoundSettings(*PRESETS["Neutral"], "Neutral", (), DEFAULT_EXCEPTIONS)


@dataclass(frozen=True)
class SoundState:
    available: bool
    settings: SoundSettings  # saved values plus changes still being applied
    active: str  # the default sink: a TuxGear node, the target's sink or any other sink name
    needs_restart: bool
    restarting: bool = False  # restart_audio() is running; another request is ignored meanwhile
    target: Target | None = None  # the headset sound plays into; None = no Logitech USB headset


class NotRunning(Exception):
    pass


def explain(e: Exception) -> str:
    """One translated line for a failed audio command."""
    if isinstance(e, NotRunning):
        return tr('This output is not running yet. Click "Set up surround", then "Restart audio".')
    if isinstance(e, subprocess.TimeoutExpired):
        return tr("The audio system did not answer in time.")
    if isinstance(e, subprocess.CalledProcessError):
        lines = (e.stderr or "").strip().splitlines()
        detail = lines[-1] if lines else f"{e.cmd[0]} {e.returncode}"
        return tr("The audio system refused the change ({error}).").format(error=detail)
    if isinstance(e, OSError):
        return tr("The audio system is not reachable ({error}).").format(error=e)
    return tr("The audio system sent an answer TuxGear cannot use ({error}).").format(error=e)


def _ours(name: str) -> bool:
    """A filter sink of TuxGear (not its playback stream, which is named <sink>.output)."""
    return name == EQ_NODE or (name.startswith("tuxgear-surround-") and not name.endswith(".output"))


class SoundService(QObject):
    state = pyqtSignal(object)  # SoundState
    problem = pyqtSignal(str)  # translated message
    _gui = pyqtSignal(object)  # a closure to run on the GUI thread

    def __init__(self, store: ProfileStore, run=subprocess.run, which=shutil.which, conf: Path = CONF_PATH):
        super().__init__()
        self.store, self._exec, self._which = store, run, which
        self._conf = Path(conf)
        self._settings = store.sound()  # confirmed; None until TuxGear has sound settings
        self._wanted: tuple | None = None  # (gains, preamp, preset) sent to PipeWire, not confirmed yet
        self._target, self._active = None, ""
        self._running: frozenset[str] | None = None  # TuxGear filter sinks seen by the last refresh
        # a changed WAV: the node names do not show it
        # shortcut: lost when TuxGear restarts; read module args from pw-dump if that matters
        self._restart_due = False
        self._unsaved = False  # confirmed EQ values not yet in the store; saved with the conf write
        self._restarting = False
        self._worker: Serial | None = None
        self._halt = threading.Event()
        self._stopped = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(WRITE_DELAY_MS)
        self._timer.timeout.connect(self._write_later)
        self._gui.connect(self._call)

    def _call(self, fn) -> None:
        fn()

    # --- threads -------------------------------------------------------------------------------

    def _post(self, key: str, work, done) -> None:
        """Run work() on the worker; done(result, error line or None) follows on the GUI thread either way."""
        if self._stopped:
            return

        def job():
            try:
                result, error = work(), None
            except Exception as e:  # a bug must still settle the request
                log.debug("sound job %s failed", key, exc_info=True)
                result, error = None, explain(e)
            self._gui.emit(lambda: None if self._stopped else done(result, error))
        if self._worker is None:
            self._worker = Serial("tuxgear-sound")
            self._worker.start()
        self._worker.put(key, job)  # a request still pending under this key is replaced

    def stop(self) -> None:
        self._stopped = True
        self._halt.set()
        if self._worker is not None:
            self._worker.stop()
            self._worker.join(3)
        if self._timer.isActive():
            self._write()

    # --- commands (worker thread) --------------------------------------------------------------

    def _cmd(self, *argv: str, timeout: float = 5) -> str:
        done = self._exec(list(argv), capture_output=True, text=True, timeout=timeout, check=True)
        if argv[0] == "pw-cli" and "error" in (done.stderr or "").lower():  # pw-cli exits 0 on a failed command
            raise subprocess.CalledProcessError(done.returncode, list(argv), done.stdout, done.stderr)
        return done.stdout

    def _sink_list(self) -> list[dict]:
        return json.loads(self._cmd(*SINKS))

    def _sinks(self) -> dict[int, str]:
        return {s["index"]: s["name"] for s in self._sink_list()}

    def _filters(self) -> dict[str, int]:
        """Node name -> id of every running TuxGear filter sink."""
        found = {}
        for obj in json.loads(self._cmd("pw-dump")):
            name = ((obj.get("info") or {}).get("props") or {}).get("node.name", "")
            if obj.get("type") == "PipeWire:Interface:Node" and _ours(name):
                found[name] = obj["id"]
        return found

    def _probe(self) -> tuple[Target | None, str, frozenset[str] | None]:
        if not all(self._which(t) for t in TOOLS):
            return None, "", None
        target = pick_target(self._sink_list())
        return target, self._cmd("pactl", "get-default-sink").strip(), frozenset(self._filters())

    def _switch(self, target: str, exceptions: tuple[str, ...], headset: str) -> None:
        """Make target the default sink and move streams from the headset's sink and TuxGear's sinks to it."""
        sinks = self._sinks()
        if target not in sinks.values():
            raise NotRunning(target)
        self._cmd("pactl", "set-default-sink", target)
        outputs = {f"{n}.output" for n in sinks.values()}  # filter-chain playback streams, never moved
        words = [w.lower() for w in exceptions]
        for s in json.loads(self._cmd("pactl", "-f", "json", "list", "sink-inputs")):
            props = s.get("properties") or {}
            names = (props.get("application.name", ""), props.get("node.name", ""))
            source = sinks.get(s["sink"], "")
            if (source == target or not (source == headset or _ours(source)) or names[1] in outputs
                    or any(w in n.lower() for w in words for n in names)):
                continue
            try:
                self._cmd("pactl", "move-sink-input", str(s["index"]), target)
            except subprocess.CalledProcessError:
                log.debug("stream %s ended before it could be moved", s["index"])

    def _restart(self, back: str | None, exceptions: tuple[str, ...], headset: str) -> None:
        self._cmd(*RESTART, timeout=60)
        wanted = {headset} | ({back} if back else set())
        deadline = time.monotonic() + SINK_WAIT_S
        while time.monotonic() < deadline:
            try:
                if wanted <= set(self._sinks().values()):
                    break
            except (OSError, subprocess.SubprocessError, ValueError):
                pass  # pipewire-pulse is still starting
            if self._halt.wait(0.25):
                return
        if back:
            self._switch(back, exceptions, headset)

    # --- state (GUI thread) --------------------------------------------------------------------

    def _current(self) -> SoundSettings:
        return self._settings or DEFAULT

    def _eq(self) -> tuple:
        s = self._current()
        return self._wanted or (s.gains, s.preamp, s.preset)

    def _shown(self) -> SoundSettings:
        gains, preamp, preset = self._eq()
        return replace(self._current(), gains=gains, preamp=preamp, preset=preset)

    def _expected(self) -> frozenset[str]:
        """The filter sinks PipeWire would run after a restart: what the conf on disk renders."""
        if not self._conf.exists():
            return frozenset()
        s = self._current()
        return frozenset({EQ_NODE, *(node_name(p) for p in s.profiles if wav_problem(p.wav) is None)})

    def _emit(self) -> None:
        mismatch = self._running is not None and self._running != self._expected()
        # A broken store shows defaults, so the node names would always differ.
        restart = self._restart_due or (not self.store.broken and mismatch)
        self.state.emit(SoundState(self._target is not None, self._shown(), self._active, restart, self._restarting,
                                   self._target))

    def _write(self, settings: SoundSettings | None = None) -> None:
        self._timer.stop()
        self._save_store()
        if self.store.broken:
            return  # the settings shown are defaults, not the user's: writing them would drop the profiles
        try:
            write_conf(settings or self._current(), self._target or A50X, self._conf)
        except OSError as e:
            self.problem.emit(tr("The sound settings cannot be written ({error}).").format(error=e))

    def _save_store(self) -> None:
        if not self._unsaved:
            return
        try:
            self.store.set_sound(self._current())
            self._unsaved = False
        except ProfileStoreError as e:
            self.problem.emit(store_problem(str(e), unreadable=self.store.broken))

    def _write_later(self) -> None:
        self._write()
        self._emit()  # the first write can change what a restart would load

    def _change(self, new: SoundSettings, write: bool = True, restart: bool = False) -> None:
        """Save a change of profiles or exceptions; nothing changes when it cannot be saved."""
        try:
            self.store.set_sound(new)
        except ProfileStoreError as e:
            self.problem.emit(store_problem(str(e), unreadable=self.store.broken))
            return
        except ValueError:
            self.problem.emit(tr("The name or file path contains characters TuxGear cannot save."))
            return
        self._settings = new
        self._unsaved = False  # `new` holds the confirmed EQ values too
        self._restart_due |= restart
        if write:
            self._write()
        self._emit()

    # --- public --------------------------------------------------------------------------------

    def _follow_headset(self) -> None:
        """A conf for another headset than the connected one is written anew; PipeWire loads it only after the
        user restarts the audio."""
        old = conf_target(self._conf)
        if self._target is None or self._settings is None or old in (None, self._target.sink) or self.store.broken:
            return
        self._write()
        self._restart_due = True

    def refresh(self) -> None:
        """Read availability, the default sink and the running filter sinks. Changes nothing."""
        def done(facts, error):
            if error is None:  # a failed probe (PipeWire busy for a moment) is no answer: the last facts stay
                self._target, self._active, self._running = facts
                self._follow_headset()
            self._emit()
        self._post("refresh", self._probe, done)

    def set_gain(self, band: int, db: float) -> None:
        if band not in range(len(FREQS)):
            raise ValueError(f"no band {band}")
        gains, preamp, _ = self._eq()
        db = clamped(db, GAIN_RANGE)
        if gains[band] != db:
            self._request((*gains[:band], db, *gains[band + 1:]), preamp, None)

    def set_preamp(self, db: float) -> None:
        gains, preamp, _ = self._eq()
        db = clamped(db, PREAMP_RANGE)
        if preamp != db:
            self._request(gains, db, None)

    def apply_preset(self, name: str) -> None:
        gains, preamp = PRESETS[name]
        self._request(gains, preamp, name)

    def _request(self, gains: tuple[float, ...], preamp: float, preset: str | None) -> None:
        """Apply EQ values live on every running filter sink; the save to profiles.json is throttled with the conf write."""
        eq = (tuple(gains), preamp, preset)
        if eq == self._eq():
            return
        self._wanted = eq
        params = live_params(replace(self._current(), gains=eq[0], preamp=preamp))

        def work():
            for node_id in self._filters().values():
                self._cmd("pw-cli", "s", str(node_id), "Props", params)
        self._post("eq", work, lambda _, error: self._eq_settled(eq, error))  # one call carries every band
        self._emit()

    def _eq_settled(self, eq: tuple, error: str | None) -> None:
        if self._wanted == eq:
            self._wanted = None  # a newer request stays shown until its own answer
        if error is None:
            gains, preamp, preset = eq
            self._settings = replace(self._current(), gains=gains, preamp=preamp, preset=preset)  # PipeWire has it
            self._unsaved = True
            if not self._timer.isActive():
                self._timer.start()
        if error is not None:
            self.problem.emit(error)
        self._emit()

    def set_mode(self, target: str) -> None:
        """Switch to a TuxGear sink (EQ_NODE or a surround node) or straight to the headset's sink ("Off")."""
        headset = (self._target or A50X).sink
        if target != headset and not _ours(target):
            raise ValueError(f"not a TuxGear sink: {target!r}")
        exceptions = self._current().exceptions
        if _ours(target) and not self._conf.exists():
            self._write()  # first use: without the conf there is nothing to restart into

        def done(_, error):
            if error is None:
                self._active = target
            else:
                self.problem.emit(error)
            self._emit()
        self._post("mode", lambda: self._switch(target, exceptions, headset), done)

    def add_profile(self, name: str, wav: str) -> None:
        """Add a surround profile, or change the WAV of the profile with this name."""
        name = name.strip()
        if not name:
            self.problem.emit(tr("Enter a name for the surround profile."))
            return
        if len(name) > NAME_MAX:
            self.problem.emit(tr("The name can have at most {n} characters.").format(n=NAME_MAX))
            return
        if (reason := wav_problem(wav)) is not None:
            self.problem.emit(reason)
            return
        s = self._current()
        if any(p.name.strip().casefold() == name.casefold() and p.name.strip() != name for p in s.profiles):
            self.problem.emit(tr('There is already a surround profile "{name}".').format(name=name))
            return
        new = SurroundProfile(name, wav)
        old = next((p for p in s.profiles if p.name.strip() == name), None)
        profiles = tuple(new if p is old else p for p in s.profiles)
        # a running node keeps its name with a new file, so the names alone do not show the restart
        self._change(replace(s, profiles=profiles if old else (*profiles, new)),
                     restart=old is not None and old.wav != wav and node_name(old) in (self._running or ()))

    def remove_profile(self, name: str) -> None:
        s = self._current()
        if any(p.name == name for p in s.profiles):
            self._change(replace(s, profiles=tuple(p for p in s.profiles if p.name != name)))

    def set_exceptions(self, names) -> None:
        """Streams whose application or node name contains one of these (any case) are never moved."""
        exceptions = tuple(dict.fromkeys(n.strip() for n in names if n.strip()))
        self._change(replace(self._current(), exceptions=exceptions), write=False)  # not part of the conf

    def restart_audio(self) -> None:
        """Restart PipeWire (only after the user confirmed) and switch back to the TuxGear sink in use."""
        if self._stopped or self._restarting:
            return
        if self._timer.isActive() or self._conf.exists():
            self._write(self._shown())  # what PipeWire loads: newest values, no missing WAV; a removed conf stays removed
        back = self._active if _ours(self._active) and self._active in self._expected() else None
        exceptions, headset = self._current().exceptions, (self._target or A50X).sink

        def done(_, error):
            self._restarting = False  # shown by the refresh's state, which also says whether a restart is still due
            if error is None:
                self._restart_due = False
            else:
                self.problem.emit(error)
            self.refresh()
        self._restarting = True
        self._post("restart", lambda: self._restart(back, exceptions, headset), done)
        self._emit()
