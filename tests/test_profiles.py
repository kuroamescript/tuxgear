import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tuxgear.profiles import HEADSET_VALUES, Analog, Profile, ProfileStore, ProfileStoreError
from tuxgear.sound_config import DEFAULT_EXCEPTIONS, PRESETS, SoundSettings, SurroundProfile

U = "unit1"
K = "046d:0b0b"
SOUND = SoundSettings((2.5, 2.5, 0.5, -0.5, -0.5, 1.0, -0.5, 0.0, -1.0, 1.5), -5.0, "Music",
                      (SurroundProfile("Dolby Atmos", "/hrir/surround.wav"), SurroundProfile("Sonic", "/hrir/second.wav")),
                      DEFAULT_EXCEPTIONS)


def prof(name="Game", stages=(800, 1600), active=0):
    return Profile(name, stages, active, 1000, 1, (Analog(10, 2, 1), Analog(20, 3, 0)))


class ProfileStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sub" / "profiles.json"

    def store(self):
        s = ProfileStore(self.path)
        s.load()
        return s

    def test_roundtrip_two_profiles_and_active(self):
        s = self.store()
        s.put(U, prof("A"))
        s.put(U, prof("B", (400,)))
        s.set_active(U, "B")
        s.auto_apply = False
        s.put(U, prof("A", (1200,)))  # replace by name
        r = self.store()
        self.assertEqual([p.name for p in r.profiles(U)], ["A", "B"])
        self.assertEqual(r.profiles(U)[0].dpi_stages, (1200,))
        self.assertEqual(r.active(U), prof("B", (400,)))
        self.assertFalse(r.auto_apply)

    def test_missing_file_is_empty_store(self):
        s = self.store()
        self.assertEqual(s.profiles(U), [])
        self.assertIsNone(s.active(U))
        self.assertTrue(s.auto_apply)
        self.assertFalse(s.broken)

    def test_corrupt_file_is_not_overwritten(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"{bad")
        s = ProfileStore(self.path)
        with self.assertRaises(ProfileStoreError):
            s.load()
        self.assertTrue(s.broken)
        with self.assertRaises(ProfileStoreError):
            s.put(U, prof())
        self.assertEqual(self.path.read_bytes(), b"{bad")

    def test_newer_version_is_refused(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"version": 2, "devices": {}}))
        s = ProfileStore(self.path)
        with self.assertRaises(ProfileStoreError):
            s.load()
        self.assertTrue(s.broken)

    def test_wrong_types_are_refused(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"version": 1, "devices": {U: {"profiles": [{"name": 3}]}}}))
        with self.assertRaises(ProfileStoreError):
            ProfileStore(self.path).load()

    def write_profile(self, **kw):
        d = {"name": "A", "dpi_stages": [800], "active_stage": 0, "rate_hz": 1000, "lod": 1,
             "analog": [[1, 2, 3]]}
        more = kw.pop("more", [])
        d.update(kw)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"version": 1, "devices": {U: {"profiles": [d, *more]}}}))

    def test_profiles_that_put_would_refuse_make_the_file_broken_and_keep_it(self):
        bad = [dict(dpi_stages=[]), dict(dpi_stages=[1] * 6), dict(active_stage=1), dict(active_stage=-1),
               dict(name="  "), dict(lod="1"), dict(analog=[[1, 2]]), dict(analog=[1]),
               dict(more=[{"name": " A ", "dpi_stages": [400], "active_stage": 0, "rate_hz": 1000, "lod": 1,
                           "analog": []}])]
        for kw in bad:
            with self.subTest(kw=kw):
                self.write_profile(**kw)
                raw = self.path.read_bytes()
                s = ProfileStore(self.path)
                with self.assertRaises(ProfileStoreError):
                    s.load()
                self.assertTrue(s.broken)
                with self.assertRaises(ProfileStoreError):
                    s.put(U, prof())
                self.assertEqual(self.path.read_bytes(), raw)

    def test_deeply_nested_json_is_a_broken_file_not_a_crash(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("[" * 100_000 + "]" * 100_000)
        s = ProfileStore(self.path)
        with self.assertRaises(ProfileStoreError):
            s.load()
        self.assertTrue(s.broken)

    def test_unreadable_file_is_broken(self):
        self.path.mkdir(parents=True)  # a directory: reading raises IsADirectoryError
        s = ProfileStore(self.path)
        with self.assertRaises(ProfileStoreError):
            s.load()
        self.assertTrue(s.broken)

    def test_failed_save_rolls_the_change_back(self):
        s = self.store()
        s.put(U, prof("A"))
        s.set_active(U, "A")
        for change in (lambda: s.put(U, prof("B")), lambda: s.rename(U, "A", "Z"), lambda: s.delete(U, "A"),
                       lambda: s.set_active(U, None)):
            with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ProfileStoreError):
                change()
            self.assertEqual(s.profiles(U), [prof("A")])
            self.assertEqual(s.active(U), prof("A"))

    def test_atomic_save_keeps_old_file_when_replace_fails(self):
        s = self.store()
        s.put(U, prof("A"))
        old = self.path.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("boom")):
            with self.assertRaises(ProfileStoreError):
                s.put(U, prof("B"))
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_put_validates_stage_count_and_unique_name(self):
        s = self.store()
        for bad in (prof(stages=()), prof(stages=(1,) * 6), prof(active=2), prof(name="  ")):
            with self.assertRaises(ValueError):
                s.put(U, bad)
        s.put(U, prof("A"))
        s.put(U, prof("B"))
        with self.assertRaises(ValueError):
            s.rename(U, "B", " A ")

    def test_duplicate_numbers_names(self):
        s = self.store()
        s.put(U, prof("A"))
        self.assertEqual(s.duplicate(U, "A").name, "A 2")
        self.assertEqual(s.duplicate(U, "A").name, "A 3")
        self.assertEqual([p.name for p in s.profiles(U)], ["A", "A 2", "A 3"])

    def test_delete_active_falls_back_to_mouse_profile(self):
        s = self.store()
        s.put(U, prof("A"))
        s.set_active(U, "A")
        s.delete(U, "A")
        self.assertIsNone(s.active(U))
        self.assertEqual(s.profiles(U), [])

    def test_rename_follows_active(self):
        s = self.store()
        s.put(U, prof("A"))
        s.set_active(U, "A")
        s.rename(U, "A", "Z")
        self.assertEqual(s.active(U).name, "Z")

    def test_snapshot_is_written_only_once(self):
        s = self.store()
        self.assertIsNone(s.snapshot(U))
        first = (Analog(1, 2, 3),)
        s.set_snapshot(U, first)
        s.set_snapshot(U, (Analog(9, 9, 9),))
        self.assertEqual(self.store().snapshot(U), first)

    def test_file_mode_is_0600(self):
        s = self.store()
        s.put(U, prof())
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_set_auto_apply_is_saved_and_rolled_back_when_saving_fails(self):
        s = self.store()
        s.set_auto_apply(False)
        self.assertFalse(self.store().auto_apply)
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ProfileStoreError):
            s.set_auto_apply(True)
        self.assertFalse(s.auto_apply)

    def test_language_round_trip(self):
        s = self.store()
        self.assertIsNone(s.language)
        s.set_language("en")
        self.assertEqual(self.store().language, "en")
        s.set_language(None)
        self.assertIsNone(self.store().language)

    def test_language_missing_or_unknown_is_system(self):
        self.path.parent.mkdir(parents=True)
        for text in ('{"version": 1}', '{"version": 1, "language": "fr"}', '{"version": 1, "language": 5}'):
            self.path.write_text(text)
            s = self.store()
            self.assertIsNone(s.language)
            self.assertFalse(s.broken)

    def test_set_language_rolled_back_when_saving_fails(self):
        s = self.store()
        s.set_language("de")
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ProfileStoreError):
            s.set_language("en")
        self.assertEqual(s.language, "de")

    # --- headset values ----------------------------------------------------------------------

    def test_headset_names_unchanged(self):
        self.assertEqual(set(HEADSET_VALUES), {"sidetone", "brightness", "noise_gate"})

    def test_headsetcontrol_values_round_trip(self):
        s = self.store()
        s.set_headset_value("046d:0a66", "sidetone", 3)
        s.set_headset_value("046d:0a66", "brightness", 100)
        self.assertEqual(self.store().headset("046d:0a66"), {"sidetone": 3, "brightness": 100})

    def test_headset_values_roundtrip_and_are_returned_as_a_copy(self):
        s = self.store()
        self.assertEqual(s.headset(K), {})
        s.set_headset_value(K, "sidetone", 3)
        s.set_headset_value(K, "brightness", 50)
        s.set_headset_value(K, "sidetone", 0)
        s.set_headset_value(K, "noise_gate", 4)
        s.headset(K)["sidetone"] = 6  # a copy: the store keeps its value
        self.assertEqual(self.store().headset(K), {"sidetone": 0, "brightness": 50, "noise_gate": 4})
        self.assertEqual(json.loads(self.path.read_text())["headsets"],
                         {K: {"sidetone": 0, "brightness": 50, "noise_gate": 4}})

    def test_file_without_headsets_loads_unchanged(self):
        self.write_profile()
        raw = self.path.read_bytes()
        s = ProfileStore(self.path)
        s.load()
        self.assertFalse(s.broken)
        self.assertEqual(s.headset(K), {})
        self.assertEqual([p.name for p in s.profiles(U)], ["A"])
        self.assertEqual(self.path.read_bytes(), raw)

    def test_invalid_headsets_make_the_file_broken_and_keep_it(self):
        bad = [[], "x", {K: []}, {K: 3}, {K: {"volume": 3}}, {K: {"sidetone": 7}}, {K: {"sidetone": -1}},
               {K: {"brightness": 101}}, {K: {"sidetone": "3"}}, {K: {"sidetone": True}}, {K: {"brightness": 1.0}},
               {K: {"brightness": None}}, {K: {"noise_gate": 3}}, {K: {"noise_gate": 5}}, {K: {"noise_gate": True}}]
        self.path.parent.mkdir(parents=True)
        for headsets in bad:
            with self.subTest(headsets=headsets):
                self.path.write_text(json.dumps({"version": 1, "devices": {}, "headsets": headsets}))
                raw = self.path.read_bytes()
                s = ProfileStore(self.path)
                with self.assertRaises(ProfileStoreError):
                    s.load()
                self.assertTrue(s.broken)
                with self.assertRaises(ProfileStoreError):
                    s.set_headset_value(K, "sidetone", 1)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_set_headset_value_refuses_what_load_would_refuse(self):
        s = self.store()
        s.set_headset_value(K, "brightness", 25)
        raw = self.path.read_bytes()
        for name, value in [("volume", 1), ("sidetone", 7), ("brightness", -1), ("brightness", "50"),
                            ("sidetone", True), ("noise_gate", 3), ("noise_gate", 5)]:
            with self.subTest(name=name, value=value), self.assertRaises((ValueError, TypeError)):
                s.set_headset_value(K, name, value)
        self.assertEqual(s.headset(K), {"brightness": 25})
        self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_headset_save_rolls_the_change_back(self):
        s = self.store()
        s.set_headset_value(K, "sidetone", 2)
        raw = self.path.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ProfileStoreError):
            s.set_headset_value(K, "sidetone", 5)
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ProfileStoreError):
            s.set_headset_value("046d:ffff", "brightness", 75)
        self.assertEqual(s.headset(K), {"sidetone": 2})
        self.assertEqual(s.headset("046d:ffff"), {})
        self.assertEqual(self.path.read_bytes(), raw)

    def test_store_problem_says_what_to_do(self):
        from tuxgear.profiles import store_problem
        with mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"}):
            self.assertEqual(store_problem("/p.json: broken.", unreadable=False),
                             "Profiles cannot be saved: /p.json: broken. TuxGear does not change this file. "
                             "Fix or remove it, then restart TuxGear.")
            self.assertEqual(store_problem("/p.json: bad JSON", unreadable=True),
                             "Profiles cannot be read: /p.json: bad JSON. TuxGear does not change this file. "
                             "Fix or remove it, then restart TuxGear.")

    def sound_json(self, **kw):
        d = {"gains": [0] * 10, "preamp": -3, "preset": "Neutral",
             "profiles": [{"name": "Dolby Atmos", "wav": "/hrir/surround.wav"}], "exceptions": ["discord"]}
        d.update(kw)
        return d

    def test_sound_roundtrips_and_other_changes_keep_it(self):
        s = self.store()
        self.assertIsNone(s.sound())
        s.set_sound(SOUND)
        s.set_headset_value(K, "sidetone", 2)
        r = self.store()
        self.assertEqual(r.sound(), SOUND)
        self.assertEqual(json.loads(self.path.read_text())["sound"]["preset"], "Music")
        self.path.write_text(json.dumps({"version": 1, "sound": self.sound_json()}))
        self.assertEqual(self.store().sound(), SoundSettings(
            PRESETS["Neutral"][0], -3.0, "Neutral", (SurroundProfile("Dolby Atmos", "/hrir/surround.wav"),), ("discord",)))

    def test_file_without_sound_loads_unchanged(self):
        self.write_profile()
        raw = self.path.read_bytes()
        s = ProfileStore(self.path)
        s.load()
        self.assertFalse(s.broken)
        self.assertIsNone(s.sound())
        self.assertEqual(self.path.read_bytes(), raw)
        s.set_auto_apply(False)
        self.assertNotIn("sound", json.loads(self.path.read_text()))  # nothing set: no key written

    def test_invalid_sound_makes_the_file_broken_and_keeps_it(self):
        profile = {"name": "A", "wav": "/a.wav"}
        bad = [[], "x", {}, self.sound_json(gains=[0] * 9), self.sound_json(gains=[0] * 11),
               self.sound_json(gains=[0] * 9 + [12.5]), self.sound_json(gains=[0] * 9 + ["1"]),
               self.sound_json(gains=[0] * 9 + [True]), self.sound_json(gains=[0] * 9 + [float("nan")]),
               self.sound_json(gains="0123456789"), self.sound_json(preamp=3.5), self.sound_json(preamp=-15.5),
               self.sound_json(preamp=None), self.sound_json(preset="Loudness"), self.sound_json(preset=3),
               self.sound_json(profiles=[{"name": "", "wav": "/a.wav"}]),
               self.sound_json(profiles=[{"name": "  ", "wav": "/a.wav"}]),
               self.sound_json(profiles=[profile, {"name": " A ", "wav": "/b.wav"}]),
               self.sound_json(profiles=[profile, {"name": "a", "wav": "/b.wav"}]),
               self.sound_json(profiles=[{"name": 3, "wav": "/a.wav"}]), self.sound_json(profiles=[{"name": "A"}]),
               self.sound_json(profiles=[{"name": "A", "wav": None}]), self.sound_json(profiles=["A"]),
               self.sound_json(profiles=[{"name": "\ud800", "wav": "/a.wav"}]),
               self.sound_json(profiles=[{"name": "A", "wav": "/\udcff.wav"}]),
               self.sound_json(profiles=[{"name": "x" * 33, "wav": "/a.wav"}]),
               self.sound_json(exceptions="discord"), self.sound_json(exceptions=[3]),
               self.sound_json(exceptions=[" "]), self.sound_json(exceptions=["\udc80"])]
        self.path.parent.mkdir(parents=True)
        for sound in bad:
            with self.subTest(sound=sound):
                self.path.write_text(json.dumps({"version": 1, "sound": sound}))
                raw = self.path.read_bytes()
                s = ProfileStore(self.path)
                with self.assertRaises(ProfileStoreError):
                    s.load()
                self.assertTrue(s.broken)
                with self.assertRaises(ProfileStoreError):
                    s.set_sound(SOUND)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_set_sound_refuses_what_load_would_refuse(self):
        from dataclasses import replace
        s = self.store()
        s.set_sound(SOUND)
        raw = self.path.read_bytes()
        atmos = SurroundProfile("Atmos", "/a.wav")
        for settings in [replace(SOUND, gains=SOUND.gains[:9]), replace(SOUND, gains=(13.0,) * 10),
                         replace(SOUND, preamp=4.0), replace(SOUND, preset="Loudness"),
                         replace(SOUND, profiles=(atmos, SurroundProfile("Atmos ", "/b.wav"))),
                         replace(SOUND, profiles=(atmos, SurroundProfile("ATMOS", "/b.wav"))),
                         replace(SOUND, profiles=(SurroundProfile(" ", "/a.wav"),)),
                         replace(SOUND, profiles=(SurroundProfile("Atmos", "/\udcff.wav"),)),
                         replace(SOUND, profiles=(SurroundProfile("x" * 33, "/a.wav"),)),
                         replace(SOUND, exceptions=("",))]:
            with self.subTest(settings=settings), self.assertRaises((ValueError, TypeError)):
                s.set_sound(settings)
        self.assertEqual(s.sound(), SOUND)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_sound_save_rolls_the_change_back(self):
        s = self.store()
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(ProfileStoreError):
            s.set_sound(SOUND)
        self.assertIsNone(s.sound())
