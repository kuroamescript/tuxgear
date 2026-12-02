"""PipeWire sound config for the A50 X Game channel: 10-band equalizer, surround profiles, EQ-only sink.

Everything lands in one drop-in file with one filter-chain sink per surround profile and one stereo
EQ-only sink, all playing into the A50 X Game sink. A surround sink convolves each of its 7.1 channels with the
left-ear and right-ear impulse responses of the profile's HeSuVi WAV, mixes them per ear with the preamp as gain
and runs each ear through the ten equalizer biquads; the EQ-only sink runs its two channels through the same mixer
and biquads. The HeSuVi channel map (which of the 14 WAV channels holds the impulse response for which speaker and
ear) is a public fact of the HeSuVi format.
"""

import hashlib
import json
import math
import os
import re
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tuxgear.i18n import tr

FREQS = (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
GAIN_RANGE = (-12.0, 12.0)
PREAMP_RANGE = (-15.0, 3.0)
STEP = 0.5
_PRESET_VALUES = {  # gains 32 Hz … 16 kHz, preamp
    "Neutral": ((0, 0, 0, 0, 0, 0, 0, 0, 0, 0), -3.0),
    "Game": ((-1, -1, -2, -2, -1, 0, 2, 3.5, 2.5, 1), -4.0),
    "Movie": ((3, 2.5, 1, 0, -0.5, 0.5, 1.5, 1.5, 1, 1), -4.5),
    "Music": ((2.5, 2.5, 0.5, -0.5, -0.5, 1, -0.5, 0, -1, 1.5), -5.0),
    "Voice": ((-3, -2.5, -1.5, 0, 1, 2.5, 3, 2, 0, -1), -4.5),
    "Bass": ((6, 5, 3.5, 1.5, 0, 0, 0, 0, 0, 0), -7.0),
}
PRESETS: dict[str, tuple[tuple[float, ...], float]] = {
    name: (tuple(float(g) for g in gains), preamp) for name, (gains, preamp) in _PRESET_VALUES.items()}
DEFAULT_EXCEPTIONS = ("WEBRTC VoiceEngine", "discord")
NAME_MAX = 32  # characters of a surround profile name: it is a button text in the Audio tab

GAME_SINK = "alsa_output.usb-Logitech_A50_X-00.stereo-game"  # shortcut: A50 X Game channel only, add a sink choice for other headsets
EQ_NODE = "tuxgear-eq"
# PipeWire reads $XDG_CONFIG_HOME/pipewire, else ~/.config/pipewire; profiles.default_path uses the same base
_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
CONF_PATH = _CONFIG / "pipewire" / "pipewire.conf.d" / "61-tuxgear-sound.conf"

_POSITIONS = ("FL", "FR", "FC", "LFE", "RL", "RR", "SL", "SR")  # sink channel order
_SOURCES = ("FL", "SL", "RL", "FC", "FR", "SR", "RR", "LFE")  # mixer inputs 1..8
# HeSuVi WAV channel per source as (left ear, right ear); LFE uses the center's responses
_HESUVI = {"FL": (0, 1), "SL": (2, 3), "RL": (4, 5), "FC": (6, 13), "FR": (8, 7), "SR": (10, 9), "RR": (12, 11),
           "LFE": (6, 13)}
_PCM, _FLOAT, _EXTENSIBLE = 1, 3, 0xFFFE


@dataclass(frozen=True)
class SurroundProfile:
    name: str
    wav: str


@dataclass(frozen=True)
class SoundSettings:
    gains: tuple[float, ...]
    preamp: float
    preset: str | None  # None = custom
    profiles: tuple[SurroundProfile, ...]
    exceptions: tuple[str, ...]


def node_name(profile: SurroundProfile) -> str:
    """Stable sink name; the hash keeps names apart whose slugs collide ("Atmos" and "atmos!")."""
    slug = re.sub(r"[^a-z0-9]+", "-", profile.name.lower()).strip("-")
    digest = hashlib.sha1(profile.name.encode()).hexdigest()[:6]
    return "-".join(p for p in ("tuxgear-surround", slug, digest) if p)


def _wav_format(path: str) -> tuple[int, int] | None:
    """(format code, channels) from the fmt chunk, or None when the file is not RIFF/WAVE."""
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return None
        while len(chunk := f.read(8)) == 8:
            size = int.from_bytes(chunk[4:], "little")
            if chunk[:4] != b"fmt ":
                f.seek(size + (size & 1), os.SEEK_CUR)  # chunks are padded to an even size
                continue
            fmt = f.read(min(size, 40))  # 40 is the largest fmt chunk; a bogus size must not read gigabytes
            if len(fmt) < 16:
                return None
            code, channels = struct.unpack_from("<HH", fmt)
            if code == _EXTENSIBLE and len(fmt) >= 26:
                code = struct.unpack_from("<H", fmt, 24)[0]  # first bytes of the SubFormat GUID
            return code, channels
    return None


_formats: dict[str, tuple] = {}  # path -> ((mtime_ns, size), _wav_format result): the state ticks often


def wav_problem(path: str) -> str | None:
    """Why the file cannot be a HeSuVi impulse response (translated), or None when it can."""
    if not os.path.isfile(path):  # also keeps open() from blocking on a FIFO
        return tr("The WAV file is missing or cannot be read.")
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
        if (hit := _formats.get(path)) is None or hit[0] != key:
            hit = _formats[path] = (key, _wav_format(path))
        fmt = hit[1]
    except OSError:
        return tr("The WAV file is missing or cannot be read.")
    if fmt is None:
        return tr("The file is not a WAV file.")
    if fmt[0] not in (_PCM, _FLOAT):
        return tr("The WAV file has an unsupported format (only PCM or float).")
    if fmt[1] != 14:
        return tr("The WAV file has {n} channels. A HeSuVi file has 14.").format(n=fmt[1])
    return None


def _linear(db: float) -> str:
    return f"{10 ** (db / 20):.4f}"


def _string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)  # JSON escapes are valid SPA-JSON


