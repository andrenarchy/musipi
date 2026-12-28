"""Recordings from the microphone that become part of the loop."""

import math

import numpy as np

# Recordings that never get louder than this are treated as silence.
SILENCE = 0.005

# What counts as sound is several times louder than the quietest moments, but at least this loud
# relative to the loudest one.
ABOVE_NOISE = 3
LOWEST_THRESHOLD = 0.03

# At this level, relative to the loudest moment, a sound has faded away even if there was no
# quiet moment to compare it with.
FADED = 0.1

# Longest recording for the loop, and how long it may take to fade away after its end.
MAX_SECONDS = 120
MAX_TAIL_SECONDS = 4

# If the sound becomes this many times louder again, something new has begun.
ATTACK = 2

# The level of the loudest moment. Lower than that of the drums, because layers add up.
PEAK = 0.5
MAX_GAIN = 30

FADE_IN_SECONDS, FADE_OUT_SECONDS = 0.005, 0.03

# Blocks follow each other without a gap unless their times differ from that by more than this.
TOLERANCE_SECONDS = 0.02


class Recording:
    """A sound that can already be played while the microphone is still adding to it.

    This works because the loop repeats a recording from its beginning at the moment when it
    ends. The microphone's thread calls `add`, the audio thread everything else.
    """

    choke = None

    def __init__(self, source_rate: int, samplerate: int) -> None:
        # The system only provides the memory that is really used.
        frames = (MAX_SECONDS + MAX_TAIL_SECONDS) * samplerate
        self.sound = np.zeros((frames, 2), dtype=np.float32)
        self.gain = 0.0
        self.limit = MAX_SECONDS * samplerate  # in frames
        self.begin: float | None = None  # when it starts, in seconds of time.monotonic()
        self.size = 0  # how many frames have been recorded
        self.done = self.cancelled = False
        self._samplerate = samplerate
        self._resampler = Resampler(source_rate, samplerate)
        self._end: int | None = None  # where the sound may fade away, None while recording
        self._last = 0  # where it has to be over
        self._next: int | None = None  # where the next block belongs
        self._peak = self._level = 0.0
        self._noise = math.inf

    @property
    def silent(self) -> bool:
        return self._peak < SILENCE

    @property
    def seconds(self) -> float:
        return self.size / self._samplerate

    def finish(self, frames: int, loop: int) -> None:
        """End after this many frames, but let the sound fade away for up to one more loop."""
        self._last = frames + min(loop, MAX_TAIL_SECONDS * self._samplerate)
        self._end = frames

    def cancel(self) -> None:
        self.cancelled = self.done = True

    def add(self, block: np.ndarray, when: float) -> None:
        """Add what the microphone has heard, starting at the time `when`."""
        if self.done or self.begin is None:
            return
        block, delay = self._resampler.convert(block)
        start = round((when - delay - self.begin) * self._samplerate)
        if self._next is None or abs(start - self._next) > TOLERANCE_SECONDS * self._samplerate:
            self._next = start
        start = self._next
        self._next += len(block)
        block = block[max(0, -start) : max(0, len(self.sound) - start)]
        start = max(0, start)
        if len(block) == 0:
            self.done = start >= len(self.sound)
            return

        level = float(np.abs(block).max())
        end = self._end
        if end is not None and start + len(block) > end:
            if self._is_over(level, start):
                self._fade_out()
                self.done = True
                return
            self._level = min(self._level, level)
        else:
            self._level = level
        if start > 0:  # the first block is often a very short one
            self._noise = min(self._noise, level)
        self._peak = max(self._peak, level)
        self.gain = 0.0 if self.silent else min(MAX_GAIN, PEAK / self._peak)
        self.sound[start : start + len(block)] = block * self._fade_in(start, len(block))
        self.size = start + len(block)

    def _is_over(self, level: float, start: int) -> bool:
        threshold = np.clip(
            ABOVE_NOISE * self._noise, LOWEST_THRESHOLD * self._peak, FADED * self._peak
        )
        quiet = level < max(SILENCE, threshold)
        return quiet or level > ATTACK * self._level or start >= self._last

    def _fade_in(self, start: int, frames: int) -> np.ndarray:
        seconds = np.arange(start, start + frames, dtype=np.float32) / self._samplerate
        return np.minimum(1, seconds / FADE_IN_SECONDS)[:, None]

    def _fade_out(self) -> None:
        tail = self.sound[max(0, self.size - int(FADE_OUT_SECONDS * self._samplerate)) : self.size]
        tail *= np.linspace(1, 0, len(tail), dtype=np.float32)[:, None]


class Resampler:
    """Converts a stream of blocks to another sample rate."""

    WIDTH = 8  # how many frames before and after its position contribute to a new frame

    def __init__(self, source_rate: int, target_rate: int) -> None:
        self._source_rate = source_rate
        self._step = source_rate / target_rate
        self._history: np.ndarray | None = None
        self._position = 2.0 * self.WIDTH  # of the next new frame, counted from the history

    def convert(self, block: np.ndarray) -> tuple[np.ndarray, float]:
        """The converted block, and how many seconds before the given block it starts."""
        if self._step == 1:
            return block, 0.0
        width = self.WIDTH
        if self._history is None:
            self._history = np.zeros((2 * width, block.shape[1]), dtype=np.float32)
        data = np.concatenate([self._history, block])
        delay = (2 * width - self._position) / self._source_rate
        frames = max(0, math.ceil((len(data) - width - self._position) / self._step))
        positions = self._position + np.arange(frames) * self._step
        first = np.floor(positions).astype(int)
        neighbours = np.arange(1 - width, width + 1)
        distance = neighbours - (positions - first)[:, None]
        cutoff = min(1.0, 1 / self._step)
        weights = cutoff * np.sinc(cutoff * distance) * np.cos(np.pi * distance / 2 / width) ** 2
        converted = np.einsum("ft,ftc->fc", weights, data[first[:, None] + neighbours])
        self._history = data[len(data) - 2 * width :]
        self._position += frames * self._step - len(block)
        return converted.astype(np.float32), delay
