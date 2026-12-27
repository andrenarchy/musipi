"""Rendering the drum kit of a SoundFont to WAV files with FluidSynth.

The sounds are rendered once and then played like any other WAV file, so
FluidSynth neither has to run while playing nor needs its own audio output.
"""

import shutil
import struct
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile

from musipi import MusipiError

SAMPLERATE = 48000
VELOCITY = 110
SILENCE = 1e-3  # -60 dB

# Notes of the General MIDI drum map, by built-in sound name.
GENERAL_MIDI = {
    "kick": 36,
    "snare": 38,
    "closed-hat": 42,
    "open-hat": 46,
    "low-tom": 45,
    "mid-tom": 47,
    "high-tom": 50,
    "clap": 39,
    "crash": 49,
    "ride": 51,
    "rim": 37,
    "cowbell": 56,
}


class SoundFontError(MusipiError):
    pass


def render_kit(soundfont: Path, folder: Path) -> None:
    """Write one WAV file per drum sound into `folder`."""
    if shutil.which("fluidsynth") is None:
        raise SoundFontError("fluidsynth not found, install it with: sudo apt install fluidsynth")
    with ThreadPoolExecutor(max_workers=2) as pool:
        hits = list(pool.map(lambda note: _render(soundfont, note), GENERAL_MIDI.values()))
    # One factor for all sounds keeps the balance of the kit.
    loudest = max(np.abs(hit).max() for hit in hits)
    folder.mkdir(parents=True, exist_ok=True)
    for name, hit in zip(GENERAL_MIDI, hits, strict=True):
        soundfile.write(folder / f"{name}.wav", hit * (0.9 / loudest), SAMPLERATE, subtype="PCM_24")


def _render(soundfont: Path, note: int) -> np.ndarray:
    with tempfile.TemporaryDirectory() as temporary:
        midi, wav = Path(temporary, "hit.mid"), Path(temporary, "hit.wav")
        midi.write_bytes(_midi_file(note))
        options = ["-q", "-n", "-i", "-R", "0", "-C", "0", "-g", "1", "-O", "float"]
        result = subprocess.run(
            ["fluidsynth", *options, "-r", str(SAMPLERATE), "-F", wav, soundfont, midi],
            capture_output=True,
            text=True,
            check=False,
        )
        # FluidSynth exits with 0 and plays the system's default SoundFont if it can't
        # read the given one, so the exit code alone isn't enough.
        if result.returncode != 0 or "error: " in result.stderr:
            raise SoundFontError(f"fluidsynth failed:\n{result.stderr or result.stdout}")
        data, _ = soundfile.read(wav, dtype="float32", always_2d=True)
    # Silence before the hit would add latency, silence after it wastes memory.
    audible = np.flatnonzero(np.abs(data).max(axis=1) > SILENCE)
    if len(audible) == 0:
        raise SoundFontError(f"{soundfont} has no drum sound for note {note}")
    return data[audible[0] : audible[-1] + 1]


def _midi_file(note: int) -> bytes:
    """A MIDI file that holds one drum note (on channel 10) for a second."""
    ticks_per_second = 960
    track = bytes([0, 0x99, note, VELOCITY])
    track += bytes([0x80 | ticks_per_second >> 7, ticks_per_second & 0x7F, 0x89, note, 0])
    track += bytes([0, 0xFF, 0x2F, 0])
    header = struct.pack(">4sIHHH", b"MThd", 6, 0, 1, ticks_per_second // 2)
    return header + struct.pack(">4sI", b"MTrk", len(track)) + track