def _ear(ear: str, settings: SoundSettings, inputs: list[str]) -> tuple[list[str], list[str]]:
    """Mixer (preamp on every input) and the 10 biquads for one ear; inputs feed mixer In 1, 2, …"""
    pre = _linear(settings.preamp)
    gains = " ".join(f'"Gain {k}" = {pre}' for k in range(1, 9))
    nodes = [f"{{ type = builtin label = mixer name = mix{ear} control = {{ {gains} }} }}"]
    links = [f'{{ output = "{out}" input = "mix{ear}:In {k}" }}' for k, out in enumerate(inputs, 1)]
    prev = f"mix{ear}:Out"
    for i, (freq, gain) in enumerate(zip(FREQS, settings.gains, strict=True)):
        label, q = ("bq_lowshelf", 0.7) if i == 0 else ("bq_highshelf", 0.7) if i == 9 else ("bq_peaking", 1.41)
        nodes.append(f'{{ type = builtin label = {label} name = eq{ear}{i} control = '
                     f'{{ "Freq" = {freq} "Q" = {q} "Gain" = {gain:.1f} }} }}')
        links.append(f'{{ output = "{prev}" input = "eq{ear}{i}:In" }}')
        prev = f"eq{ear}{i}:Out"
    return nodes, links


def _module(node: str, description: str, positions: tuple[str, ...], nodes: list[str], links: list[str]) -> str:
    sep = "\n" + " " * 20
    desc = _string(description)
    inputs = " ".join(f'"copy{p}:In"' for p in positions)
    channels = " ".join(positions)
    return f"""    {{ name = libpipewire-module-filter-chain
        flags = [ nofail ]
        args = {{
            node.description = {desc}
            media.name       = {desc}
            filter.graph = {{
                nodes = [
                    {sep.join(nodes)}
                ]
                links = [
                    {sep.join(links)}
                ]
                inputs  = [ {inputs} ]
                outputs = [ "eqL9:Out" "eqR9:Out" ]
            }}
            capture.props = {{
                node.name      = "{node}"
                media.class    = Audio/Sink
                audio.channels = {len(positions)}
                audio.position = [ {channels} ]
            }}
            playback.props = {{
                node.name      = "{node}.output"
                node.passive   = true
                audio.channels = 2
                audio.position = [ FL FR ]
                target.object  = "{GAME_SINK}"
                stream.dont-remix = true
            }}
        }}
    }}"""


def _surround(profile: SurroundProfile, settings: SoundSettings) -> str:
    wav = _string(profile.wav)
    nodes = [f"{{ type = builtin label = copy name = copy{p} }}" for p in _POSITIONS]
    links = []
    for src in _SOURCES:
        for ear, channel in zip("LR", _HESUVI[src]):
            nodes.append(f"{{ type = builtin label = convolver name = conv{src}_{ear} config = "
                         f"{{ filename = {wav} channel = {channel} }} }}")
            links.append(f'{{ output = "copy{src}:Out" input = "conv{src}_{ear}:In" }}')
    for ear in "LR":
        n, l = _ear(ear, settings, [f"conv{src}_{ear}:Out" for src in _SOURCES])
        nodes += n
        links += l
    return _module(node_name(profile), f"A50 X Game – {profile.name}", _POSITIONS, nodes, links)


def _eq_only(settings: SoundSettings) -> str:
    nodes = ["{ type = builtin label = copy name = copyFL }", "{ type = builtin label = copy name = copyFR }"]
    links = []
    for ear, src in (("L", "FL"), ("R", "FR")):
        n, l = _ear(ear, settings, [f"copy{src}:Out"])
        nodes += n
        links += l
    return _module(EQ_NODE, "A50 X Game – " + tr("EQ only"), ("FL", "FR"), nodes, links)


def render(settings: SoundSettings) -> str:
    """The conf text; profiles whose WAV is missing or invalid are left out."""
    modules = [_surround(p, settings) for p in settings.profiles if wav_problem(p.wav) is None]
    modules.append(_eq_only(settings))
    return ("# Written by TuxGear from its sound settings. Changes here are overwritten.\n"
            "context.modules = [\n" + "\n".join(modules) + "\n]\n")


def write_conf(settings: SoundSettings, path: Path = CONF_PATH) -> None:
    """Write the conf atomically (temp file + os.replace); raises OSError and keeps the old file."""
    path = Path(path)
    text = render(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tuxgear-sound-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def live_params(settings: SoundSettings) -> str:
    """The Props value for `pw-cli set-param <node> Props` on any TuxGear filter sink."""
    pre = _linear(settings.preamp)
    parts = []
    for ear in "LR":
        parts += [f'"eq{ear}{i}:Gain" {g:.1f}' for i, g in enumerate(settings.gains)]
        parts += [f'"mix{ear}:Gain {k}" {pre}' for k in range(1, 9)]
    return "{ params = [ " + " ".join(parts) + " ] }"


def clamped(value, bounds: tuple[float, float]) -> float:
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"not a finite number: {value!r}")
    return min(max(v, bounds[0]), bounds[1])
