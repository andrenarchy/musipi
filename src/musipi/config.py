"""Reading and editing the TOML configuration file."""

import os
import threading
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field, fields, replace
from importlib import resources
from pathlib import Path
from typing import Any

import numpy as np
import tomlkit

from musipi import MusipiError, sounds

ACTIONS = ("volume", "record", "mic", "stop", "volume-down", "volume-up")
PAD_NUMBERS = range(1, 17)
BUILTIN_KIT = "builtin"

# The folder next to the configuration for what is recorded onto pads.
SAMPLES = "samples"

# Edits can come from several threads.
_editing = threading.Lock()


class ConfigError(MusipiError):
    pass


@dataclass(frozen=True)
class Pad:
    note: int
    sound: str | None = None
    action: str | None = None
    gain: float = 1.0
    choke: str | None = None
    original: "Pad | None" = None  # what it was before something was recorded onto it

    def __post_init__(self) -> None:
        if type(self.note) is not int or not 0 <= self.note <= 127:
            raise ConfigError(f"note must be a number from 0 to 127, not {self.note!r}")
        if self.sound is not None and self.action is not None:
            raise ConfigError("can't have both a sound and an action")
        if self.action is not None and self.action not in ACTIONS:
            raise ConfigError(f"unknown action {self.action!r}, use one of: {', '.join(ACTIONS)}")


@dataclass(frozen=True)
class Audio:
    device: str = "Headphones"
    input: str = ""
    samplerate: int = 48000
    blocksize: int = 256
    latency: str | float = 0.02
    volume: float = 0.7

    def __post_init__(self) -> None:
        if not 0 <= self.volume <= 1:
            raise ConfigError(f"volume must be between 0.0 and 1.0, not {self.volume!r}")


@dataclass(frozen=True)
class Midi:
    device: str = ""


@dataclass(frozen=True)
class Sounds:
    kit: str = BUILTIN_KIT


@dataclass(frozen=True)
class Config:
    path: Path
    audio: Audio = field(default_factory=Audio)
    midi: Midi = field(default_factory=Midi)
    sounds: Sounds = field(default_factory=Sounds)
    pads: dict[int, Pad] = field(default_factory=dict)

    @property
    def folder(self) -> Path:
        return self.path.parent

    def sound_path(self, sound: str) -> Path | None:
        """The file to play for a sound, or None for the built-in one."""
        if sound not in sounds.BUILTIN:
            return self.folder / Path(sound).expanduser()
        if self.sounds.kit == BUILTIN_KIT:
            return None
        path = self.folder / Path(self.sounds.kit).expanduser() / f"{sound}.wav"
        return path if path.exists() else None

    def load_sound(self, sound: str) -> np.ndarray:
        path = self.sound_path(sound)
        if path is None:
            return sounds.synthesize(sound, self.audio.samplerate)
        return sounds.load(path, self.audio.samplerate)


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "musipi" / "config.toml"


