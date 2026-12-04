import os
import socket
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
    QApplication = ms = None
else:
    from tuxgear import mouse_service as ms

from tuxgear.controls.hidpp_mouse import WRITE_ALLOWED, Mismatch
from tuxgear.profiles import Analog, ProfileStore
from tests.test_hidpp_mouse import ENGLISH, REF, FakeMouse, OldMouse, profile

TREF = replace(REF, node="/nonexistent/tuxgear-test-hidraw")  # never a real node
UID = TREF.unit_id
LINK_UP = bytes.fromhex("10 01 41 11 b2 bd 40")
LINK_DOWN = bytes.fromhex("10 01 41 11 72 bd 40")
RECONFIGURE = bytes.fromhex("11 01 04 00 01 01 01").ljust(20, b"\0")


class ConnMouse(FakeMouse):
    INDEX = {**FakeMouse.INDEX, 0x1D4B: 4}


class OldConnMouse(OldMouse):
    INDEX = {**OldMouse.INDEX, 0x1D4B: 4}


def own_threads():
    return [t for t in threading.enumerate() if t.name.startswith("tuxgear-")]


@unittest.skipIf(ms is None, "PyQt6 not installed")
class WatcherTest(unittest.TestCase):
    def test_watcher_ends_when_node_disappears(self):
        with tempfile.TemporaryDirectory() as d:
            # a directory fd: select reports it readable and read raises OSError, like a vanished node
            w = ms.ConnectionWatcher("/dev/x", lambda slot: None, opener=lambda node, flags: os.open(d, os.O_RDONLY))
            w.start()
            w.join(1)
            self.assertFalse(w.is_alive())

    def test_watcher_reports_link_established_and_reconfiguration_only(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(b.close)
        got = []
        w = ms.ConnectionWatcher("/dev/x", got.append, opener=lambda node, flags: a.detach(), reconfigure={1: 4})
        w.start()
        for frame in (LINK_DOWN, LINK_UP, RECONFIGURE, bytes.fromhex("11 01 05 00 01 01 01"),
                      bytes.fromhex("11 01 04 00 01 00 01"), bytes.fromhex("11 01 04 1a 01 01 01")):
            b.send(frame)
        deadline = time.time() + 2
        while len(got) < 2 and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.1)
        w.stop()
        w.join(1)
        self.assertFalse(w.is_alive())
        self.assertEqual(got, [1, 1])


@unittest.skipIf(ms is None, "PyQt6 not installed")
class ExplainTest(unittest.TestCase):
    def test_a_restore_mismatch_reads_as_words(self):
        with mock.patch.dict(os.environ, ENGLISH):
            self.assertEqual(ms.explain(Mismatch((2, 2))), "The mouse reports host mode, onboard profile 2.")
            self.assertEqual(ms.explain(Mismatch(Analog(4, 2, 3))),
                             "The mouse reports actuation 4, rapid trigger 2, haptics 3.")
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}):
            self.assertEqual(ms.explain(Mismatch((2, 2))), "Die Maus meldet Host-Modus, Onboard-Profil 2.")


