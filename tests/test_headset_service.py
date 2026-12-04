import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    QApplication = hs = None
else:
    from tuxgear import headset_service as hs
    from tuxgear.headsetcontrol import CAP_LIGHTS, CAP_SIDETONE, HcHeadset, NotConfirmed

from tuxgear.controls.astro_a50x import CommandRefused, HeadsetRef, NoAck
from tuxgear.profiles import ProfileStore, ProfileStoreError
from tests.test_astro_a50x_controls import ack
from tests.test_hidpp_mouse import ENGLISH

REF = HeadsetRef("Logitech A50 X", "/nonexistent/tuxgear-test-hidraw")  # never a real node
NODE = REF.node
KEY = "046d:0b0b"
SIDETONE, BRIGHTNESS, NOISE_GATE = 0x09, 0x0F, 0x14


def own_threads():
    return [t for t in threading.enumerate() if t.name.startswith("tuxgear-")]


class FakeBase:
    """Answers each command with its ack; `silent` drops the ack, `error` raises it from the transport."""

    def __init__(self):
        self.sent: list[bytes] = []
        self.threads: list[threading.Thread] = []
        self.silent = False
        self.error: Exception | None = None
        self.gate: threading.Event | None = None  # when set, the first send waits for it
        self.entered = threading.Event()

    def __call__(self, node, request, match, timeout=1.0):
        self.threads.append(threading.current_thread())
        if self.gate is not None and not self.entered.is_set():
            self.entered.set()
            self.gate.wait(3)
        self.sent.append(request)
        if self.error is not None:
            raise self.error
        reply = ack(request[4])
        return None if self.silent or not match(reply) else reply


@unittest.skipIf(hs is None, "PyQt6 not installed")
class ExplainTest(unittest.TestCase):
    def test_lines_in_english_and_german(self):
        with mock.patch.dict(os.environ, ENGLISH):
            self.assertEqual(hs.explain(NoAck()), "The base station did not confirm the change.")
            self.assertEqual(hs.explain(OSError(19, "No such device")),
                             "The base station is not reachable ([Errno 19] No such device).")
            self.assertIn("udev rule", hs.explain(PermissionError(13, "Permission denied")))
            self.assertIn("does not send", hs.explain(CommandRefused("x")))
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}):
            self.assertEqual(hs.explain(NoAck()), "Die Basisstation hat die Änderung nicht bestätigt.")


HC_REF = hs.headsetcontrol_refs([HcHeadset("G535", 0x046D, 0x0A66, frozenset({CAP_SIDETONE, CAP_LIGHTS}), "ok", None)]) \
    if hs else []


