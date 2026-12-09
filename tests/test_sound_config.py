import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tuxgear import sound_config

from tuxgear.sound_config import (
    A50X, DEFAULT_EXCEPTIONS, EQ_NODE, FREQS, GAIN_RANGE, GAME_SINK, PREAMP_RANGE, PRESETS, SoundSettings,
    SurroundProfile, Target, conf_target, live_params, node_name, pick_target, render, wav_problem, write_conf,
)

# Facts of the surround filter graph, written down independently of the module.
MIX_ORDER = ("FL", "SL", "RL", "FC", "FR", "SR", "RR", "LFE")  # mixer inputs 1..8
HESUVI = {"FL": {"L": 0, "R": 1}, "SL": {"L": 2, "R": 3}, "RL": {"L": 4, "R": 5}, "FC": {"L": 6, "R": 13},
          "FR": {"R": 7, "L": 8}, "SR": {"R": 9, "L": 10}, "RR": {"R": 11, "L": 12}, "LFE": {"L": 6, "R": 13}}
MUSIC = ((2.5, 2.5, 0.5, -0.5, -0.5, 1, -0.5, 0, -1, 1.5), -5.0)
# KSDATAFORMAT_SUBTYPE_* GUID after its first two bytes (the format code)
GUID_TAIL = b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"


def wav(channels=14, tag=1, sub=None, junk=False) -> bytes:
    if sub is None:
        fmt = struct.pack("<HHIIHH", tag, channels, 48000, 48000 * channels * 4, channels * 4, 32)
    else:
        fmt = struct.pack("<HHIIHHHHI", 0xFFFE, channels, 48000, 48000 * channels * 4, channels * 4, 32,
                          22, 32, 0) + struct.pack("<H", sub) + GUID_TAIL
    body = b"LIST" + struct.pack("<I", 3) + b"abc\x00" if junk else b""  # odd size, padded
    body += b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", 8) + bytes(8)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def surround_graph(wav_path, gains, preamp):
    """Node and link lines of one surround sink."""
    pre = f"{10 ** (preamp / 20):.4f}"
    nodes = {f"{{ type = builtin label = copy name = copy{s} }}" for s in MIX_ORDER}
    links = set()
    for s in MIX_ORDER:
        for ear in "LR":
            nodes.add(f'{{ type = builtin label = convolver name = conv{s}_{ear} config = '
                      f'{{ filename = "{wav_path}" channel = {HESUVI[s][ear]} }} }}')
            links.add(f'{{ output = "copy{s}:Out" input = "conv{s}_{ear}:In" }}')
    for ear in "LR":
        nodes.add(f"{{ type = builtin label = mixer name = mix{ear} control = {{ "
                  + " ".join(f'"Gain {k}" = {pre}' for k in range(1, 9)) + " } }")
        links |= {f'{{ output = "conv{s}_{ear}:Out" input = "mix{ear}:In {k}" }}' for k, s in enumerate(MIX_ORDER, 1)}
        links |= eq_chain(nodes, ear, gains)
    return nodes, links


def eq_chain(nodes, ear, gains):
    links, prev = set(), f"mix{ear}:Out"
    for i, (freq, gain) in enumerate(zip((32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000), gains)):
        label = "bq_lowshelf" if i == 0 else "bq_highshelf" if i == 9 else "bq_peaking"
        q = 0.7 if i in (0, 9) else 1.41
        nodes.add(f'{{ type = builtin label = {label} name = eq{ear}{i} control = '
                  f'{{ "Freq" = {freq} "Q" = {q} "Gain" = {gain:.1f} }} }}')
        links.add(f'{{ output = "{prev}" input = "eq{ear}{i}:In" }}')
        prev = f"eq{ear}{i}:Out"
    return links


def modules(text):
    return text.split("{ name = libpipewire-module-filter-chain")[1:]


def graph(module):
    return (set(re.findall(r"^\s*(\{ type = builtin .*\})$", module, re.M)),
            set(re.findall(r"^\s*(\{ output = .*\})$", module, re.M)))


def module_for(text, node):
    found = [m for m in modules(text) if f'node.name      = "{node}"\n' in m]
    assert len(found) == 1, node
    return found[0]


class SoundConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def file(self, name, data=None):
        path = self.dir / name
        path.write_bytes(wav() if data is None else data)
        return str(path)

    def settings(self, *profiles, gains=MUSIC[0], preamp=MUSIC[1]):
        return SoundSettings(tuple(float(g) for g in gains), preamp, None, profiles, DEFAULT_EXCEPTIONS)

    def test_constants(self):
        self.assertEqual(FREQS, (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000))
        self.assertEqual((GAIN_RANGE, PREAMP_RANGE), ((-12.0, 12.0), (-15.0, 3.0)))
        self.assertEqual(list(PRESETS), ["Neutral", "Game", "Movie", "Music", "Voice", "Bass"])
        self.assertEqual(PRESETS["Music"], MUSIC)
        self.assertEqual(PRESETS["Bass"], ((6, 5, 3.5, 1.5, 0, 0, 0, 0, 0, 0), -7.0))
        for gains, preamp in PRESETS.values():
            self.assertEqual(len(gains), 10)
            self.assertTrue(all(GAIN_RANGE[0] <= g <= GAIN_RANGE[1] for g in gains))
            self.assertTrue(PREAMP_RANGE[0] <= preamp <= PREAMP_RANGE[1])
        self.assertEqual(DEFAULT_EXCEPTIONS, ("WEBRTC VoiceEngine", "discord"))

    def test_render_surround_graph(self):
        names = (("Room A", "a.wav"), ("Room B: wide", "b.wav"), ("Room C", "c.wav"))
        profiles = tuple(SurroundProfile(n, self.file(f)) for n, f in names)
        text = render(self.settings(*profiles))
        self.assertEqual(len(modules(text)), 4)
        for p in profiles:
            m = module_for(text, node_name(p))
            self.assertEqual(graph(m), surround_graph(p.wav, *MUSIC))
            self.assertIn(f'node.description = "A50 X Game – {p.name}"', m)
            self.assertIn('inputs  = [ "copyFL:In" "copyFR:In" "copyFC:In" "copyLFE:In" "copyRL:In" "copyRR:In" '
                          '"copySL:In" "copySR:In" ]', m)
            self.assertIn('outputs = [ "eqL9:Out" "eqR9:Out" ]', m)
            self.assertIn("audio.position = [ FL FR FC LFE RL RR SL SR ]", m)
            self.assertIn(f'node.name      = "{node_name(p)}.output"', m)
            self.assertIn(f'target.object  = "{GAME_SINK}"', m)
        # literal lines of a surround module
        nodes, _ = graph(module_for(text, node_name(profiles[0])))
        self.assertIn('{ type = builtin label = bq_lowshelf name = eqL0 control = { "Freq" = 32 "Q" = 0.7 '
                      '"Gain" = 2.5 } }', nodes)
        self.assertIn(f'{{ type = builtin label = convolver name = convFR_L config = {{ filename = '
                      f'"{profiles[0].wav}" channel = 8 }} }}', nodes)
        self.assertIn('{ type = builtin label = mixer name = mixR control = { "Gain 1" = 0.5623 "Gain 2" = 0.5623 '
                      '"Gain 3" = 0.5623 "Gain 4" = 0.5623 "Gain 5" = 0.5623 "Gain 6" = 0.5623 "Gain 7" = 0.5623 '
                      '"Gain 8" = 0.5623 } }', nodes)

    def test_eq_only_module(self):
        text = render(self.settings())
        self.assertEqual(len(modules(text)), 1)
        m = module_for(text, EQ_NODE)
        nodes, links = graph(m)
        pre = " ".join(f'"Gain {k}" = 0.5623' for k in range(1, 9))
        want = {"{ type = builtin label = copy name = copyFL }", "{ type = builtin label = copy name = copyFR }",
                f"{{ type = builtin label = mixer name = mixL control = {{ {pre} }} }}",
                f"{{ type = builtin label = mixer name = mixR control = {{ {pre} }} }}"}
        want_links = {'{ output = "copyFL:Out" input = "mixL:In 1" }', '{ output = "copyFR:Out" input = "mixR:In 1" }'}
        for ear in "LR":
            want_links |= eq_chain(want, ear, MUSIC[0])
        self.assertEqual((nodes, links), (want, want_links))
        self.assertIn('inputs  = [ "copyFL:In" "copyFR:In" ]', m)
        self.assertIn('outputs = [ "eqL9:Out" "eqR9:Out" ]', m)
        self.assertIn("audio.channels = 2\n", m)
        self.assertIn(f'node.name      = "{EQ_NODE}.output"', m)
        self.assertIn(f'target.object  = "{GAME_SINK}"', m)
        self.assertTrue(text.startswith("#"))
        self.assertIn("context.modules = [\n", text)
        self.assertTrue(text.endswith("]\n"))

    def test_invalid_or_missing_wav_is_omitted(self):
        good = SurroundProfile("Good", self.file("good.wav"))
        stereo = SurroundProfile("Stereo", self.file("stereo.wav", wav(channels=2)))
        gone = SurroundProfile("Gone", str(self.dir / "gone.wav"))
        text = render(self.settings(good, stereo, gone))
        self.assertEqual(len(modules(text)), 2)
        module_for(text, node_name(good))
        module_for(text, EQ_NODE)
        self.assertNotIn("stereo.wav", text)
        self.assertNotIn("gone.wav", text)

    def test_names_and_paths_are_escaped(self):
        sub = self.dir / 'odd "dir"'
        sub.mkdir()
        p = SurroundProfile('Say "hi" \\ now', self.file('odd "dir"/x.wav'))
        text = render(self.settings(p))
        m = module_for(text, node_name(p))
        self.assertIn("node.description = " + json.dumps("A50 X Game – " + p.name, ensure_ascii=False), m)
        self.assertIn("filename = " + json.dumps(p.wav) + " channel = 0", m)
        self.assertNotIn('"hi"', text)

    def test_wrong_gain_count_fails_loudly(self):
        for gains in ((0.0,) * 9, (0.0,) * 11):
            with self.assertRaises(ValueError):
                render(self.settings(gains=gains))

    def test_node_names_are_unique_and_safe(self):
        names = ["Dolby Atmos", "dolby atmos", "Dolby-Atmos", "Dolby  Atmos!", "マリン", "!!!", "DTS Headphone:X"]
        nodes = [node_name(SurroundProfile(n, "/x.wav")) for n in names]
        self.assertEqual(len(set(nodes)), len(names))
        for n in nodes:
            self.assertRegex(n, r"^tuxgear-surround-[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertTrue(nodes[0].startswith("tuxgear-surround-dolby-atmos-"))
        self.assertEqual(node_name(SurroundProfile("Dolby Atmos", "/other.wav")), nodes[0])
        self.assertNotIn(EQ_NODE, nodes)

    def test_wav_header_is_read_once_per_mtime(self):
        path = self.file("pcm.wav")
        with mock.patch("tuxgear.sound_config._wav_format", wraps=sound_config._wav_format) as read:
            for _ in range(3):
                self.assertIsNone(wav_problem(path))
            self.assertEqual(read.call_count, 1)
            os.utime(path, ns=(1, 1))  # a changed file is read again
            wav_problem(path)
            self.assertEqual(read.call_count, 2)

    def test_wav_problem(self):
        self.assertIsNone(wav_problem(self.file("pcm.wav")))
        self.assertIsNone(wav_problem(self.file("float.wav", wav(tag=3))))
        self.assertIsNone(wav_problem(self.file("ext.wav", wav(sub=3, junk=True))))
        self.assertIsNone(wav_problem(self.file("extpcm.wav", wav(sub=1))))
        with mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"}):
            self.assertEqual(wav_problem(self.file("text.wav", b"hello, this is not a wav file")),
                             "The file is not a WAV file.")
            self.assertEqual(wav_problem(self.file("nofmt.wav", b"RIFF\x04\x00\x00\x00WAVE")),
                             "The file is not a WAV file.")
            self.assertEqual(wav_problem(self.file("stereo.wav", wav(channels=2))),
                             "The WAV file has 2 channels. A HeSuVi file has 14.")
            self.assertEqual(wav_problem(self.file("float2.wav", wav(channels=2, sub=3))),
                             "The WAV file has 2 channels. A HeSuVi file has 14.")
            for name, data in (("adpcm.wav", wav(tag=2)), ("extadpcm.wav", wav(sub=2))):
                self.assertEqual(wav_problem(self.file(name, data)),
                                 "The WAV file has an unsupported format (only PCM or float).")
            os.mkfifo(self.dir / "fifo.wav")  # open() would block forever on it
            for path in (str(self.dir / "missing.wav"), str(self.dir), str(self.dir / "fifo.wav")):
                self.assertEqual(wav_problem(path), "The WAV file is missing or cannot be read.")
        with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8"}):
            self.assertEqual(wav_problem(self.file("stereo.wav", wav(channels=2))),
                             "Die WAV-Datei hat 2 Kanäle. Eine HeSuVi-Datei hat 14.")

    def test_a_huge_fmt_size_is_not_read_whole(self):
        data = bytearray(wav())
        data[16:20] = struct.pack("<I", 0xFFFFFFF0)  # the fmt chunk claims almost 4 GiB
        sizes = []

        class Reads(io.BytesIO):
            def read(self, n=-1):
                sizes.append(n)
                return super().read(n)
        with mock.patch("tuxgear.sound_config.open", create=True, side_effect=lambda *_: Reads(bytes(data))):
            self.assertEqual(sound_config._wav_format("huge.wav"), (1, 14))
        self.assertLessEqual(max(sizes), 40)

    def test_live_params(self):
        s = self.settings(gains=(0, 0, 0, -0.5, 0, 0, 0, 0, 0, 12), preamp=0.0)
        ear = '"eq{e}0:Gain" 0.0 "eq{e}1:Gain" 0.0 "eq{e}2:Gain" 0.0 "eq{e}3:Gain" -0.5 "eq{e}4:Gain" 0.0 ' \
              '"eq{e}5:Gain" 0.0 "eq{e}6:Gain" 0.0 "eq{e}7:Gain" 0.0 "eq{e}8:Gain" 0.0 "eq{e}9:Gain" 12.0 ' \
              '"mix{e}:Gain 1" 1.0000 "mix{e}:Gain 2" 1.0000 "mix{e}:Gain 3" 1.0000 "mix{e}:Gain 4" 1.0000 ' \
              '"mix{e}:Gain 5" 1.0000 "mix{e}:Gain 6" 1.0000 "mix{e}:Gain 7" 1.0000 "mix{e}:Gain 8" 1.0000'
        self.assertEqual(live_params(s), "{ params = [ " + ear.format(e="L") + " " + ear.format(e="R") + " ] }")
        self.assertIn('"mixL:Gain 1" 0.5623', live_params(self.settings()))

    def test_paths_follow_xdg_config_home_like_pipewire(self):
        # a fresh interpreter: CONF_PATH is set at import time
        code = ("from tuxgear.profiles import default_path; from tuxgear.sound_config import CONF_PATH; "
                "print(CONF_PATH); print(default_path())")
        home = self.dir / "home"
        for xdg, base in ((str(self.dir / "cfg"), self.dir / "cfg"), ("", home / ".config"), (None, home / ".config")):
            env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
            env.update(HOME=str(home), PYTHONPATH=str(Path(sound_config.__file__).parents[1]))
            if xdg is not None:
                env["XDG_CONFIG_HOME"] = xdg
            out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
            want = [str(base / "pipewire" / "pipewire.conf.d" / "61-tuxgear-sound.conf"),
                    str(base / "tuxgear" / "profiles.json")]
            self.assertEqual(out.stdout.splitlines(), want, xdg)

    def test_write_conf_is_atomic(self):
        path = self.dir / "conf.d" / "61-tuxgear-sound.conf"
        s = self.settings()
        write_conf(s, path=path)
        self.assertEqual(path.read_text(), render(s))
        before = path.read_text()
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            write_conf(self.settings(gains=PRESETS["Bass"][0]), path=path)
        self.assertEqual(path.read_text(), before)
        self.assertEqual(os.listdir(path.parent), [path.name])


G535_SINK = "alsa_output.usb-Logitech_G535-00.analog-stereo"
G535 = Target(G535_SINK, "G535", 0x046D, 0x0A87)


def sink(name, vendor="0x046d", product="0x0a87", bus="usb", description="G535"):
    return {"index": 1, "name": name, "properties": {
        "device.vendor.id": vendor, "device.product.id": product, "device.bus": bus, "device.description": description}}


class TargetTest(unittest.TestCase):
    def test_pick_target_prefers_a50x_game_sink(self):
        sinks = [sink(G535_SINK), sink(GAME_SINK, product="0x0b0b", description="A50 X"),
                 sink("alsa_output.usb-Logitech_A50_X-00.stereo-chat", product="0x0b0b", description="A50 X")]
        self.assertEqual(pick_target(sinks), A50X)

    def test_pick_target_a50x_without_the_game_split_uses_its_plain_sink(self):
        plain = "alsa_output.usb-Logitech_A50_X-00.analog-stereo"
        sinks = [sink(G535_SINK), sink(plain, product="0x0b0b", description="A50 X")]
        self.assertEqual(pick_target(sinks), Target(plain, "A50 X", 0x046D, 0x0B0B))

    def test_pick_target_first_logitech_usb_sink_by_name(self):
        sinks = [sink("alsa_output.usb-Logitech_Z-00.analog-stereo", description="Z"),
                 sink("alsa_output.pci-0000_00_1f.3.analog-stereo", vendor="0x8086", bus="pci"),
                 sink("bluez_output.AA", bus="bluetooth"), sink(G535_SINK)]
        self.assertEqual(pick_target(sinks), G535)

    def test_pick_target_label_falls_back_to_the_sink_name(self):
        sinks = [{"name": G535_SINK, "properties": {"device.vendor.id": "0x046d", "device.product.id": "0x0a87",
                                                     "device.bus": "usb"}}]
        self.assertEqual(pick_target(sinks).label, G535_SINK)

    def test_pick_target_none_without_logitech_usb_sink(self):
        sinks = [sink("a", vendor="0x1234"), {"name": EQ_NODE, "properties": {}}, sink("b", product="zz"),
                 sink("alsa_output.usb-Logitech_A50_X-00.stereo-chat", product="0x0b0b"), {"name": "c"},
                 {"properties": None}, "odd"]
        self.assertIsNone(pick_target(sinks))

    @mock.patch.dict(os.environ, {"LC_ALL": "en_US.UTF-8"})
    def test_render_plays_into_target(self):
        text = render(SoundSettings(*PRESETS["Music"], "Music", (SurroundProfile("Dolby Atmos", self.wav()),), ()), G535)
        self.assertEqual(text.count(f'target.object  = "{G535_SINK}"'), 2)
        self.assertEqual(text.count("target.object"), 2)
        self.assertIn('node.description = "G535 – Dolby Atmos"', text)
        self.assertIn('node.description = "G535 – EQ only"', text)
        self.assertNotIn("A50 X", text)

    def wav(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "a.wav"
        path.write_bytes(wav())
        return str(path)

    def test_render_quotes_description(self):
        text = render(SoundSettings(*PRESETS["Music"], "Music", (SurroundProfile("Atmos", self.wav()),), ()),
                      Target(G535_SINK, 'G"535 }', 0x046D, 0x0A87))
        self.assertEqual(text.count("libpipewire-module-filter-chain"), 2)
        self.assertIn('node.description = "G\\"535 } – Atmos"', text)
        self.assertNotIn('G"535', text)

    def test_conf_target_reads_written_sink(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.conf"
            self.assertIsNone(conf_target(path))
            write_conf(SoundSettings(*PRESETS["Music"], "Music", (), ()), G535, path)
            self.assertEqual(conf_target(path), G535_SINK)
            path.write_text("context.modules = [ ]\n")
            self.assertIsNone(conf_target(path))

    def test_conf_target_survives_a_hand_edited_conf(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.conf"
            for raw in (b'target.object = "a\\qb"', b'target.object = "\xff"'):
                path.write_bytes(raw)
                self.assertIsNone(conf_target(path), raw)


if __name__ == "__main__":
    unittest.main()
