"""Mouse profiles, the last headset values TuxGear set and the sound settings, stored as JSON in the user's
config directory."""

import copy
import json
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from tuxgear.controls.astro_a50x import BRIGHTNESS, NOISE_GATE, SIDETONE, WRITE_ALLOWED
from tuxgear.i18n import tr
from tuxgear.sound_config import FREQS, GAIN_RANGE, NAME_MAX, PREAMP_RANGE, PRESETS, SoundSettings, SurroundProfile

MAX_STAGES = 5
MOUSE_PROFILE = None  # the mouse's own onboard profile; never stored as a Profile
VERSION = 1
HEADSET_VALUES = {"sidetone": WRITE_ALLOWED[SIDETONE], "brightness": WRITE_ALLOWED[BRIGHTNESS],
                  "noise_gate": WRITE_ALLOWED[NOISE_GATE]}


@dataclass(frozen=True)
class Analog:
    actuation: int
    rapid_trigger: int
    haptics: int


@dataclass(frozen=True)
class Profile:
    name: str
    dpi_stages: tuple[int, ...]
    active_stage: int
    rate_hz: int
    lod: int  # 0 low, 1 medium, 2 high
    analog: tuple[Analog, ...]  # index = button index


class ProfileStoreError(Exception):
    pass


def store_problem(error: str, *, unreadable: bool) -> str:
    """A ProfileStoreError's text (path and cause) with what it means and what to do. unreadable: the store's
    `broken`, set when the file failed to load; every later save is refused for that same reason."""
    if unreadable:
        lead = tr("Profiles cannot be read: {error}. TuxGear does not change this file. Fix or remove it, then "
                  "restart TuxGear.")
    else:
        lead = tr("Profiles cannot be saved: {error}. TuxGear does not change this file. Fix or remove it, then "
                  "restart TuxGear.")
    return lead.format(error=error.rstrip("."))


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "tuxgear" / "profiles.json"


def _int(v) -> int:
    if type(v) is not int:
        raise TypeError(f"expected int, got {v!r}")
    return v


def _analog(v) -> Analog:
    a, r, h = v
    return Analog(_int(a), _int(r), _int(h))


def _profile(d: dict) -> Profile:
    if not isinstance(d["name"], str):
        raise TypeError("name must be a string")
    return Profile(d["name"], tuple(_int(x) for x in d["dpi_stages"]), _int(d["active_stage"]),
                   _int(d["rate_hz"]), _int(d["lod"]), tuple(_analog(a) for a in d["analog"]))


def _headset_value(name: str, value) -> int:
    if name not in HEADSET_VALUES:
        raise ValueError(f"unknown headset setting {name!r}")
    if _int(value) not in HEADSET_VALUES[name]:
        raise ValueError(f"headset {name} {value} out of range")
    return value


def _list(v) -> list:
    if not isinstance(v, list):
        raise TypeError(f"expected a list, got {v!r}")
    return v


def _text(v) -> str:
    """A non-empty string that can be written as UTF-8 (no lone surrogates, e.g. from undecodable file names)."""
    if not isinstance(v, str):
        raise TypeError(f"expected a string, got {v!r}")
    if not v.strip():
        raise ValueError("text must not be empty")
    v.encode("utf-8")  # UnicodeEncodeError is a ValueError
    return v


def _db(v, bounds: tuple[float, float]) -> float:
    if type(v) not in (int, float):
        raise TypeError(f"expected a number, got {v!r}")
    if not bounds[0] <= v <= bounds[1]:  # also refuses NaN
        raise ValueError(f"{v} dB out of range")
    return float(v)


def _parse_sound(d: dict) -> SoundSettings:
    gains = tuple(_db(g, GAIN_RANGE) for g in _list(d["gains"]))
    if len(gains) != len(FREQS):
        raise ValueError(f"need {len(FREQS)} gains")
    preset = d["preset"]
    if preset is not None and preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}")
    profiles = tuple(SurroundProfile(_text(p["name"]), _text(p["wav"])) for p in _list(d["profiles"]))
    if len({p.name.strip().casefold() for p in profiles}) != len(profiles):
        raise ValueError("duplicate surround profile name")
    if any(len(p.name) > NAME_MAX for p in profiles):
        raise ValueError(f"surround profile name longer than {NAME_MAX} characters")
    return SoundSettings(gains, _db(d["preamp"], PREAMP_RANGE), preset, profiles,
                         tuple(_text(x) for x in _list(d["exceptions"])))


