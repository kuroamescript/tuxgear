import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = ss = None
else:
    from tuxgear import sound_service as ss

from tuxgear.profiles import ProfileStore, ProfileStoreError
from tuxgear.sound_config import (
    A50X, EQ_NODE, GAME_SINK, PRESETS, SurroundProfile, Target, conf_target, live_params, node_name, write_conf)
from tests.test_hidpp_mouse import ENGLISH
from tests.test_sound_config import wav

ATMOS = node_name(SurroundProfile("Dolby Atmos", ""))
SPEAKERS = "alsa_output.pci-0000_00_1f.3.analog-stereo"
OTHER_FILTER = "other-filter-sink"  # a filter sink of another program
RESTART = ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"]
SINKS_CMD = ["pactl", "-f", "json", "list", "sinks"]
G535 = "alsa_output.usb-Logitech_G535-00.analog-stereo"
G535_TARGET = Target(G535, "G535", 0x046D, 0x0A87)


def logitech(pid, description):
    return {"device.vendor.id": "0x046d", "device.product.id": pid, "device.bus": "usb",
            "device.description": description}


def own_threads():
    return [t for t in threading.enumerate() if t.name.startswith("tuxgear-")]


class FakeAudio:
    """Answers pw-dump and pactl like a running PipeWire; records every command, its keywords and its thread."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self.kwargs: list[dict] = []
        self.threads: list[threading.Thread] = []
        self.tools = {"pw-cli", "pw-dump", "pactl", "systemctl"}
        self.sinks = [GAME_SINK, EQ_NODE, ATMOS, SPEAKERS]
        self.nodes = {EQ_NODE: 71, ATMOS: 72}  # running TuxGear filter sinks for pw-dump
        self.default = GAME_SINK
        self.props = {GAME_SINK: logitech("0x0b0b", "A50 X"), G535: logitech("0x0a87", "G535")}  # sink -> properties
        self.inputs: list[dict] = []
        self.errors: dict[str, Exception] = {}  # first or second word of a command -> raised for it
        self.gate: threading.Event | None = None  # when set, the first pw-cli call waits for it
        self.entered = threading.Event()
        self.down = 0  # sink listings that fail first, as while PipeWire restarts
        self.stderr: dict[str, str] = {}  # first word of a command -> stderr it writes while exiting 0

    def which(self, tool):
        return f"/usr/bin/{tool}" if tool in self.tools else None

    def index(self, sink):
        return 50 + self.sinks.index(sink)

    def stream(self, index, sink, app="", node=""):
        self.inputs.append({"index": index, "sink": self.index(sink),
                            "properties": {"application.name": app, "node.name": node}})

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        self.kwargs.append(kwargs)
        self.threads.append(threading.current_thread())
        if self.gate is not None and argv[0] == "pw-cli" and not self.entered.is_set():
            self.entered.set()
            self.gate.wait(3)
        for word in argv[:2]:
            if word in self.errors:
                raise self.errors[word]
        if argv == SINKS_CMD and self.down:
            self.down -= 1
            raise subprocess.CalledProcessError(1, argv, "", "Connection failure: Connection refused\n")
        return subprocess.CompletedProcess(argv, 0, self.answer(argv), self.stderr.get(argv[0], ""))

    def answer(self, argv):
        if argv == ["pw-dump"]:
            nodes = [{"id": i, "type": "PipeWire:Interface:Node",
                      "info": {"props": {"node.name": n, "media.class": "Audio/Sink"}}} for n, i in self.nodes.items()]
            nodes += [{"id": 90, "type": "PipeWire:Interface:Node",
                       "info": {"props": {"node.name": f"{EQ_NODE}.output", "media.class": "Stream/Output/Audio"}}},
                      {"id": 91, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": GAME_SINK}}},
                      {"id": 92, "type": "PipeWire:Interface:Client", "info": {"props": {"node.name": EQ_NODE}}},
                      {"id": 0, "type": "PipeWire:Interface:Core", "info": None}]
            return json.dumps(nodes)
        if argv == SINKS_CMD:
            return json.dumps([{"index": self.index(n), "name": n, "driver": "PipeWire", "state": "RUNNING",
                                "properties": self.props.get(n, {})} for n in self.sinks])
        if argv == ["pactl", "get-default-sink"]:
            return self.default + "\n"
        if argv == ["pactl", "-f", "json", "list", "sink-inputs"]:
            return json.dumps(self.inputs)
        if argv[:2] == ["pactl", "set-default-sink"]:
            self.default = argv[2]
        return ""

    def named(self, *words):
        return [c for c in self.calls if c[:len(words)] == list(words)]


@unittest.skipIf(ss is None, "PyQt6 not installed")
class ExplainTest(unittest.TestCase):
    def test_lines_in_english_and_german(self):
        refused = subprocess.CalledProcessError(1, ["pw-cli"], "", "connecting\nError: unknown object 72\n")
        with mock.patch.dict(os.environ, ENGLISH):
            self.assertEqual(ss.explain(refused), "The audio system refused the change (Error: unknown object 72).")
            self.assertEqual(ss.explain(subprocess.CalledProcessError(2, ["pactl"], "", "")),
                             "The audio system refused the change (pactl 2).")
            self.assertEqual(ss.explain(subprocess.TimeoutExpired(["pactl"], 5)),
                             "The audio system did not answer in time.")
            self.assertEqual(ss.explain(FileNotFoundError(2, "No such file or directory")),
                             "The audio system is not reachable ([Errno 2] No such file or directory).")
            self.assertIn("cannot use", ss.explain(KeyError("index")))
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}):
            self.assertEqual(ss.explain(subprocess.TimeoutExpired(["pactl"], 5)),
                             "Das Audiosystem hat nicht rechtzeitig geantwortet.")


@unittest.skipIf(ss is None, "PyQt6 not installed")
class SoundServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = mock.patch.dict(os.environ, ENGLISH)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "profiles.json"
        self.conf = self.dir / "pipewire.conf.d" / "61-tuxgear-sound.conf"
        self.hrir = self.dir / "hrir"
        self.hrir.mkdir()
        self.surround_wav = self.hrir / "surround.wav"
        self.surround_wav.write_bytes(wav())
        self.store = ProfileStore(self.path)
        self.store.load()
        self.audio = FakeAudio()

    def service(self):
        svc = ss.SoundService(self.store, run=self.audio, which=self.audio.which, conf=self.conf)
        self.got = {"state": [], "problem": []}
        self.gui = []  # threads the signals arrived on
        for name, items in self.got.items():
            getattr(svc, name).connect(
                lambda value, items=items: (items.append(value), self.gui.append(threading.current_thread())))

        def cleanup():
            svc.stop()
            self.assertEqual(own_threads(), [])
        self.addCleanup(cleanup)
        return svc

    def wait_for(self, cond, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.app.processEvents()
            if cond():
                return
            time.sleep(0.005)
        self.fail("condition not met")

    def settle(self, seconds=0.2):
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.005)

    def ready(self):
        """A service that has seen PipeWire once: the Atmos profile is stored, in the conf and running."""
        self.store.set_sound(replace(ss.DEFAULT, profiles=(SurroundProfile("Dolby Atmos", str(self.surround_wav)),)))
        write_conf(self.store.sound(), path=self.conf)
        svc = self.service()
        self.refreshed(svc)
        return svc

    def refreshed(self, svc):
        n = len(self.got["state"])
        svc.refresh()
        self.wait_for(lambda: len(self.got["state"]) > n)
        return self.got["state"][-1]

    def pw_cli(self, node_id=None):
        return [c for c in self.audio.named("pw-cli") if node_id is None or c[2] == str(node_id)]

    def gains(self):
        return self.store.sound().gains

    # --- refresh and availability ----------------------------------------------------------------

    def test_refresh_reads_pipewire_off_the_gui_thread(self):
        self.audio.nodes = {}
        svc = self.service()
        state = self.refreshed(svc)
        self.assertEqual(state, ss.SoundState(True, ss.DEFAULT, GAME_SINK, False, target=A50X))
        self.assertNotIn(threading.main_thread(), self.audio.threads)
        self.assertEqual(set(self.gui), {threading.main_thread()})
        self.assertEqual(self.got["problem"], [])
        self.assertFalse(self.conf.exists())  # nothing is written on refresh
        self.assertEqual(self.audio.named("systemctl"), [])

    def test_commands_are_argument_lists_with_a_timeout_and_text_output(self):
        svc = self.ready()
        svc.set_gain(0, 1.0)
        svc.set_mode(EQ_NODE)
        self.wait_for(lambda: self.audio.named("pactl", "set-default-sink"))
        self.assertTrue(self.audio.calls)
        for argv, kw in zip(self.audio.calls, self.audio.kwargs):
            self.assertIsInstance(argv, list)
            self.assertTrue(kw.get("timeout"))
            self.assertTrue(kw.get("text"))
            self.assertFalse(kw.get("shell", False))

    def test_unavailable_when_a_tool_or_the_game_sink_is_missing(self):
        svc = self.service()
        for tool in ("pw-cli", "pw-dump", "pactl", "systemctl"):
            with self.subTest(tool=tool):
                self.audio.tools = {"pw-cli", "pw-dump", "pactl", "systemctl"} - {tool}
                self.audio.calls.clear()
                self.assertFalse(self.refreshed(svc).available)
                self.assertEqual(self.audio.calls, [])  # nothing is run without the tools
        self.audio.tools.add("systemctl")
        self.audio.sinks.remove(GAME_SINK)
        self.assertFalse(self.refreshed(svc).available)
        self.audio.sinks.insert(0, GAME_SINK)
        self.audio.errors["pactl"] = subprocess.CalledProcessError(1, ["pactl"], "", "Connection refused")
        self.assertFalse(self.refreshed(svc).available)
        self.assertEqual(self.got["problem"], [])  # a refresh is quiet
        del self.audio.errors["pactl"]
        self.assertTrue(self.refreshed(svc).available)

    def test_needs_restart_compares_running_filter_nodes_with_the_conf(self):
        svc = self.ready()
        self.assertFalse(self.got["state"][-1].needs_restart)  # Atmos and EQ only run, as the conf says
        self.audio.nodes = {EQ_NODE: 71}
        self.assertTrue(self.refreshed(svc).needs_restart)
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}):  # the conf text differs, the nodes do not
            write_conf(self.store.sound(), path=self.conf)
        self.audio.nodes = {EQ_NODE: 71, ATMOS: 72}
        self.assertFalse(self.refreshed(svc).needs_restart)
        self.conf.unlink()  # without the conf a restart loads nothing of TuxGear
        self.assertTrue(self.refreshed(svc).needs_restart)
        self.audio.nodes = {}
        self.assertFalse(self.refreshed(svc).needs_restart)

    # --- equalizer -------------------------------------------------------------------------------

    def test_a_gain_is_applied_live_on_every_filter_node_and_saved(self):
        svc = self.ready()
        svc.set_gain(3, 4.5)
        self.wait_for(lambda: self.store.sound().gains[3] == 4.5)
        want = replace(ss.DEFAULT, gains=(0.0, 0.0, 0.0, 4.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0), preset=None)
        self.assertEqual(self.pw_cli(), [["pw-cli", "s", "71", "Props", live_params(want)],
                                         ["pw-cli", "s", "72", "Props", live_params(want)]])
        self.assertNotIn(threading.main_thread(), self.audio.threads)
        self.assertEqual(self.got["state"][-1].settings, self.store.sound())
        self.assertIsNone(self.store.sound().preset)  # a moved slider is a custom setting
        self.assertEqual(self.got["problem"], [])
        self.assertEqual(set(self.gui), {threading.main_thread()})
        svc.set_preamp(-6.0)
        self.wait_for(lambda: self.store.sound().preamp == -6.0)
        self.assertEqual(self.pw_cli(72)[-1][4], live_params(replace(want, preamp=-6.0)))

    def test_profiles_are_saved_with_the_throttled_conf_write(self):
        svc = self.ready()
        with mock.patch.object(self.store, "set_sound", wraps=self.store.set_sound) as saves:
            for i in range(1, 6):
                svc.set_gain(2, i * 1.0)
                self.settle(0.05)
            self.wait_for(lambda: self.gains()[2] == 5.0, timeout=3)
            self.assertEqual(saves.call_count, 1)  # one save for the burst, not one per request
            svc.set_gain(2, 6.0)
            self.wait_for(svc._timer.isActive)
            svc.stop()  # flushes the pending save too
            self.assertEqual(saves.call_count, 2)
        self.assertEqual(self.gains()[2], 6.0)

    def test_values_are_kept_in_range_and_bands_checked(self):
        svc = self.ready()
        svc.set_gain(9, 20.0)
        svc.set_preamp(-40.0)
        self.wait_for(lambda: self.store.sound().preamp == -15.0)
        self.assertEqual(self.gains()[9], 12.0)
        for band in (-1, 10):
            with self.subTest(band=band), self.assertRaises(ValueError):
                svc.set_gain(band, 1.0)
        with self.assertRaises(KeyError):
            svc.apply_preset("Loudness")

    def test_a_preset_sets_every_value_at_once(self):
        svc = self.ready()
        svc.apply_preset("Bass")
        self.wait_for(lambda: self.store.sound().preset == "Bass")
        self.assertEqual((self.gains(), self.store.sound().preamp), PRESETS["Bass"])
        self.assertEqual(len(self.pw_cli()), 2)  # one call per filter node
        self.assertEqual(self.got["state"][-1].settings.preset, "Bass")

    def test_an_unchanged_value_sends_nothing(self):
        svc = self.ready()
        svc.apply_preset("Neutral")  # already the default
        svc.set_gain(0, 0.0)
        self.settle()
        self.assertEqual(self.pw_cli(), [])

    def test_twenty_slider_moves_are_coalesced_to_the_last_value(self):
        self.audio.gate = threading.Event()
        svc = self.ready()
        svc.set_gain(0, 0.5)
        self.assertTrue(self.audio.entered.wait(3))
        for i in range(2, 21):
            svc.set_gain(0, i * 0.5)
        self.assertEqual(self.got["state"][-1].settings.gains[0], 10.0)  # shown while still pending
        self.audio.gate.set()
        self.wait_for(lambda: self.gains()[0] == 10.0)
        self.settle()
        for node_id in (71, 72):
            self.assertLessEqual(len(self.pw_cli(node_id)), 2)
            self.assertIn('"eqL0:Gain" 10.0', self.pw_cli(node_id)[-1][4])
        self.assertEqual(self.got["state"][-1].settings.gains[0], 10.0)

    def test_bands_moved_together_end_up_in_one_call(self):
        self.audio.gate = threading.Event()
        svc = self.ready()
        svc.set_gain(0, 1.0)
        self.assertTrue(self.audio.entered.wait(3))
        svc.set_gain(5, 2.0)
        svc.set_gain(9, 3.0)
        self.audio.gate.set()
        self.wait_for(lambda: self.gains()[9] == 3.0)
        self.assertEqual(self.gains()[:1] + self.gains()[5:6] + self.gains()[9:], (1.0, 2.0, 3.0))
        self.assertLessEqual(len(self.pw_cli(72)), 2)

    def test_no_running_filter_still_saves(self):
        self.audio.nodes = {}
        svc = self.ready()
        svc.set_gain(1, -2.0)
        self.wait_for(lambda: self.gains()[1] == -2.0)
        self.assertEqual(self.pw_cli(), [])
        self.assertEqual(self.got["problem"], [])

    def test_the_conf_is_written_at_most_once_per_second(self):
        writes = mock.Mock(wraps=write_conf)
        with mock.patch.object(ss, "write_conf", writes):
            svc = self.ready()
            for i in range(1, 6):
                svc.set_gain(2, i * 1.0)
                self.settle(0.05)
            self.wait_for(svc._timer.isActive)
            self.assertEqual(writes.call_count, 0)  # not on every move
            self.wait_for(lambda: writes.call_count == 1, timeout=2)
            first = time.monotonic()
            self.assertIn('"Gain" = 5.0', self.conf.read_text())
            self.assertEqual(writes.call_args.args, (self.store.sound(), A50X, self.conf))
            svc.set_gain(2, 6.0)
            self.wait_for(lambda: writes.call_count == 2, timeout=2)
            self.assertGreaterEqual(time.monotonic() - first, 0.9)
            self.assertIn('"Gain" = 6.0', self.conf.read_text())
            self.settle(1.2)
            self.assertEqual(writes.call_count, 2)

    def test_a_failed_live_change_goes_back_to_the_saved_value_and_says_why(self):
        svc = self.ready()
        before = self.store.sound()
        failures = [(subprocess.CalledProcessError(1, ["pw-cli"], "", "Error: unknown object 72\n"),
                     "The audio system refused the change (Error: unknown object 72)."),
                    (subprocess.TimeoutExpired(["pw-cli"], 5), "The audio system did not answer in time."),
                    (FileNotFoundError(2, "No such file or directory"),
                     "The audio system is not reachable ([Errno 2] No such file or directory)."),
                    (ValueError("a bug"), "The audio system sent an answer TuxGear cannot use (a bug).")]
        for n, (error, line) in enumerate(failures, 1):
            with self.subTest(error=error):
                self.audio.errors["pw-cli"] = error
                svc.set_gain(4, float(n))
                self.wait_for(lambda: len(self.got["problem"]) == n)
                self.assertEqual(self.got["problem"][-1], line)
                self.settle(0.05)
                self.assertEqual(self.got["state"][-1].settings, before)  # the slider goes back
                self.assertEqual(self.store.sound(), before)
        del self.audio.errors["pw-cli"]
        svc.set_gain(4, 1.0)  # the same value again is sent, not taken for a no-op
        self.wait_for(lambda: self.gains()[4] == 1.0)
        self.settle(1.2)
        self.assertIn('"Gain" = 1.0', self.conf.read_text())

    def test_pw_cli_errors_on_stderr_with_exit_0_are_failures(self):
        svc = self.ready()
        before = self.store.sound()
        self.audio.stderr["pw-cli"] = "Error: \"s: unknown global '72'\"\n"
        svc.set_gain(4, 2.0)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"], ["The audio system refused the change (Error: \"s: unknown global '72'\")."])
        self.settle(0.05)
        self.assertEqual(self.got["state"][-1].settings, before)
        self.assertEqual(self.store.sound(), before)
        self.audio.stderr["pw-cli"] = "remote 0 is named 'pipewire-0'\n"  # chatter without an error
        svc.set_gain(4, 2.0)
        self.wait_for(lambda: self.gains()[4] == 2.0)
        self.assertEqual(len(self.got["problem"]), 1)

    def test_a_store_that_cannot_save_keeps_the_live_value_shown_and_says_why(self):
        svc = self.ready()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            svc.set_gain(0, 2.0)
            self.wait_for(lambda: self.got["problem"])
        self.assertIn("Profiles cannot be saved", self.got["problem"][0])
        self.assertEqual(self.got["state"][-1].settings.gains[0], 2.0)  # PipeWire has it now
        self.assertEqual(self.gains()[0], 0.0)  # rolled back in the store

    # --- surround switching ----------------------------------------------------------------------

    def test_switching_moves_streams_but_not_exceptions_or_filter_outputs(self):
        self.audio.sinks.append(OTHER_FILTER)
        svc = self.ready()
        a = self.audio
        a.stream(100, GAME_SINK, app="Firefox", node="Firefox")
        a.stream(101, GAME_SINK, app="WEBRTC VoiceEngine", node="webrtc")
        a.stream(102, GAME_SINK, app="Chromium", node="Discord")
        a.stream(103, GAME_SINK, node=f"{EQ_NODE}.output")
        a.stream(104, GAME_SINK, node=f"{OTHER_FILTER}.output")
        a.stream(105, ATMOS, app="mpv", node="mpv")
        a.stream(106, SPEAKERS, app="Game", node="game")
        a.stream(107, EQ_NODE, app="Spotify", node="spotify")
        a.stream(108, OTHER_FILTER, app="vlc", node="vlc")
        svc.set_mode(EQ_NODE)
        self.wait_for(lambda: self.got["state"][-1].active == EQ_NODE)
        self.assertEqual(a.named("pactl", "set-default-sink"), [["pactl", "set-default-sink", EQ_NODE]])
        self.assertEqual(a.named("pactl", "move-sink-input"), [["pactl", "move-sink-input", "100", EQ_NODE],
                                                                ["pactl", "move-sink-input", "105", EQ_NODE]])
        self.assertLess(a.calls.index(["pactl", "set-default-sink", EQ_NODE]),
                        a.calls.index(["pactl", "move-sink-input", "100", EQ_NODE]))
        self.assertNotIn(threading.main_thread(), a.threads)
        self.assertEqual(self.got["problem"], [])

    def test_first_use_of_a_tuxgear_output_writes_the_conf_and_asks_for_a_restart(self):
        self.audio.nodes = {}
        self.audio.sinks = [GAME_SINK, SPEAKERS]  # no TuxGear sink runs yet
        svc = self.service()
        self.refreshed(svc)
        self.assertFalse(self.conf.exists())
        svc.set_mode(EQ_NODE)
        self.wait_for(lambda: self.got["problem"])
        self.assertTrue(self.conf.exists())
        self.assertTrue(self.got["state"][-1].needs_restart)

    def test_exceptions_follow_the_saved_list(self):
        svc = self.ready()
        conf = self.conf.read_text()
        svc.set_exceptions(["  Firefox ", "", "firefox"])
        self.assertEqual(self.store.sound().exceptions, ("Firefox", "firefox"))
        self.audio.stream(100, GAME_SINK, app="Firefox")
        self.audio.stream(101, GAME_SINK, app="WEBRTC VoiceEngine")  # no longer an exception
        svc.set_mode(GAME_SINK)
        svc.set_mode(ATMOS)
        self.wait_for(lambda: self.got["state"][-1].active == ATMOS)
        self.assertEqual(self.audio.named("pactl", "move-sink-input"), [["pactl", "move-sink-input", "101", ATMOS]])
        self.assertFalse(self.got["state"][-1].needs_restart)  # exceptions are not part of the conf
        self.assertEqual(self.conf.read_text(), conf)

    def test_a_stream_gone_while_switching_does_not_stop_the_switch(self):
        svc = self.ready()
        self.audio.stream(100, GAME_SINK, app="Firefox")
        self.audio.errors["move-sink-input"] = subprocess.CalledProcessError(1, ["pactl"], "", "No such entity")
        svc.set_mode(ATMOS)
        self.wait_for(lambda: self.got["state"][-1].active == ATMOS)
        self.assertEqual(self.got["problem"], [])

    def test_switching_to_a_sink_that_is_not_running_is_a_problem(self):
        svc = self.ready()
        later = node_name(SurroundProfile("Later", ""))
        svc.set_mode(later)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"], ['This output is not running yet. Click "Set up surround", then "Restart audio".'])
        self.assertEqual(self.audio.named("pactl", "set-default-sink"), [])
        self.assertEqual(self.got["state"][-1].active, GAME_SINK)
        self.audio.errors["set-default-sink"] = subprocess.CalledProcessError(1, ["pactl"], "", "Failure\n")
        svc.set_mode(ATMOS)
        self.wait_for(lambda: len(self.got["problem"]) == 2)
        self.assertEqual(self.got["problem"][1], "The audio system refused the change (Failure).")
        self.assertEqual(self.got["state"][-1].active, GAME_SINK)

    def test_switching_only_to_the_game_sink_or_own_sinks(self):
        svc = self.ready()
        for target in (SPEAKERS, f"{EQ_NODE}.output", ""):
            with self.subTest(target=target), self.assertRaises(ValueError):
                svc.set_mode(target)

    # --- another Logitech headset ----------------------------------------------------------------

    def g535(self):
        """Only a G535 plugged in; the Atmos profile is stored and written for the G535."""
        self.audio.sinks = [G535, EQ_NODE, ATMOS, SPEAKERS]
        self.audio.default = G535
        self.store.set_sound(replace(ss.DEFAULT, profiles=(SurroundProfile("Dolby Atmos", str(self.surround_wav)),)))
        write_conf(self.store.sound(), G535_TARGET, self.conf)
        svc = self.service()
        self.refreshed(svc)
        return svc

    def test_available_with_other_logitech_headset(self):
        self.audio.sinks = [G535, SPEAKERS]
        state = self.refreshed(self.service())
        self.assertTrue(state.available)
        self.assertEqual(state.target, G535_TARGET)

    def test_off_switches_to_target_sink(self):
        svc = self.g535()
        svc.set_mode(ATMOS)
        self.wait_for(lambda: self.got["state"][-1].active == ATMOS)
        svc.set_mode(G535)
        self.wait_for(lambda: self.got["state"][-1].active == G535)
        self.assertEqual(self.got["problem"], [])
        with self.assertRaises(ValueError):
            svc.set_mode(GAME_SINK)

    def test_streams_moved_from_target_sink(self):
        svc = self.g535()
        self.audio.stream(100, G535, app="Firefox", node="Firefox")
        svc.set_mode(EQ_NODE)
        self.wait_for(lambda: self.got["state"][-1].active == EQ_NODE)
        self.assertEqual(self.audio.named("pactl", "move-sink-input"), [["pactl", "move-sink-input", "100", EQ_NODE]])

    def test_headset_change_rewrites_conf_and_asks_restart(self):
        self.audio.sinks = [G535, EQ_NODE, ATMOS, SPEAKERS]  # the A50 X was written; now only a G535 is there
        self.store.set_sound(replace(ss.DEFAULT, profiles=(SurroundProfile("Dolby Atmos", str(self.surround_wav)),)))
        write_conf(self.store.sound(), path=self.conf)
        state = self.refreshed(self.service())
        self.assertEqual(conf_target(self.conf), G535)
        self.assertTrue(state.needs_restart)
        self.assertEqual(self.audio.named("systemctl"), [])

    def test_no_rewrite_without_sound_settings(self):
        self.audio.sinks = [G535, SPEAKERS]
        self.refreshed(self.service())
        self.assertFalse(self.conf.exists())

    def test_no_rewrite_when_conf_already_plays_into_the_target(self):
        svc = self.g535()
        text = self.conf.read_text()
        self.assertFalse(self.refreshed(svc).needs_restart)
        self.assertEqual(self.conf.read_text(), text)

    # --- surround profiles -----------------------------------------------------------------------

    def test_adding_changing_and_removing_profiles_writes_the_conf(self):
        svc = self.ready()
        sonic = self.hrir / "second.wav"
        sonic.write_bytes(wav())
        sonic_node = node_name(SurroundProfile("Sonic", ""))
        svc.add_profile("  Sonic ", str(sonic))
        self.assertEqual(self.store.sound().profiles[1], SurroundProfile("Sonic", str(sonic)))
        self.assertIn(f'node.name      = "{sonic_node}"', self.conf.read_text())
        self.assertTrue(self.got["state"][-1].needs_restart)  # Sonic is not running yet
        other = self.hrir / "other.wav"
        other.write_bytes(wav())
        svc.add_profile("Sonic", str(other))  # same name: the file is changed in place
        self.assertEqual([p.wav for p in self.store.sound().profiles], [str(self.surround_wav), str(other)])
        self.assertIn(str(other), self.conf.read_text())
        svc.remove_profile("Sonic")
        self.assertEqual([p.name for p in self.store.sound().profiles], ["Dolby Atmos"])
        self.assertNotIn(sonic_node, self.conf.read_text())
        self.assertFalse(self.got["state"][-1].needs_restart)  # back to what runs
        svc.remove_profile("Nothing")
        self.assertEqual(self.got["problem"], [])
        self.assertEqual(self.audio.named("systemctl"), [])
        self.assertEqual(self.pw_cli(), [])

    def test_a_new_file_for_a_running_profile_needs_a_restart_until_it_ran(self):
        svc = self.ready()
        other = self.hrir / "other.wav"
        other.write_bytes(wav())
        svc.add_profile("Dolby Atmos", str(self.surround_wav))  # the same file: nothing to restart
        self.assertFalse(self.refreshed(svc).needs_restart)
        svc.add_profile("Dolby Atmos", str(other))
        self.assertTrue(self.got["state"][-1].needs_restart)  # same node names, new file
        self.assertTrue(self.refreshed(svc).needs_restart)
        self.audio.errors["systemctl"] = subprocess.CalledProcessError(1, RESTART, "", "Failed\n")
        svc.restart_audio()
        self.wait_for(lambda: self.got["problem"])
        self.assertTrue(self.refreshed(svc).needs_restart)  # a failed restart changed nothing
        del self.audio.errors["systemctl"]
        svc.restart_audio()
        self.wait_for(lambda: len(self.audio.named("systemctl")) == 2)
        self.wait_for(lambda: not self.got["state"][-1].needs_restart)

    def test_a_profile_with_a_bad_file_or_no_name_is_refused_with_a_line(self):
        svc = self.ready()
        conf = self.conf.read_text()
        stereo = self.hrir / "stereo.wav"
        stereo.write_bytes(wav(channels=2))
        svc.add_profile("Stereo", str(stereo))
        svc.add_profile("Gone", str(self.hrir / "gone.wav"))
        svc.add_profile("  ", str(self.surround_wav))
        self.assertEqual(self.got["problem"], ["The WAV file has 2 channels. A HeSuVi file has 14.",
                                               "The WAV file is missing or cannot be read.",
                                               "Enter a name for the surround profile."])
        undecodable = self.hrir / "a\udcff.wav"  # a file name that is not UTF-8
        undecodable.write_bytes(wav())
        svc.add_profile("Odd", str(undecodable))
        self.assertEqual(self.got["problem"][-1], "The name or file path contains characters TuxGear cannot save.")
        self.assertEqual([p.name for p in self.store.sound().profiles], ["Dolby Atmos"])
        self.assertEqual(self.conf.read_text(), conf)

    def test_a_name_taken_in_other_case_is_refused_and_the_same_name_changes_the_file(self):
        svc = self.ready()
        other = self.hrir / "other.wav"
        other.write_bytes(wav())
        svc.add_profile(" dolby ATMOS ", str(other))
        self.assertEqual(self.got["problem"], ['There is already a surround profile "dolby ATMOS".'])
        svc.add_profile("Dolby Atmos", str(other))
        self.assertEqual(self.store.sound().profiles, (SurroundProfile("Dolby Atmos", str(other)),))

    def test_a_failed_refresh_keeps_what_the_last_one_found(self):
        svc = self.ready()
        self.audio.default = ATMOS
        self.assertEqual(self.refreshed(svc).active, ATMOS)
        self.audio.errors["pw-dump"] = subprocess.CalledProcessError(1, ["pw-dump"], "", "Connection refused\n")
        state = self.refreshed(svc)  # PipeWire is busy for a moment: the Audio tab and page stay
        self.assertEqual((state.available, state.active, state.needs_restart), (True, ATMOS, False))
        del self.audio.errors["pw-dump"]
        self.audio.sinks.remove(GAME_SINK)  # an answer that says unavailable still counts
        self.assertFalse(self.refreshed(svc).available)

    def test_a_profile_name_has_at_most_32_characters(self):
        svc = self.ready()
        svc.add_profile("x" * 33, str(self.surround_wav))
        self.assertEqual(self.got["problem"], ["The name can have at most 32 characters."])
        svc.add_profile(" " + "y" * 32 + " ", str(self.surround_wav))  # counted without the spaces around it
        self.assertEqual([p.name for p in self.store.sound().profiles], ["Dolby Atmos", "y" * 32])

    def test_a_profile_whose_file_is_gone_never_reaches_pipewire(self):
        svc = self.ready()
        self.surround_wav.unlink()
        self.audio.nodes = {EQ_NODE: 71}
        self.assertFalse(self.refreshed(svc).needs_restart)  # a restart would not bring Atmos back
        self.assertIn(str(self.surround_wav), self.conf.read_text())
        svc.restart_audio()  # the conf is written again first, without the missing file
        self.assertNotIn(str(self.surround_wav), self.conf.read_text())
        self.assertIn(EQ_NODE, self.conf.read_text())
        self.wait_for(lambda: ["pactl", "get-default-sink"] in self.audio.calls[1:])
        self.conf.unlink()  # removed by hand: a restart does not bring it back
        svc.restart_audio()
        self.wait_for(lambda: len(self.audio.named("systemctl")) == 2)
        self.settle()
        self.assertFalse(self.conf.exists())

    def test_a_broken_store_refuses_profile_changes_and_never_rewrites_the_conf(self):
        write_conf(replace(ss.DEFAULT, profiles=(SurroundProfile("Dolby Atmos", str(self.surround_wav)),)), path=self.conf)
        conf = self.conf.read_text()
        self.path.write_text("{bad")
        with self.assertRaises(ProfileStoreError):
            self.store.load()
        svc = self.service()
        self.assertFalse(self.refreshed(svc).needs_restart)  # the shown defaults are not the user's settings
        svc.add_profile("Atmos", str(self.surround_wav))
        self.assertIn("Profiles cannot be read", self.got["problem"][0])
        self.assertEqual(self.got["state"][-1].settings, ss.DEFAULT)
        svc.set_gain(0, 2.0)  # still applied live
        self.wait_for(lambda: len(self.got["problem"]) == 2)
        self.assertEqual(self.pw_cli(72)[-1][4], live_params(replace(ss.DEFAULT, gains=(2.0,) + (0.0,) * 9)))
        self.settle(1.2)
        svc.restart_audio()
        self.wait_for(lambda: self.audio.named("systemctl"))
        self.assertFalse(self.got["state"][-1].needs_restart)
        svc.stop()
        self.assertEqual(self.conf.read_text(), conf)  # the profiles stay in the conf
        self.assertEqual(self.path.read_text(), "{bad")

    def test_a_conf_that_cannot_be_written_is_a_problem(self):
        svc = self.ready()
        with mock.patch("os.replace", side_effect=[None, OSError(13, "Permission denied")]):
            svc.add_profile("Sonic", str(self.surround_wav))  # profiles.json saves, the conf does not
        self.assertEqual(self.got["problem"],
                         ["The sound settings cannot be written ([Errno 13] Permission denied)."])

    # --- restart ---------------------------------------------------------------------------------

    def test_only_restart_audio_restarts_pipewire_and_switches_back_afterwards(self):
        svc = self.ready()
        svc.add_profile("Sonic", str(self.surround_wav))
        svc.remove_profile("Sonic")
        svc.set_exceptions(["discord"])
        self.refreshed(svc)
        svc.set_mode(ATMOS)
        self.wait_for(lambda: self.got["state"][-1].active == ATMOS)
        svc.set_gain(0, 3.0)
        self.wait_for(svc._timer.isActive)
        self.assertNotIn('"Gain" = 3.0', self.conf.read_text())
        self.assertEqual(self.audio.named("systemctl"), [])
        self.audio.calls.clear()
        self.audio.default = GAME_SINK  # what WirePlumber may choose after the restart
        svc.restart_audio()
        self.assertIn('"Gain" = 3.0', self.conf.read_text())  # the pending write lands before the restart
        self.assertEqual(self.gains()[0], 3.0)  # and the store is flushed with it
        self.wait_for(lambda: ["pactl", "get-default-sink"] in self.audio.calls)
        self.assertEqual(self.audio.calls[0], RESTART)
        self.assertEqual(self.audio.named("pactl", "set-default-sink"), [["pactl", "set-default-sink", ATMOS]])
        self.wait_for(lambda: self.got["state"][-1].active == ATMOS)
        self.assertEqual(self.audio.named("systemctl"), [RESTART])

    def test_restart_writes_an_eq_value_still_being_applied(self):
        self.audio.gate = threading.Event()
        svc = self.ready()
        svc.set_gain(0, 4.0)
        self.assertTrue(self.audio.entered.wait(3))
        svc.restart_audio()
        self.assertIn('"Gain" = 4.0', self.conf.read_text())  # the eq job runs before the restart
        self.audio.gate.set()
        self.wait_for(lambda: self.audio.named("systemctl"))

    def test_restart_waits_for_the_sinks_and_keeps_a_non_tuxgear_choice(self):
        svc = self.ready()
        self.audio.calls.clear()
        self.audio.down = 2
        svc.restart_audio()
        self.wait_for(lambda: ["pactl", "get-default-sink"] in self.audio.calls)
        self.assertEqual(self.audio.calls[0], RESTART)
        self.assertEqual(self.audio.named("pactl", "set-default-sink"), [])  # the Game sink was active: no switch
        self.assertEqual(self.got["problem"], [])

    def test_a_restart_shows_while_it_runs_and_a_second_request_meanwhile_is_ignored(self):
        svc = self.ready()
        gate = threading.Event()
        answer = self.audio.answer
        self.audio.answer = lambda argv: (gate.wait(3) if argv[0] == "systemctl" else None, answer(argv))[1]
        svc.restart_audio()
        self.assertTrue(self.got["state"][-1].restarting)
        svc.restart_audio()
        gate.set()
        self.wait_for(lambda: not self.got["state"][-1].restarting)
        self.settle()
        self.assertEqual(self.audio.named("systemctl"), [RESTART])
        svc.restart_audio()  # done: the next request runs
        self.wait_for(lambda: len(self.audio.named("systemctl")) == 2)

    def test_a_failed_restart_is_a_problem(self):
        svc = self.ready()
        self.audio.errors["systemctl"] = subprocess.CalledProcessError(1, RESTART, "", "Failed to restart\n")
        svc.restart_audio()
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"], ["The audio system refused the change (Failed to restart)."])

    # --- threads ---------------------------------------------------------------------------------

    def test_the_service_imports_no_ui_module(self):
        import ast
        tree = ast.parse(Path(ss.__file__).read_text())
        imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse(imported & {"tuxgear.pages", "tuxgear.window", "PyQt6.QtWidgets"})

    def test_stop_joins_the_worker_and_writes_a_pending_conf(self):
        self.audio.gate = threading.Event()
        svc = self.ready()
        svc.set_gain(0, 1.0)
        self.assertTrue(self.audio.entered.wait(3))
        self.assertEqual([t.name for t in own_threads()], ["tuxgear-sound"])
        self.audio.gate.set()
        self.wait_for(svc._timer.isActive)  # confirmed; the store follows with the conf
        self.assertNotIn('"Gain" = 1.0', self.conf.read_text())
        start = time.time()
        svc.stop()
        self.assertLess(time.time() - start, 2)
        self.assertEqual(own_threads(), [])
        self.assertIn('"Gain" = 1.0', self.conf.read_text())
        calls = len(self.audio.calls)
        svc.refresh()  # ignored after stop: no new threads, no commands
        svc.set_gain(0, 2.0)
        svc.restart_audio()
        self.settle()
        self.assertEqual(own_threads(), [])
        self.assertEqual(len(self.audio.calls), calls)