@unittest.skipIf(ms is None, "PyQt6 not installed")
class MouseServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = mock.patch.dict(os.environ, ENGLISH)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "profiles.json"
        self.store = ProfileStore(self.path)
        self.store.load()
        self.fake = ConnMouse()
        self.peers = []
        self.experimental = True
        self.find = lambda transport: [TREF]

    def opener(self, node, flags):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.peers.append(b)
        return a.detach()

    def service(self, transport=None):
        svc = ms.MouseService(self.store, lambda: self.experimental, find=lambda transport: self.find(transport),
                              transport=transport or self.fake, opener=self.opener)
        self.got = {"mice": [], "changed": [], "problem": [], "store_error": [], "discover_failed": []}
        for name, items in self.got.items():
            getattr(svc, name).connect(lambda *a, items=items: items.append(a[0] if len(a) == 1 else a))

        def cleanup():
            svc.stop()
            self.assertEqual(own_threads(), [])
            for p in self.peers:
                p.close()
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

    def settle(self, seconds=0.3):
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.005)

    def discovered(self, svc):
        svc.discover()
        self.wait_for(lambda: self.got["mice"])
        self.wait_for(lambda: self.peers)  # watcher opened the (fake) node
        return self.got["mice"][-1][0]

    def writes(self):
        return [p for p in self.fake.pairs() if p in WRITE_ALLOWED]

    def with_active(self, p=None):
        self.store.put(UID, p or profile())
        self.store.set_active(UID, (p or profile()).name)

    def test_discover_emits_states_off_the_gui_thread(self):
        threads = []

        def transport(node, request, match, timeout=1.0):
            threads.append(threading.current_thread())
            return self.fake(node, request, match)

        svc = self.service(transport)
        mice = []
        svc.mice.connect(lambda states: mice.append((states, threading.current_thread())))
        svc.discover()
        self.wait_for(lambda: mice)
        states, thread = mice[0]
        self.assertIs(thread, threading.main_thread())
        self.assertNotIn(threading.main_thread(), threads)
        s = states[0]
        self.assertEqual((s.ref, s.onboard, s.dpi, s.lod, s.rate_hz), (TREF, True, 800, 2, 1000))
        self.assertEqual(s.dpi_choices[:2], (100, 150))
        self.assertEqual(s.rate_choices, (125, 250, 500, 1000, 2000, 4000, 8000))
        self.assertEqual(s.analog, (Analog(5, 2, 3), Analog(5, 2, 3)))
        self.assertEqual(s.analog_limits, (10, 5, 5))
        self.assertTrue(s.writable)
        self.assertEqual(self.store.snapshot(UID), s.analog)
        self.assertEqual(self.writes(), [])

    def test_discover_failure_is_reported_not_raised(self):
        def find(transport):
            raise PermissionError(13, "Permission denied")
        self.find = find
        svc = self.service()
        svc.discover()
        self.wait_for(lambda: self.got["discover_failed"])
        self.assertIn("No permission", self.got["discover_failed"][0])

    def test_first_edit_on_mouse_profile_creates_own_profile_and_switches_to_host(self):
        svc = self.service()
        self.discovered(svc)
        svc.set_stages(UID, (800, 1600), 1)
        self.wait_for(lambda: self.fake.dpi == (1600, 1600) and self.got["changed"]
                      and self.got["changed"][-1].dpi == 1600)
        self.assertEqual(self.fake.mode, 2)
        own = self.store.active(UID)
        self.assertEqual((own.name, own.dpi_stages, own.active_stage), ("Own profile", (800, 1600), 1))
        self.assertIn((UID, 'New profile "Own profile" created. Go back with Mouse profile.'), self.got["problem"])

    def test_an_edit_that_changes_nothing_sends_nothing_and_keeps_mouse_profile(self):
        svc = self.service()
        mouse = self.discovered(svc)  # "Mouse profile", onboard, 800 DPI
        sent = len(self.fake.sent)
        svc.set_stage(UID, 0)  # the one stage is already active
        svc.set_stages(UID, (mouse.dpi,), 0)
        svc.set_lod(UID, mouse.lod)
        for b, a in enumerate(mouse.analog):
            svc.set_analog(UID, b, a)
        self.settle()
        self.assertEqual(self.store.profiles(UID), [])
        self.assertIsNone(self.store.active(UID))
        self.assertEqual(self.fake.mode, 1)  # still onboard
        self.assertEqual(self.fake.sent[sent:], [])
        self.assertEqual(self.got["problem"], [])

        self.with_active(profile(dpi_stages=(400, 1600), active_stage=1, lod=2))  # a saved profile: same rule
        self.fake.mode = 2
        svc.set_stage(UID, 1)
        svc.set_lod(UID, 2)
        svc.set_analog(UID, 0, profile().analog[0])
        self.settle()
        self.assertEqual(self.fake.sent[sent:], [])
        self.assertEqual(self.got["changed"], [])

    def test_first_edit_does_not_overwrite_an_existing_own_profile(self):
        self.store.put(UID, profile(name="Own profile"))
        svc = self.service()
        self.discovered(svc)
        svc.set_lod(UID, 1)  # a real change (clicking the active stage again changes nothing)
        self.wait_for(lambda: self.store.active(UID) is not None)
        self.assertEqual(self.store.active(UID).name, "Own profile 2")
        self.assertEqual(self.store.profiles(UID)[0], profile(name="Own profile"))

    def test_requested_includes_edits_not_confirmed_yet(self):
        svc = self.service()
        self.discovered(svc)
        self.assertIsNone(svc.requested(UID))  # "Mouse profile"
        self.with_active(profile(dpi_stages=(400, 1600), active_stage=1))
        self.fake.mode = 2  # host mode, as after activating the profile
        svc.set_stages(UID, (400, 1600, 3200), 2)  # no event processing: nothing confirmed yet
        self.assertEqual(svc.requested(UID).dpi_stages, (400, 1600, 3200))
        self.assertEqual(self.store.active(UID).dpi_stages, (400, 1600))
        self.wait_for(lambda: self.store.active(UID).dpi_stages == (400, 1600, 3200))
        self.assertEqual(svc.requested(UID), self.store.active(UID))

    def test_an_edit_confirmed_after_a_rename_is_saved_under_the_new_name(self):
        self.with_active()  # "Game", stage 1 of (400, 1600)
        self.fake.mode = 2
        svc = self.service()
        self.discovered(svc)
        svc.set_stage(UID, 0)
        self.store.rename(UID, "Game", "Renamed")  # the Profiles page, before the mouse confirms
        self.assertEqual(svc.requested(UID).active_stage, 0)  # the edit is still on its way
        self.wait_for(lambda: self.got["changed"] and self.got["changed"][-1].dpi == 400)
        self.assertEqual((self.store.active(UID).name, self.store.active(UID).active_stage), ("Renamed", 0))
        self.assertEqual(svc.requested(UID), self.store.active(UID))

    def test_an_edit_confirmed_after_a_profile_switch_is_not_saved_into_the_new_profile(self):
        self.store.put(UID, profile(name="B", dpi_stages=(1200,), active_stage=0))
        self.with_active()  # "Game", stage 1 of (400, 1600)
        self.fake.mode = 2
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def transport(node, request, match, timeout=1.0):
            if request[2] == 9 and request[3] >> 4 == 6 and not entered.is_set():  # first SetSensorDpi
                entered.set()
                gate.wait(3)
            return self.fake(node, request, match)

        svc = self.service(transport)
        self.discovered(svc)
        svc.set_stage(UID, 0)
        self.wait_for(entered.is_set)
        svc.activate(UID, "B")  # while the edit is being written
        gate.set()
        self.wait_for(lambda: self.fake.dpi == (1200, 1200) and self.got["changed"]
                      and self.got["changed"][-1].dpi == 1200)
        self.assertEqual(self.store.active(UID), profile(name="B", dpi_stages=(1200,), active_stage=0))
        self.assertEqual(self.store.profiles(UID)[1].active_stage, 1)  # nor into the old one: it was left

    def test_a_refused_edit_keeps_a_newer_edit_requested(self):
        self.with_active()
        self.fake.mode = 2
        self.fake.reject_on = {(0x2202, 6): 0x02}
        svc = self.service()
        self.discovered(svc)
        seen = []
        svc.problem.connect(lambda uid, text: seen.append(svc.requested(UID)))
        svc.set_stage(UID, 0)  # refused by the mouse
        svc.set_analog(UID, 1, Analog(8, 4, 1))  # made while the refused one was still on its way
        self.wait_for(lambda: seen)
        self.assertEqual(seen[0].analog[1], Analog(8, 4, 1))  # still shown as requested when the refusal arrives
        self.wait_for(lambda: self.store.active(UID).analog[1] == Analog(8, 4, 1))
        self.assertEqual(self.store.active(UID).active_stage, 1)  # the refused stage is not saved

    def test_rejected_write_is_not_saved_and_problem_is_emitted(self):
        self.with_active()  # stored as active, but the mouse is still in onboard mode: DPI writes get 0x05
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        before = self.path.read_bytes()
        svc.set_stage(UID, 0)
        self.wait_for(lambda: self.got["problem"] and self.got["changed"])
        self.assertIn("0x05", self.got["problem"][0][1])
        self.assertEqual(self.got["changed"][-1].dpi, 800)  # the read-back value, for the control to snap back
        self.assertEqual(self.store.active(UID).active_stage, 1)
        self.assertEqual(self.path.read_bytes(), before)

    def test_rapid_stage_clicks_are_coalesced_to_the_last_value(self):
        self.with_active(profile(dpi_stages=(400, 800, 1200, 1600, 2000), active_stage=0))
        self.fake.mode = 2
        gate, entered = threading.Event(), threading.Event()

        def transport(node, request, match, timeout=1.0):
            if request[2] == 9 and request[3] >> 4 == 6:  # 0x2202 SetSensorDpi
                entered.set()
                gate.wait(3)
            return self.fake(node, request, match)

        svc = self.service(transport)
        self.discovered(svc)
        svc.set_stage(UID, 1)
        self.assertTrue(entered.wait(3))
        for i in (3, 4, 0, 1, 3, 4, 1, 3, 2):
            svc.set_stage(UID, i)
        gate.set()
        self.wait_for(lambda: self.store.active(UID).active_stage == 2)
        self.settle(0.2)
        dpi_writes = [r for r in self.fake.sent if r[2] == 9 and r[3] >> 4 == 6]
        self.assertLessEqual(len(dpi_writes), 2)
        self.assertEqual(dpi_writes[-1][5:7], (1200).to_bytes(2, "big"))
        self.assertEqual(self.fake.dpi, (1200, 1200))
        self.assertEqual(self.got["changed"][-1].dpi, 1200)

    def test_no_answer_while_writing_leaves_profile_file_unchanged(self):
        self.with_active()
        self.fake.mode = 2
        self.fake.silent_on.add((0x2202, 6))
        svc = self.service()
        self.discovered(svc)
        before = self.path.read_bytes()
        svc.set_stage(UID, 0)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"], [(UID, "The mouse did not answer.")])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.active(UID).active_stage, 1)

    def test_set_lod_accepts_only_measured_levels_and_analog_edit_is_saved(self):
        self.with_active()
        self.fake.mode = 2
        svc = self.service()
        self.discovered(svc)
        svc.set_lod(UID, 0)
        self.assertEqual(self.got["problem"], [(UID, "DPI and lift-off height: the mouse does not support this value.")])
        svc.set_lod(UID, 2)
        svc.set_analog(UID, 1, Analog(8, 4, 1))
        self.wait_for(lambda: self.store.active(UID).analog[1] == Analog(8, 4, 1) and self.store.active(UID).lod == 2)
        self.assertEqual(self.store.active(UID).analog[0], profile().analog[0])
        self.assertEqual(self.fake.analog[1][:3], [8, 4, 1])
        self.assertEqual(self.got["changed"][-1].analog[1], Analog(8, 4, 1))

    def test_activate_applies_profile_and_mouse_profile_restores_onboard(self):
        svc = self.service()
        self.discovered(svc)
        self.store.put(UID, profile())
        svc.activate(UID, "Game")
        self.wait_for(lambda: self.fake.mode == 2 and self.got["changed"])
        self.assertEqual(self.fake.dpi, (1600, 1600))
        self.assertEqual(self.store.active(UID).name, "Game")
        svc.activate(UID, None)
        self.wait_for(lambda: self.fake.mode == 1 and self.got["changed"][-1].onboard)
        self.assertEqual([a[:3] for a in self.fake.analog], [[5, 2, 3], [5, 2, 3]])  # the snapshot
        self.assertIsNone(self.store.active(UID))

    def test_watcher_event_applies_active_profile_only_when_auto_apply_on(self):
        self.with_active()
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        self.peers[0].send(LINK_UP)
        self.settle()
        self.assertEqual(self.writes(), [])
        svc.set_auto_apply(True)
        self.peers[0].send(LINK_UP)
        self.wait_for(lambda: self.fake.mode == 2 and self.got["changed"])
        self.peers[0].send(RECONFIGURE)  # same connect burst: no second apply
        self.settle()
        self.assertEqual(self.fake.dpi, (1600, 1600))
        self.assertEqual(self.fake.analog[0][:3], [6, 3, 4])
        self.assertEqual(self.writes().count((0x8100, 1)), 1)
        self.assertNotIn((0x8061, 3), self.fake.pairs())

    def test_discovery_applies_active_profile_to_a_mouse_found_in_onboard_mode(self):
        self.with_active()
        svc = self.service()
        self.discovered(svc)
        self.wait_for(lambda: self.fake.mode == 2)
        self.assertEqual(self.fake.dpi, (1600, 1600))

    def test_a_background_apply_waits_until_the_mouse_reads_its_dpi(self):
        self.with_active()
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        svc.set_auto_apply(True)
        self.fake.silent_on.add((0x2202, 5))  # just powered on: device info answers, the sensor not yet
        self.peers[0].send(LINK_UP)
        self.settle()
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.got["problem"], [])  # the next connect event tries again

    def test_watcher_event_with_mouse_profile_writes_nothing(self):
        svc = self.service()
        self.discovered(svc)
        self.peers[0].send(LINK_UP)
        self.peers[0].send(RECONFIGURE)
        self.settle()
        self.assertEqual(self.writes(), [])

    def test_stop_joins_all_threads(self):
        self.with_active()
        self.fake.mode = 2
        svc = self.service()
        self.discovered(svc)
        svc.set_stage(UID, 0)
        self.assertTrue(own_threads())
        start = time.time()
        svc.stop()
        self.assertLess(time.time() - start, 2)
        self.assertEqual(own_threads(), [])
        svc.discover()  # ignored after stop: no new threads
        self.assertEqual(own_threads(), [])

    def test_a_job_or_discovery_that_gets_the_lock_after_stop_sends_nothing(self):
        svc = self.service()
        self.discovered(svc)
        ran = []
        job = svc._job(UID, lambda: ran.append(1))  # e.g. waited for a discovery longer than stop() joins
        svc.stop()
        sent = len(self.fake.sent)
        job()
        svc._discover(dict(svc._states))
        self.assertEqual((ran, self.fake.sent[sent:]), ([], []))

    def test_broken_store_means_no_background_writes(self):
        self.path.write_text("{bad")
        with self.assertRaises(Exception):
            self.store.load()
        svc = self.service()
        self.discovered(svc)
        self.peers[0].send(LINK_UP)
        svc.set_lod(UID, 1)  # a real change: it would start "Own profile", which the broken file refuses
        self.settle()
        self.assertEqual(self.writes(), [])
        self.assertTrue(self.got["store_error"])
        self.assertEqual(self.path.read_text(), "{bad")

    def test_writes_refused_on_unverified_mouse_without_experimental(self):
        self.experimental = False
        self.find = lambda transport: [replace(TREF, model="0000")]  # a model nobody has verified
        self.fake.info = bytes.fromhex("03 1A2B3C4D 0004 0000 0000 0000")
        svc = self.service()
        state = self.discovered(svc)
        self.assertFalse(state.writable)
        svc.set_stage(UID, 0)
        svc.set_stages(UID, (800, 1600), 0)
        svc.set_lod(UID, 1)
        svc.set_analog(UID, 0, Analog(6, 3, 4))
        svc.activate(UID, "Game")
        self.settle()
        needs = (UID, 'Changing settings on this mouse needs "Allow changes on untested devices".')
        self.assertEqual(self.got["problem"], [needs] * 5)
        self.assertEqual(self.writes(), [])

    def test_mouse_profile_restore_works_without_experimental(self):
        self.with_active()
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        self.fake.mode, self.fake.profile = 2, b"\x00\x02"  # left in host mode by an earlier session
        self.fake.analog[0][:3] = [9, 4, 1]
        self.experimental = False
        svc.activate(UID, None)
        self.wait_for(lambda: self.fake.mode == 1 and self.got["changed"])
        self.assertEqual(self.fake.profile, b"\x00\x01")
        self.assertEqual(self.fake.analog[0][:3], [5, 2, 3])  # the snapshot
        self.assertIsNone(self.store.active(UID))
        self.assertEqual(self.got["problem"], [])

    def test_background_apply_never_replaces_a_users_profile_switch(self):
        self.store.put(UID, profile(name="B", dpi_stages=(1200,), active_stage=0))
        self.with_active()  # "Game" (1600 DPI); the mouse is onboard, so discovery applies it
        gate, entered = threading.Event(), threading.Event()

        def transport(node, request, match, timeout=1.0):
            if request[2] == 14 and request[3] >> 4 == 1 and not entered.is_set():  # first 0x8100 SetMode
                entered.set()
                gate.wait(3)
            return self.fake(node, request, match)

        svc = self.service(transport)
        svc.discover()
        self.wait_for(entered.is_set)  # the background apply of "Game" is running
        self.wait_for(lambda: self.peers)
        svc.activate(UID, "B")
        self.peers[0].send(RECONFIGURE)  # same connect burst, arrives while the user's switch is queued
        self.settle(0.2)
        gate.set()
        self.wait_for(lambda: self.fake.dpi == (1200, 1200))
        self.settle()
        self.assertEqual(self.fake.dpi, (1200, 1200))
        self.assertEqual(self.store.active(UID).name, "B")
        self.assertEqual(self.got["changed"][-1].dpi, 1200)

    def test_invalid_edits_and_unknown_profile_are_problem_lines_without_side_effects(self):
        svc = self.service()
        self.discovered(svc)
        before = self.path.read_bytes()
        svc.set_stage(UID, 1)  # "Mouse profile" has one stage
        svc.set_stages(UID, (), 0)
        svc.set_lod(UID, 0)
        svc.set_analog(UID, 5, Analog(1, 1, 1))
        svc.activate(UID, "Nope")
        self.settle()
        self.assertEqual(len(self.got["problem"]), 5)
        self.assertEqual(self.got["problem"][4], (UID, 'There is no profile "Nope".'))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.profiles(UID), [])
        self.assertEqual(self.writes(), [])

    def test_discovery_never_reads_a_mouse_while_one_of_its_writes_runs(self):
        self.with_active()
        self.fake.mode = 2  # host mode: discovery applies nothing
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def transport(node, request, match, timeout=1.0):
            if request[2] == 9 and request[3] >> 4 == 6 and not entered.is_set():  # first SetSensorDpi
                entered.set()
                gate.wait(3)
            return self.fake(node, request, match)

        svc = self.service(transport)
        self.discovered(svc)
        svc.set_stage(UID, 0)
        self.wait_for(entered.is_set)
        sent = len(self.fake.sent)
        n = len(self.got["mice"])
        svc.discover()
        self.settle(0.2)
        self.assertEqual(len(self.fake.sent), sent)  # discovery waits for the write
        gate.set()
        self.wait_for(lambda: len(self.got["mice"]) > n)
        self.assertEqual(self.got["mice"][-1][0].dpi, 400)

    def test_a_discovery_read_before_a_profile_switch_neither_reapplies_nor_comes_after_it(self):
        self.store.put(UID, profile())
        svc = self.service()
        self.discovered(svc)  # "Mouse profile", onboard
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        original = self.fake.answer

        def answer(r):  # the next discovery stops after reading onboard mode, before the analog values
            if r[2] == ConnMouse.INDEX[0x1B0C] and r[3] >> 4 == 2 and not entered.is_set():
                entered.set()
                gate.wait(3)
            return original(r)
        self.fake.answer = answer
        n = len(self.got["mice"])
        svc.discover()
        self.wait_for(entered.is_set)
        svc.activate(UID, "Game")  # the user switches while that read is on its way
        self.settle()
        gate.set()
        self.wait_for(lambda: len(self.got["mice"]) > n and self.got["changed"] and not self.got["changed"][-1].onboard)
        self.settle()
        self.assertTrue(self.got["mice"][-1][0].onboard)  # what discovery read, before the switch
        self.assertFalse(svc._states[UID].onboard)  # the switch's confirmed state came after it, and stays
        self.assertEqual(self.writes().count((0x8100, 1)), 1)  # no second, background apply

    def test_background_apply_after_an_edit_applies_the_edited_value(self):
        self.with_active()  # "Game", stage 1 = 1600 DPI
        self.fake.mode = 2  # already in host mode: discovery applies nothing
        gate, entered = threading.Event(), threading.Event()

        def transport(node, request, match, timeout=1.0):
            if request[2] == 9 and request[3] >> 4 == 6 and not entered.is_set():  # first SetSensorDpi
                entered.set()
                gate.wait(3)
            return self.fake(node, request, match)

        svc = self.service(transport)
        self.discovered(svc)
        svc.set_stage(UID, 0)  # 400 DPI, held in the write
        self.wait_for(entered.is_set)
        self.peers[0].send(LINK_UP)  # the auto job queues behind the edit
        self.settle(0.2)
        gate.set()
        self.wait_for(lambda: self.writes().count((0x8100, 1)) == 1 and self.got["changed"]
                      and self.got["changed"][-1].dpi == 400)
        self.settle()
        self.assertEqual(self.fake.dpi, (400, 400))
        self.assertEqual(self.store.active(UID).active_stage, 0)

    def test_failed_discovery_keeps_the_known_mice(self):
        svc = self.service()
        self.discovered(svc)

        def find(transport):
            raise PermissionError(13, "Permission denied")
        self.find = find
        svc.discover()
        self.wait_for(lambda: self.got["discover_failed"])
        self.settle(0.1)
        self.assertEqual(len(self.got["mice"]), 1)  # no empty list that would remove the mouse's controls
        svc.set_stages(UID, (800, 1600), 1)  # still known: the edit is handled, not ignored
        self.wait_for(lambda: self.store.active(UID) is not None)

    def test_partial_discovery_keeps_a_known_mouse_that_still_answers(self):
        child = replace(TREF, node="/nonexistent/tuxgear-test-child", dev=0xFF)

        def transport(node, request, match, timeout=1.0):
            if node == child.node:
                raise BrokenPipeError(32, "Broken pipe")
            return self.fake(node, request, match)

        svc = self.service(transport)
        self.discovered(svc)
        for refs in ([], [child]):  # find missed it, or found it only on a failing node
            self.find = lambda transport, refs=refs: refs
            n = len(self.got["mice"])
            svc.discover()
            self.wait_for(lambda: len(self.got["mice"]) > n)
            self.assertEqual([s.ref for s in self.got["mice"][-1]], [TREF])
        self.fake.dev = 2  # the mouse no longer answers at its known place: it is gone
        self.find = lambda transport: []
        svc.discover()
        self.wait_for(lambda: self.got["mice"][-1] == [])

    def test_a_failed_apply_reports_its_lines_after_the_read_back_state(self):
        self.with_active()
        self.fake.reject_on = {(0x8100, 1): 0x05}
        svc = self.service()
        order = []
        svc.changed.connect(lambda state: order.append("changed"))
        svc.problem.connect(lambda uid, text: order.append("problem"))
        self.discovered(svc)  # onboard: the background apply runs and is refused
        self.wait_for(lambda: "problem" in order and "changed" in order)
        self.settle(0.1)
        self.assertEqual(order, ["changed", "problem"])  # the tray keeps a line until the next `changed`

    def test_snapshot_is_taken_only_in_onboard_mode(self):
        self.fake.mode = 2  # left in host mode: its analog values are not the mouse's own
        self.fake.analog[0][:3] = [9, 4, 1]
        svc = self.service()
        self.discovered(svc)
        self.assertIsNone(self.store.snapshot(UID))
        self.fake.mode, self.fake.analog[0][:3] = 1, [5, 2, 3]
        n = len(self.got["mice"])
        svc.discover()
        self.wait_for(lambda: len(self.got["mice"]) > n)
        self.assertEqual(self.store.snapshot(UID), (Analog(5, 2, 3), Analog(5, 2, 3)))

    def test_another_device_at_the_known_slot_gets_nothing(self):
        self.store.put(UID, profile())
        svc = self.service()
        self.discovered(svc)  # "Mouse profile": nothing applied
        self.fake.info = bytes.fromhex("03 11223344 0004 40BD 0000 0000")  # same model, another unit took the slot
        svc.activate(UID, "Game")
        svc.set_analog(UID, 0, Analog(9, 4, 1))
        self.peers[0].send(LINK_UP)  # a background apply at the known slot
        self.wait_for(lambda: len(self.got["problem"]) == 2)
        self.settle()
        self.assertEqual(self.got["problem"], [(UID, "The mouse did not answer.")] * 2)
        self.assertEqual(self.writes(), [])
        self.find = lambda transport: []  # find missed the mouse: its old place is read, and it is not there
        self.assertEqual(self.rediscover(svc), [])

    def test_a_busy_reply_keeps_the_known_reconnect_index(self):
        busy = []

        def transport(node, request, match, timeout=1.0):
            if busy and request[2] == 0 and request[3] >> 4 == 0 and request[4:6] == b"\x1d\x4b":
                reply = bytes([0x11, request[1], 0xFF, 0, request[3], 0x08]).ljust(20, b"\0")
                return reply if match(reply) else None
            return self.fake(node, request, match, timeout)

        self.with_active()
        svc = self.service(transport)
        svc.set_auto_apply(False)
        self.discovered(svc)
        busy.append(True)  # the next discovery's 0x1D4B lookup is answered "busy"
        self.rediscover(svc)
        svc.set_auto_apply(True)
        self.peers[0].send(RECONFIGURE)  # the reconnect event alone, without a link event
        self.wait_for(lambda: self.fake.mode == 2)

    def test_a_connect_event_goes_to_the_mouse_now_at_the_slot(self):
        other = replace(TREF, unit_id="11223344")
        self.store.put(other.unit_id, profile())
        self.store.set_active(other.unit_id, "Game")
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        self.fake.info = bytes.fromhex("03 11223344 0004 40BD 0000 0000")  # another unit took the slot
        self.find = lambda transport: [other]
        self.rediscover(svc)
        svc.set_auto_apply(True)
        self.peers[0].send(LINK_UP)
        self.wait_for(lambda: self.fake.mode == 2)  # applied directly, not through the old mouse's entry

    def test_mouse_profile_is_not_restored_on_another_device_at_the_known_slot(self):
        self.with_active()
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        self.fake.info = bytes.fromhex("03 11223344 0004 40BD 0000 0000")
        svc.activate(UID, None)
        self.wait_for(lambda: self.got["problem"])
        self.settle(0.1)
        self.assertEqual(self.got["problem"], [(UID, "The mouse did not answer.")])
        self.assertEqual(self.writes(), [])

    def test_a_programming_error_is_logged_not_shown_as_a_mouse_problem(self):
        self.store.put(UID, profile())
        svc = self.service()
        self.discovered(svc)
        with mock.patch.object(ms, "apply_profile", side_effect=ValueError("bug")), \
                self.assertLogs(ms.log, "ERROR") as logs:
            svc.activate(UID, "Game")
            self.wait_for(lambda: logs.records)
        self.settle(0.1)
        self.assertEqual(self.got["problem"], [])
        self.fake.rate = 9  # a value the mouse sends that TuxGear cannot use is still the mouse's problem
        self.find = lambda transport: []
        with self.assertNoLogs(ms.log, "ERROR"):
            self.assertEqual(self.rediscover(svc), [])  # not read, and its node is gone

    def rediscover(self, svc):
        n = len(self.got["mice"])
        svc.discover()
        self.wait_for(lambda: len(self.got["mice"]) > n)
        return self.got["mice"][-1]

    def test_discovery_reapplies_when_the_mouse_fell_back_to_onboard_mode(self):
        self.with_active()
        svc = self.service()
        self.discovered(svc)
        self.wait_for(lambda: self.fake.mode == 2 and self.got["changed"])
        self.settle(0.1)
        svc._clock = lambda: time.monotonic() + 10  # a later connect, not the same burst
        self.fake.mode, self.fake.dpi = 1, (800, 800)  # replugged within one poll: no event was seen
        self.rediscover(svc)
        self.wait_for(lambda: self.fake.mode == 2 and self.fake.dpi == (1600, 1600))
        self.assertEqual(self.writes().count((0x8100, 1)), 2)

    def test_discovery_reapplies_and_watches_when_the_mouse_moved_to_a_new_node(self):
        self.with_active()
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)  # onboard, nothing applied
        svc.set_auto_apply(True)
        moved = replace(TREF, node="/nonexistent/tuxgear-test-hidraw-2")
        self.find = lambda transport: [moved]
        self.rediscover(svc)
        self.wait_for(lambda: self.fake.mode == 2)
        self.wait_for(lambda: len(self.peers) == 2)  # a watcher on the new node
        self.assertEqual(self.got["mice"][-1][0].ref, moved)

    def test_a_refused_host_mode_is_not_retried_by_every_discovery(self):
        self.with_active()
        self.fake.reject_on = {(0x8100, 1): 0x05}
        svc = self.service()
        self.discovered(svc)
        self.wait_for(lambda: self.got["problem"])
        svc._clock = lambda: time.monotonic() + 10
        self.rediscover(svc)
        self.settle()
        self.assertEqual(self.writes().count((0x8100, 1)), 1)

    def test_a_known_mouse_that_stops_answering_stays_until_its_node_is_gone(self):
        node = Path(self.path.parent) / "hidraw-test"
        node.touch()
        ref = replace(TREF, node=str(node))
        self.find = lambda transport: [ref]
        self.with_active()
        svc = self.service()
        svc.set_auto_apply(False)
        self.discovered(svc)
        svc.set_auto_apply(True)
        self.fake.dev, self.find = 2, (lambda transport: [])  # switched off: the receiver answers no more
        (gone,) = self.rediscover(svc)
        self.assertEqual((gone.ref, gone.answering), (ref, False))
        self.settle(0.1)
        self.assertEqual(self.got["problem"], [(UID, "The mouse did not answer.")])
        self.rediscover(svc)  # still off: the cause is not repeated
        self.settle(0.1)
        self.assertEqual(len(self.got["problem"]), 1)
        self.assertEqual(self.writes(), [])
        self.fake.dev = 1  # switched on: the receiver announces it, the mouse is read again and gets its profile
        self.peers[0].send(LINK_UP)
        self.wait_for(lambda: self.got["mice"][-1][0].answering and self.fake.mode == 2)
        self.wait_for(lambda: self.got["changed"] and self.got["changed"][-1].answering)
        self.fake.dev = 2
        node.unlink()  # receiver unplugged
        self.assertEqual(self.rediscover(svc), [])

    def old_mouse(self):
        """A mouse without 0x8100 has no connect state to read, so discovery is where its profile is applied."""
        self.fake = OldConnMouse()
        self.store.put(UID, profile(analog=()))
        self.store.set_active(UID, "Game")

    def test_mouse_without_onboard_profiles_keeps_its_first_analog_snapshot(self):
        class WithAnalog(OldConnMouse):
            INDEX = {**OldConnMouse.INDEX, 0x1B0C: 12}
        self.old_mouse()
        self.fake = WithAnalog()
        svc = self.service()
        self.discovered(svc)
        self.assertEqual(self.store.snapshot(UID), (Analog(5, 2, 3), Analog(5, 2, 3)))
        self.fake.analog[0][:3] = [9, 9, 9]
        svc.discover()
        self.wait_for(lambda: len(self.got["mice"]) == 2)
        self.assertEqual(self.store.snapshot(UID)[0], Analog(5, 2, 3))

    def test_edit_problem_line_of_a_mouse_without_lift_off_names_only_dpi(self):
        self.old_mouse()
        svc = self.service()
        self.discovered(svc)
        self.settle()
        svc.set_lod(UID, 7)
        self.assertEqual(self.got["problem"], [(UID, "DPI: the mouse does not support this value.")])

    def dpi_writes(self):
        return self.fake.pairs().count((0x2201, 3))

    def test_mouse_without_onboard_profiles_gets_profile_at_first_discovery(self):
        self.old_mouse()
        svc = self.service()
        self.assertFalse(self.discovered(svc).onboard_profiles)
        self.wait_for(lambda: self.fake.dpi == (1600, 1600))

    def test_mouse_without_onboard_profiles_not_applied_again_while_present(self):
        self.old_mouse()
        svc = self.service()
        self.discovered(svc)
        self.wait_for(lambda: self.dpi_writes() == 1)
        svc._applied.clear()
        svc.discover()
        self.wait_for(lambda: len(self.got["mice"]) == 2)
        self.settle()
        self.assertEqual(self.dpi_writes(), 1)

    def test_mouse_without_onboard_profiles_applied_again_after_it_was_gone(self):
        self.old_mouse()
        svc = self.service()
        self.discovered(svc)
        self.wait_for(lambda: self.dpi_writes() == 1)
        self.find = lambda transport: []
        self.fake.silent_on = {(0x0003, 0)}  # switched off: it answers nowhere, and its node does not exist
        svc.discover()
        self.wait_for(lambda: len(self.got["mice"]) == 2)
        self.assertEqual(self.got["mice"][1], [])
        self.find = lambda transport: [TREF]
        self.fake.silent_on = set()
        svc._applied.clear()
        svc.discover()
        self.wait_for(lambda: self.dpi_writes() == 2)


if __name__ == "__main__":
    unittest.main()