@unittest.skipIf(hs is None, "PyQt6 not installed")
class HeadsetServiceTest(unittest.TestCase):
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
        self.base = FakeBase()
        self.find_threads = []

    def find(self):
        self.find_threads.append(threading.current_thread())
        return [REF]

    def service(self):
        svc = hs.HeadsetService(self.store, find=lambda: self.find(), transport=self.base)
        self.got = {"headsets": [], "changed": [], "problem": []}
        self.gui = []  # threads the signals arrived on
        for name, items in self.got.items():
            getattr(svc, name).connect(
                lambda *a, items=items: (items.append(a[0] if len(a) == 1 else a),
                                         self.gui.append(threading.current_thread())))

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

    def discovered(self, svc):
        svc.discover()
        self.wait_for(lambda: self.got["headsets"])
        return self.got["headsets"][-1]

    def sidetones(self):
        return [r[8] for r in self.base.sent if r[4] == SIDETONE]

    def brightnesses(self):
        return [r[6] for r in self.base.sent if r[4] == BRIGHTNESS]

    def noise_gates(self):
        return [r[6] for r in self.base.sent if r[4] == NOISE_GATE]

    def test_discover_finds_off_the_gui_thread_and_sends_nothing(self):
        svc = self.service()
        self.assertEqual(self.discovered(svc), [hs.HeadsetState(REF, None, None)])  # unknown before any set
        self.assertNotIn(threading.main_thread(), self.find_threads)
        self.assertEqual(set(self.gui), {threading.main_thread()})
        self.assertEqual(self.base.sent, [])
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, None, None))
        self.assertIsNone(svc.requested("/nonexistent/other"))

    def test_discover_shows_the_stored_values(self):
        self.store.set_headset_value(KEY, "sidetone", 2)
        self.store.set_headset_value(KEY, "brightness", 75)
        svc = self.service()
        # a file from before the noise filter: that value is unknown, the others load as stored
        self.assertEqual(self.discovered(svc), [hs.HeadsetState(REF, 2, 75, noise_gate=None)])
        self.store.set_headset_value(KEY, "noise_gate", 1)
        svc.discover()
        self.wait_for(lambda: len(self.got["headsets"]) == 2)
        self.assertEqual(self.got["headsets"][-1], [hs.HeadsetState(REF, 2, 75, noise_gate=1)])
        self.assertEqual(self.base.sent, [])

    def test_noise_gate_is_set_like_the_sidetone(self):
        svc = self.service()
        self.assertEqual(self.discovered(svc)[0].noise_gate, None)  # unknown before any set
        svc.set_noise_gate(NODE, 2)
        self.wait_for(lambda: self.got["changed"])
        self.assertEqual(self.base.sent, [bytes.fromhex("020c0400141c02").ljust(64, b"\0")])
        self.assertEqual(self.got["changed"], [hs.HeadsetState(REF, None, None, noise_gate=2)])
        reloaded = ProfileStore(self.path)
        reloaded.load()
        self.assertEqual(reloaded.headset(KEY), {"noise_gate": 2})
        self.base.silent = True
        svc.set_noise_gate(NODE, 4)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"], [(NODE, "The base station did not confirm the change.")])
        self.assertEqual(svc.requested(NODE).noise_gate, 2)  # back to the confirmed value
        self.base.silent = False
        svc.set_noise_gate(NODE, 3)  # undocumented: refused before sending
        self.wait_for(lambda: len(self.got["problem"]) == 2)
        self.assertIn("does not send", self.got["problem"][1][1])
        self.assertEqual(self.noise_gates(), [2, 4])
        self.assertEqual(self.store.headset(KEY), {"noise_gate": 2})

    def test_a_base_on_a_new_node_after_replug_keeps_the_values_set_before(self):
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 4)
        self.wait_for(lambda: self.got["changed"])
        moved = HeadsetRef("Logitech A50 X", "/nonexistent/tuxgear-test-hidraw-2")
        self.find = lambda: [moved]
        svc.discover()
        self.wait_for(lambda: len(self.got["headsets"]) == 2)
        self.assertEqual(self.got["headsets"][-1], [hs.HeadsetState(moved, 4, None)])
        self.assertEqual(self.sidetones(), [4])

    def test_confirmed_values_are_stored_and_emitted_on_the_gui_thread(self):
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 3)
        self.wait_for(lambda: self.got["changed"])
        svc.set_brightness(NODE, 50)
        self.wait_for(lambda: len(self.got["changed"]) == 2)
        self.assertEqual(self.base.sent, [bytes.fromhex("020c0600091c01ff03").ljust(64, b"\0"),
                                          bytes.fromhex("020c04000f1c32").ljust(64, b"\0")])
        self.assertNotIn(threading.main_thread(), self.base.threads)
        self.assertEqual(set(self.gui), {threading.main_thread()})
        self.assertEqual(self.got["changed"], [hs.HeadsetState(REF, 3, None), hs.HeadsetState(REF, 3, 50)])
        self.assertEqual(self.got["problem"], [])
        reloaded = ProfileStore(self.path)
        reloaded.load()
        self.assertEqual(reloaded.headset(KEY), {"sidetone": 3, "brightness": 50})
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, 3, 50))

    def test_no_ack_is_a_problem_and_stores_nothing(self):
        self.store.set_headset_value(KEY, "brightness", 25)
        before = self.path.read_bytes()
        self.base.silent = True
        svc = self.service()
        self.discovered(svc)
        svc.set_brightness(NODE, 100)
        svc.set_sidetone(NODE, 4)
        self.wait_for(lambda: len(self.got["problem"]) == 2)
        self.assertEqual(self.got["problem"], [(NODE, "The base station did not confirm the change.")] * 2)
        self.assertEqual(self.got["changed"], [])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.headset(KEY), {"brightness": 25})
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, None, 25))  # back to the stored values

    def test_unreachable_base_and_refused_value_are_problems(self):
        self.base.error = OSError(19, "No such device")
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 1)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"],
                         [(NODE, "The base station is not reachable ([Errno 19] No such device).")])
        self.base.error = None
        svc.set_sidetone(NODE, 7)  # outside the allow list: refused before sending
        self.wait_for(lambda: len(self.got["problem"]) == 2)
        self.assertIn("does not send", self.got["problem"][1][1])
        self.assertEqual(self.sidetones(), [1])
        self.assertEqual(self.got["changed"], [])
        self.assertEqual(self.store.headset(KEY), {})
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, None, None))

    def test_an_unexpected_error_still_settles_the_click(self):
        self.base.error = ValueError("a bug")
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 2)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"], [(NODE, "The base station did not confirm the change.")])
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, None, None))  # not stuck on 2
        self.base.error = None
        svc.set_sidetone(NODE, 2)  # the same value again is sent, not taken for a no-op
        self.wait_for(lambda: self.got["changed"])
        self.assertEqual(self.sidetones(), [2, 2])

    def test_a_node_no_longer_found_as_a50x_gets_nothing(self):
        svc = self.service()
        self.discovered(svc)
        self.find = lambda: [HeadsetRef("Logitech A50 X", "/nonexistent/tuxgear-test-hidraw-2")]  # number reused
        svc.set_brightness(NODE, 50)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"],  # strerror follows the system locale, like a real OSError
                         [(NODE, f"The base station is not reachable ([Errno 19] {os.strerror(19)}).")])
        self.assertEqual(self.base.sent, [])
        self.assertEqual(self.store.headset(KEY), {})

    def test_the_service_imports_no_ui_module(self):
        import ast
        tree = ast.parse(Path(hs.__file__).read_text())
        imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse(imported & {"tuxgear.pages", "tuxgear.mouse_tabs", "tuxgear.window",
                                     "PyQt6.QtWidgets"})

    def test_a_value_equal_to_the_requested_one_sends_nothing(self):
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 3)
        svc.set_sidetone(NODE, 3)  # still pending: equal to the request
        self.wait_for(lambda: self.got["changed"])
        svc.set_sidetone(NODE, 3)  # confirmed: equal to the stored value
        svc.set_sidetone("/nonexistent/other", 3)  # never discovered: nothing to send to
        self.settle()
        self.assertEqual(self.sidetones(), [3])
        self.assertEqual(len(self.got["changed"]), 1)

    def test_requested_includes_values_not_confirmed_yet(self):
        self.base.gate = threading.Event()
        svc = self.service()
        self.discovered(svc)
        svc.set_brightness(NODE, 75)
        self.assertTrue(self.base.entered.wait(3))
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, None, 75))
        self.assertEqual(self.store.headset(KEY), {})
        self.base.gate.set()
        self.wait_for(lambda: self.got["changed"])
        self.assertEqual(self.store.headset(KEY), {"brightness": 75})
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, None, 75))

    def test_rapid_clicks_are_coalesced_to_the_last_value(self):
        self.base.gate = threading.Event()
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 1)
        self.assertTrue(self.base.entered.wait(3))
        for v in (2, 3, 4, 5, 6, 0, 1, 2, 5):  # 10 clicks in all
            svc.set_sidetone(NODE, v)
        self.base.gate.set()
        self.wait_for(lambda: self.store.headset(KEY) == {"sidetone": 5})
        self.settle()
        self.assertLessEqual(len(self.sidetones()), 2)
        self.assertEqual(self.sidetones()[-1], 5)
        self.assertEqual(self.got["changed"][-1], hs.HeadsetState(REF, 5, None))
        self.assertEqual(svc.requested(NODE), hs.HeadsetState(REF, 5, None))

    def test_settings_coalesce_separately(self):
        self.base.gate = threading.Event()
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 1)
        self.assertTrue(self.base.entered.wait(3))
        svc.set_brightness(NODE, 25)
        svc.set_sidetone(NODE, 2)
        self.base.gate.set()
        self.wait_for(lambda: self.store.headset(KEY) == {"sidetone": 2, "brightness": 25})
        self.assertEqual((self.sidetones(), self.brightnesses()), ([1, 2], [25]))

    def test_a_store_that_cannot_save_still_shows_the_confirmed_value_and_says_why(self):
        self.path.write_text("{bad")
        with self.assertRaises(ProfileStoreError):
            self.store.load()
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 3)
        self.wait_for(lambda: self.got["changed"] and self.got["problem"])
        self.assertEqual(self.got["changed"], [hs.HeadsetState(REF, 3, None)])  # the base has it now
        self.assertIn("Profiles cannot be read", self.got["problem"][0][1])  # the file is why nothing is saved
        self.assertEqual(self.path.read_text(), "{bad")

    def test_a_failed_save_does_not_bring_the_old_value_back_on_the_next_discovery(self):
        svc = self.service()
        self.discovered(svc)
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            svc.set_sidetone(NODE, 3)
            self.wait_for(lambda: self.got["changed"] and self.got["problem"])
        self.assertEqual(self.store.headset(KEY), {})  # rolled back
        svc.discover()
        self.wait_for(lambda: len(self.got["headsets"]) == 2)
        self.assertEqual(self.got["headsets"][-1], [hs.HeadsetState(REF, 3, None)])

    def test_stop_joins_all_threads(self):
        self.base.gate = threading.Event()
        svc = self.service()
        self.discovered(svc)
        svc.set_sidetone(NODE, 3)
        self.assertTrue(self.base.entered.wait(3))
        self.assertTrue(own_threads())
        self.base.gate.set()
        start = time.time()
        svc.stop()
        self.assertLess(time.time() - start, 2)
        self.assertEqual(own_threads(), [])
        svc.discover()  # ignored after stop: no new threads
        svc.set_brightness(NODE, 50)
        self.assertEqual(own_threads(), [])

    allowed = True

    def hc_service(self):
        self.hc = mock.Mock()
        self.refs = list(HC_REF)
        svc = hs.HeadsetService(self.store, find=lambda: list(self.refs), transport=self.base,
                                experimental=lambda: self.allowed, hc_write=self.hc)
        self.got = {"headsets": [], "changed": [], "problem": []}
        for name, items in self.got.items():
            getattr(svc, name).connect(lambda *a, items=items: items.append(a[0] if len(a) == 1 else a))
        self.addCleanup(svc.stop)
        return svc

    def node(self):
        return HC_REF[0].node

    def test_headsetcontrol_refs_keep_only_reported_settings(self):
        def refs(*caps):
            return hs.headsetcontrol_refs([HcHeadset("G535", 0x046D, 0x0A66, frozenset(caps), "ok", None)])
        (ref,) = refs(CAP_LIGHTS)
        self.assertEqual((ref.settings, ref.brightness_levels, ref.via), (("brightness",), (0, 100), "headsetcontrol"))
        self.assertEqual((ref.node, ref.key), ("headsetcontrol:046d:0a66", "046d:0a66"))
        self.assertEqual(refs(CAP_SIDETONE)[0].settings, ("sidetone",))
        self.assertEqual(refs(), [])

    def test_untested_headset_not_writable_and_write_refused(self):
        self.allowed = False
        svc = self.hc_service()
        (state,) = self.discovered(svc)
        self.assertFalse(state.writable)
        svc.set_brightness(self.node(), 100)
        self.settle()
        self.hc.assert_not_called()
        self.assertEqual(self.got["problem"], [(self.node(),
                         'Changing settings on this headset needs "Allow changes on untested devices".')])

    def test_write_refused_when_changes_were_switched_off_after_discovery(self):
        svc = self.hc_service()
        (state,) = self.discovered(svc)
        self.assertTrue(state.writable)
        self.allowed = False
        svc.set_brightness(self.node(), 100)
        self.settle()
        self.hc.assert_not_called()
        self.assertEqual(self.got["problem"], [(self.node(),
                         'Changing settings on this headset needs "Allow changes on untested devices".')])

    def test_sidetone_step_sent_as_headsetcontrol_level(self):
        svc = self.hc_service()
        self.discovered(svc)
        svc.set_sidetone(self.node(), 3)
        self.wait_for(lambda: self.got["changed"])
        self.hc.assert_called_once_with(0x046D, 0x0A66, "-s", 64)
        self.assertEqual(self.base.sent, [])  # never the hidraw path

    def test_lights_on_and_off(self):
        svc = self.hc_service()
        self.discovered(svc)
        for value, flag in ((100, 1), (0, 0)):
            svc.set_brightness(self.node(), value)
            self.wait_for(lambda: self.hc.call_args == mock.call(0x046D, 0x0A66, "-l", flag))
        self.wait_for(lambda: len(self.got["changed"]) == 2)

    def test_unconfirmed_write_snaps_back(self):
        svc = self.hc_service()
        self.hc.side_effect = NotConfirmed("-l")
        self.discovered(svc)
        svc.set_brightness(self.node(), 100)
        self.wait_for(lambda: self.got["problem"])
        self.assertEqual(self.got["problem"][0][1], "The headset did not confirm the change.")
        self.assertEqual(self.store.headset("046d:0a66"), {})
        self.assertIsNone(svc.requested(self.node()).brightness)

    def test_values_kept_per_headset_key(self):
        svc = self.hc_service()
        self.refs = [REF, *HC_REF]
        self.discovered(svc)
        svc.set_sidetone(self.node(), 3)
        self.wait_for(lambda: self.got["changed"])
        svc.set_sidetone(NODE, 5)
        self.wait_for(lambda: len(self.got["changed"]) == 2)
        self.assertEqual((self.store.headset("046d:0a66"), self.store.headset(KEY)),
                         ({"sidetone": 3}, {"sidetone": 5}))
