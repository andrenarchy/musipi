"""Turns recordings from the microphone into sounds for the pads."""

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import soundfile

from musipi import config
from musipi.audio import AudioInput
from musipi.recording import ABOVE_NOISE, LOWEST_THRESHOLD, SILENCE, Recording

log = logging.getLogger(__name__)

# Gets a pad's number, its new settings and its new sound, if it has one.
Use = Callable[[int, config.Pad, np.ndarray | None], None]

# Gets a pad's number, and whether it has a new sound.
Report = Callable[[int, bool], None]

# The microphone hears the pad being hit, so the first moment is left out.
SKIP_SECONDS = 0.1

# The level is measured in windows of this length.
WINDOW_SECONDS = 0.005

# What counts as sound is never louder than this, relative to the loudest moment.
HIGHEST_THRESHOLD = 0.25

# How much is kept after the last sound, so that it can fade away.
TAIL_SECONDS = 0.2

# The level of the loudest moment afterwards, similar to the built-in sounds.
PEAK = 0.8


def trim(recording: np.ndarray, samplerate: int) -> np.ndarray | None:
    """Cut a recording down to the sound in it, at full level. None if there is no sound."""
    recording = recording[int(SKIP_SECONDS * samplerate) :]
    if len(recording) == 0:
        return None
    recording = recording - recording.mean(axis=0)  # cheap microphones have a constant offset
    window = int(WINDOW_SECONDS * samplerate)
    level = np.maximum.reduceat(np.abs(recording).max(axis=1), np.arange(0, len(recording), window))
    peak, noise = level.max(), np.percentile(level, 10)
    if peak < SILENCE:
        return None
    threshold = np.clip(ABOVE_NOISE * noise, LOWEST_THRESHOLD * peak, HIGHEST_THRESHOLD * peak)
    loud = np.flatnonzero(level > threshold)
    start = max(0, loud[0] - 1) * window
    end = (loud[-1] + 1) * window + int(TAIL_SECONDS * samplerate)
    sound = recording[start:end] * (PEAK / peak)
    fade = np.linspace(0, 1, min(window, len(sound)))[:, None]
    sound[: len(fade)] *= fade
    sound[len(sound) - len(fade) :] *= fade[::-1]
    return sound


class Sampler:
    """Changes the sounds of pads, also in the configuration.

    For the loop, it only passes on what the microphone hears. Without a microphone, it can still
    give pads their original sounds back.
    """

    def __init__(self, audio_input: AudioInput | None, settings: config.Config) -> None:
        self._input = audio_input
        self._settings = settings
        self._number = 0
        # Files are processed one after the other, without holding up the pads.
        self._worker = ThreadPoolExecutor(max_workers=1)

    @property
    def available(self) -> bool:
        return self._input is not None and self._input.active

    @property
    def full(self) -> bool:
        return self._input.full

    def capture(self) -> Recording:
        """Start a recording for the loop."""
        return self._input.capture()

    def start(self, number: int) -> bool:
        """Start recording. Returns whether that was possible."""
        self._number = number
        started = self._input.start()
        if started:
            log.info("Pad %d: recording", number)
        else:
            log.warning("Pad %d: the microphone is gone, reconnect it and restart musipi", number)
        return started

    def cancel(self) -> None:
        self._input.stop()
        log.info("Pad %d: recording cancelled", self._number)

    def finish(self, use: Use, report: Report) -> None:
        """Stop recording and save the sound."""
        recording = self._input.stop()
        self._submit(self._save_sample, self._number, use, report, recording)

    def restore(self, number: int, use: Use, report: Report) -> None:
        """Give a pad back what it was before something was recorded onto it."""
        self._submit(self._restore, number, use, report)

    def close(self) -> None:
        """Finish saving, then stop listening."""
        self._worker.shutdown()
        if self._input is not None:
            self._input.close()

    def _submit(
        self, change: Callable[..., bool], number: int, use: Use, report: Report, *arguments: Any
    ) -> None:
        def run() -> None:
            changed = False
            try:
                changed = change(number, use, *arguments)
            except Exception:
                # Nobody looks at the result of the worker, so report it here.
                log.exception("Pad %d: could not change its sound", number)
            report(number, changed)

        self._worker.submit(run)

    def _save_sample(self, number: int, use: Use, recording: np.ndarray | None) -> bool:
        sound = None if recording is None else trim(recording, self._input.samplerate)
        if sound is None:
            log.info("Pad %d: heard nothing, keeping its sound", number)
            return False
        name = self._save(sound).relative_to(self._settings.folder).as_posix()
        pad = config.use_sample(self._settings.path, number, name)
        use(number, pad, self._settings.load_sound(name))
        seconds = len(sound) / self._input.samplerate
        log.info("Pad %d: plays %s now (%.1f s)", number, name, seconds)
        return True

    def _restore(self, number: int, use: Use) -> bool:
        original = config.load(self._settings.path).pads[number].original
        if original is None:
            return True  # already done, the pad was hit twice
        # The file may be gone, so load it before changing anything.
        sound = None if original.sound is None else self._settings.load_sound(original.sound)
        use(number, config.restore(self._settings.path, number), sound)
        log.info("Pad %d: plays %s again", number, original.sound or "nothing")
        return True

    def _save(self, sound: np.ndarray) -> Path:
        folder = self._settings.folder / config.SAMPLES
        folder.mkdir(exist_ok=True)
        number = 1
        while (path := folder / f"sample-{number:03}.wav").exists():
            number += 1
        soundfile.write(path, sound, self._input.samplerate)
        return path
