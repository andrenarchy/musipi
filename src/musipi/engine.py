"""The mixer: turns triggered sounds into blocks of audio.

`Engine` does no I/O. The MIDI thread calls `trigger`, `stop_all` and
`change_volume`; the audio thread calls `render`. The two only share a deque
(whose append and popleft are atomic) and the target volume, so the audio thread
never waits for a lock.
"""

from collections import deque
from dataclasses import dataclass

import numpy as np

# Cutting a sound off abruptly clicks, so stopped voices fade out over 5 ms.
FADE_SECONDS = 0.005

# Output up to this level is left untouched, only louder peaks are rounded off.
LIMIT = 0.8


@dataclass(slots=True, eq=False)
class Voice:
    """One sound that is currently playing."""

    sound: np.ndarray  # float32, shape (frames, 2)
    gain: float
    choke: str | None = None
    position: int = 0
    faded: int | None = None  # frames of fade-out already played, None if not fading


class Engine:
    def __init__(self, samplerate: int = 48000, volume: float = 0.7, max_voices: int = 32) -> None:
        self.volume = volume
        self.max_voices = max_voices
        self.voices: list[Voice] = []
        self._pending: deque[Voice | None] = deque()  # None means "stop everything"
        self._gain = volume**2
        self._fade = np.linspace(1, 0, int(samplerate * FADE_SECONDS), dtype=np.float32)[:, None]

    # Called from the MIDI thread

    def trigger(self, sound: np.ndarray, gain: float = 1.0, choke: str | None = None) -> None:
        """Play a sound. It cuts off sounds that are playing in the same choke group."""
        self._pending.append(Voice(sound, gain, choke))

    def stop_all(self) -> None:
        self._pending.append(None)

    def change_volume(self, delta: float) -> float:
        self.volume = round(min(1.0, max(0.0, self.volume + delta)), 3)
        return self.volume

    # Called from the audio thread

    def render(self, out: np.ndarray) -> None:
        """Fill `out` (float32, shape (frames, 2)) with the next block of audio."""
        self._start_pending()
        out.fill(0)
        self.voices = [voice for voice in self.voices if self._mix(voice, out)]
        self._apply_volume(out)
        self._limit(out)

    def _start_pending(self) -> None:
        while self._pending:
            new = self._pending.popleft()
            for voice in self.voices:
                if new is None or (new.choke is not None and new.choke == voice.choke):
                    self._stop(voice)
            if new is not None:
                self.voices.append(new)
        sounding = [voice for voice in self.voices if voice.faded is None]
        for voice in sounding[: max(0, len(sounding) - self.max_voices)]:
            self._stop(voice)

    @staticmethod
    def _stop(voice: Voice) -> None:
        if voice.faded is None:
            voice.faded = 0

    def _mix(self, voice: Voice, out: np.ndarray) -> bool:
        """Add the voice to `out` and return whether it has anything left to play."""
        frames = min(len(out), len(voice.sound) - voice.position)
        if voice.faded is not None:
            frames = min(frames, len(self._fade) - voice.faded)
        block = voice.sound[voice.position : voice.position + frames] * voice.gain
        if voice.faded is not None:
            block *= self._fade[voice.faded : voice.faded + frames]
            voice.faded += frames
        out[:frames] += block
        voice.position += frames
        return voice.position < len(voice.sound) and (
            voice.faded is None or voice.faded < len(self._fade)
        )

    @staticmethod
    def _limit(out: np.ndarray) -> None:
        """Squeeze peaks into the range below 1, so that many loud pads at once don't crackle."""
        excess = np.abs(out) - LIMIT
        if excess.max() > 0:
            headroom = 1 - LIMIT
            squeezed = np.sign(out) * (LIMIT + headroom * np.tanh(excess / headroom))
            np.copyto(out, squeezed, where=excess > 0)

    def _apply_volume(self, out: np.ndarray) -> None:
        # Loudness is perceived roughly logarithmically; squaring makes steps feel even.
        target = self.volume**2
        if target == self._gain:
            out *= target
        else:
            out *= np.linspace(self._gain, target, len(out), dtype=np.float32)[:, None]
            self._gain = target