def _sound_json(s: SoundSettings) -> dict:
    return {"gains": list(s.gains), "preamp": s.preamp, "preset": s.preset,
            "profiles": [{"name": p.name, "wav": p.wav} for p in s.profiles], "exceptions": list(s.exceptions)}


def _check(p: Profile) -> None:
    """The rules every stored profile follows; raises ValueError."""
    if not p.name.strip():
        raise ValueError("profile name must not be empty")
    if not 1 <= len(p.dpi_stages) <= MAX_STAGES:
        raise ValueError(f"need 1..{MAX_STAGES} DPI stages")
    if not 0 <= p.active_stage < len(p.dpi_stages):
        raise ValueError("active_stage out of range")


def _profile_json(p: Profile) -> dict:
    return {"name": p.name, "dpi_stages": list(p.dpi_stages), "active_stage": p.active_stage,
            "rate_hz": p.rate_hz, "lod": p.lod,
            "analog": [[a.actuation, a.rapid_trigger, a.haptics] for a in p.analog]}


class ProfileStore:
    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else default_path()
        self.broken = False
        self.auto_apply = True
        self.language: str | None = None  # "de", "en" or None for the system language
        self._devices: dict[str, dict] = {}
        self._headsets: dict[str, dict[str, int]] = {}  # device key -> setting -> last value set
        self._sound: SoundSettings | None = None

    def load(self) -> None:
        self._devices, self._headsets, self._sound, self.auto_apply, self.broken = {}, {}, None, True, False
        self.language = None
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError as e:
            self._fail(e)
        try:
            data = json.loads(raw)
            if _int(data["version"]) > VERSION:
                raise ValueError(f"unsupported version {data['version']}")
            auto = data.get("auto_apply", True)
            if not isinstance(auto, bool):
                raise TypeError("auto_apply must be a bool")
            devices = {}
            for uid, d in data.get("devices", {}).items():
                active, snap = d.get("active"), d.get("snapshot")
                if active is not None and not isinstance(active, str):
                    raise TypeError("active must be a string or null")
                profiles = [_profile(p) for p in d.get("profiles", [])]
                for p in profiles:
                    _check(p)
                if len({p.name.strip() for p in profiles}) != len(profiles):
                    raise ValueError(f"duplicate profile name for {uid}")
                devices[uid] = {
                    "active": active,
                    "snapshot": None if snap is None else tuple(_analog(a) for a in snap),
                    "profiles": profiles,
                }
            headsets = {key: {n: _headset_value(n, v) for n, v in values.items()}
                        for key, values in data.get("headsets", {}).items()}
            sound = None if data.get("sound") is None else _parse_sound(data["sound"])
            language = data.get("language")
            language = language if language in ("de", "en") else None  # an unknown value is no reason to refuse
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:
            self._fail(e)
        self._devices, self._headsets, self._sound, self.auto_apply = devices, headsets, sound, auto
        self.language = language

    def _fail(self, cause: Exception):
        self.broken = True
        raise ProfileStoreError(f"{self.path}: {cause}") from cause

    def _dev(self, unit_id: str) -> dict:
        return self._devices.setdefault(unit_id, {"active": None, "snapshot": None, "profiles": []})

    def _save(self) -> None:
        if self.broken:
            raise ProfileStoreError(f"{self.path}: file is unreadable, refusing to overwrite it")
        data = {"version": VERSION, "auto_apply": self.auto_apply, "language": self.language, "devices": {
            uid: {"active": d["active"],
                  "snapshot": None if d["snapshot"] is None
                  else [[a.actuation, a.rapid_trigger, a.haptics] for a in d["snapshot"]],
                  "profiles": [_profile_json(p) for p in d["profiles"]]}
            for uid, d in self._devices.items()}, "headsets": self._headsets}
        if self._sound is not None:
            data["sound"] = _sound_json(self._sound)
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".profiles-")
            with os.fdopen(fd, "w") as f:  # mkstemp creates the file with mode 0600
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError as e:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise ProfileStoreError(f"{self.path}: {e}") from e

    def _mutate(self, change) -> None:
        """Apply change() to the state and save; roll the state back if saving fails."""
        if self.broken:
            self._save()  # raises
        before = copy.deepcopy((self._devices, self._headsets)), self._sound
        try:
            change()
            self._save()
        except BaseException:
            (self._devices, self._headsets), self._sound = before
            raise

    def profiles(self, unit_id: str) -> list[Profile]:
        return list(self._devices.get(unit_id, {}).get("profiles", []))

    def active(self, unit_id: str) -> Profile | None:
        name = self._devices.get(unit_id, {}).get("active")
        return next((p for p in self.profiles(unit_id) if p.name == name), None)

    def set_active(self, unit_id: str, name: str | None) -> None:
        if name is not None and all(p.name != name for p in self.profiles(unit_id)):
            raise ValueError(f"no profile {name!r}")
        self._mutate(lambda: self._dev(unit_id).update(active=name))

    def put(self, unit_id: str, profile: Profile) -> None:
        _check(profile)
        name = profile.name.strip()
        profile = replace(profile, name=name)

        def change():
            lst = self._dev(unit_id)["profiles"]
            i = next((i for i, p in enumerate(lst) if p.name == name), None)
            if i is None:
                lst.append(profile)
            else:
                lst[i] = profile
        self._mutate(change)

    def rename(self, unit_id: str, old: str, new: str) -> None:
        new = new.strip()
        lst = self.profiles(unit_id)
        if not new or any(p.name == new for p in lst if p.name != old):
            raise ValueError(f"invalid or duplicate name {new!r}")
        i = next((i for i, p in enumerate(lst) if p.name == old), None)
        if i is None:
            raise ValueError(f"no profile {old!r}")

        def change():
            d = self._dev(unit_id)
            d["profiles"][i] = replace(lst[i], name=new)
            if d["active"] == old:
                d["active"] = new
        self._mutate(change)

    def duplicate(self, unit_id: str, name: str) -> Profile:
        src = next((p for p in self.profiles(unit_id) if p.name == name), None)
        if src is None:
            raise ValueError(f"no profile {name!r}")
        taken = {p.name for p in self.profiles(unit_id)}
        n = 2
        while f"{name} {n}" in taken:
            n += 1
        copy = replace(src, name=f"{name} {n}")
        self.put(unit_id, copy)
        return copy

    def delete(self, unit_id: str, name: str) -> None:
        def change():
            d = self._dev(unit_id)
            d["profiles"] = [p for p in d["profiles"] if p.name != name]
            if d["active"] == name:
                d["active"] = MOUSE_PROFILE
        self._mutate(change)

    def set_auto_apply(self, value: bool) -> None:
        before = self.auto_apply
        try:
            self._mutate(lambda: setattr(self, "auto_apply", value))
        except BaseException:
            self.auto_apply = before  # _mutate only rolls back the devices, headsets and sound
            raise

    def set_language(self, value: str | None) -> None:
        before = self.language
        try:
            self._mutate(lambda: setattr(self, "language", value))
        except BaseException:
            self.language = before
            raise

    def snapshot(self, unit_id: str) -> tuple[Analog, ...] | None:
        return self._devices.get(unit_id, {}).get("snapshot")

    def set_snapshot(self, unit_id: str, analog: tuple[Analog, ...]) -> None:
        if self.snapshot(unit_id) is None:
            self._mutate(lambda: self._dev(unit_id).update(snapshot=tuple(analog)))

    def headset(self, key: str) -> dict[str, int]:
        return dict(self._headsets.get(key, {}))

    def set_headset_value(self, key: str, name: str, value: int) -> None:
        _headset_value(name, value)
        self._mutate(lambda: self._headsets.setdefault(key, {}).update({name: value}))

    def sound(self) -> SoundSettings | None:
        return self._sound

    def set_sound(self, settings: SoundSettings) -> None:
        """Save the sound settings; raises ValueError or TypeError for what load would refuse."""
        checked = _parse_sound(_sound_json(settings))
        self._mutate(lambda: setattr(self, "_sound", checked))