def load(path: Path) -> Config:
    """Read the configuration, creating the file with defaults if it doesn't exist."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_default(), encoding="utf-8")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return Config(
            path=path,
            audio=_section(Audio, data, "audio"),
            midi=_section(Midi, data, "midi"),
            sounds=_section(Sounds, data, "sounds"),
            pads=_pads(data.get("pads", {})),
        )
    except (tomllib.TOMLDecodeError, ConfigError) as error:
        raise ConfigError(f"{path}: {error}") from error


def _default() -> str:
    return resources.files("musipi").joinpath("default_config.toml").read_text(encoding="utf-8")


def _section[T](kind: Callable[..., T], data: dict[str, Any], name: str) -> T:
    try:
        return kind(**data.get(name, {}))
    except (ConfigError, TypeError) as error:
        raise ConfigError(f"[{name}] {error}") from error


def _pads(data: dict[str, Any]) -> dict[int, Pad]:
    pads: dict[int, Pad] = {}
    notes: dict[int, str] = {}
    for key, value in data.items():
        if key not in map(str, PAD_NUMBERS):
            raise ConfigError(f"pad {key}: pads are numbered from 1 to 16")
        try:
            pad = _pad(**value)
            if pad.original is None and (pad.sound or "").startswith(f"{SAMPLES}/"):
                # Recorded by an older version, which didn't remember the original.
                pad = replace(pad, original=_default_drum(key, pad.note))
        except (ConfigError, TypeError) as error:
            raise ConfigError(f"pad {key}: {error}") from error
        if pad.note in notes:
            raise ConfigError(f"pads {notes[pad.note]} and {key} both use note {pad.note}")
        notes[pad.note] = key
        pads[int(key)] = pad
    return pads


def _pad(original: dict[str, Any] | None = None, **settings: Any) -> Pad:
    pad = Pad(**settings)
    return pad if original is None else replace(pad, original=Pad(note=pad.note, **original))


def _default_drum(key: str, note: int) -> Pad | None:
    default = Pad(**tomllib.loads(_default())["pads"][key])
    return replace(default, note=note) if default.action is None else None


# Edits go through tomlkit, which keeps the comments in the file.


def set_notes(path: Path, notes: dict[int, int]) -> None:
    def edit(document: tomlkit.TOMLDocument) -> None:
        pads = document.setdefault("pads", tomlkit.table())
        for number, note in notes.items():
            if str(number) in pads:
                pads[str(number)]["note"] = note
            else:
                pads[str(number)] = _inline(note=note)

    _edit(path, edit)


def assign(path: Path, number: int, target: str) -> None:
    """Make a pad play a sound or perform an action."""

    def edit(document: tomlkit.TOMLDocument) -> None:
        pads = document.get("pads", {})
        if str(number) not in pads:
            raise ConfigError(f"pad {number} has no note yet, run `musipi learn` first")
        kind = "action" if target in ACTIONS else "sound"
        pads[str(number)] = _inline(note=pads[str(number)]["note"], **{kind: target})

    _edit(path, edit)


def use_sample(path: Path, number: int, sample: str) -> Pad:
    """Let a pad play what was recorded onto it, and remember what it was originally."""

    def edit(document: tomlkit.TOMLDocument) -> None:
        pad = _pads(document.unwrap()["pads"])[number]
        original = _settings(pad.original or pad)
        del original["note"]
        document["pads"][str(number)] = _inline(
            note=pad.note, sound=sample, original=_inline(**original)
        )

    _edit(path, edit)
    return load(path).pads[number]


def set_pad(path: Path, number: int, pad: Pad) -> None:
    def edit(document: tomlkit.TOMLDocument) -> None:
        document["pads"][str(number)] = _inline(**_settings(pad))

    _edit(path, edit)


def restore(path: Path, number: int) -> Pad:
    """Make a pad what it was before something was recorded onto it."""

    def edit(document: tomlkit.TOMLDocument) -> None:
        pad = _pads(document.unwrap()["pads"])[number]
        document["pads"][str(number)] = _inline(**_settings(pad.original or pad))

    _edit(path, edit)
    return load(path).pads[number]


def _settings(pad: Pad) -> dict[str, Any]:
    """The settings that differ from the defaults, except for the original."""
    values = {field.name: getattr(pad, field.name) for field in fields(Pad)}
    defaults = {field.name: field.default for field in fields(Pad)}
    return {k: v for k, v in values.items() if v != defaults[k] and k != "original"}


def set_kit(path: Path, kit: str) -> None:
    def edit(document: tomlkit.TOMLDocument) -> None:
        document.setdefault("sounds", tomlkit.table())["kit"] = kit

    _edit(path, edit)


def _inline(**values: Any) -> tomlkit.items.InlineTable:
    table = tomlkit.inline_table()
    table.update(values)
    return table


def _edit(path: Path, edit: Callable[[tomlkit.TOMLDocument], None]) -> None:
    with _editing:
        load(path)  # creates the file if needed and makes sure it is valid
        document = tomlkit.parse(path.read_text(encoding="utf-8"))
        edit(document)
        # Replace the file in one step: the Pi may lose power at any time.
        temporary = path.with_suffix(".tmp")
        temporary.write_text(tomlkit.dumps(document), encoding="utf-8")
        temporary.replace(path)
