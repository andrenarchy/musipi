"""The mixer: turns triggered sounds into blocks of audio.

`Engine` does no I/O. The audio thread calls `render`, the MIDI thread everything
else. The two only share the target volume and a deque of commands, whose append
and popleft are atomic, so the audio thread never waits for a lock.
"""

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

import numpy as np

from musipi.looper import Hit, Looper, State
from musipi.recording import Recording

# Cutting a sound off abruptly clicks, so stopped voices fade out over 5 ms.
FADE_SECONDS = 0.005

# Output up to this level is left untouched, only louder peaks are rounded off.
LIMIT = 0.8


@dataclass(slots=True, eq=False)
class Voice:
    """One sound that is currently playing."""

    hit: Hit | Recording
    position: int = 0
    faded_in: int | None = None  # frames of fade-in already played, None if not fading in
    faded: int | None = None  # frames of fade-out already played, None if not fading


class Engine:
    def __init__(self, samplerate: int = 48000, volume: float = 0.7, max_voices: int = 32) -> None:
        self.samplerate = samplerate
        self.volume = volume
        self.max_voices = max_voices
        self.voices: list[Voice] = []
        self.looper = Looper()
        self._commands: deque[Callable[[], None]] = deque()
        self._gain = volume**2
        self._now = 0.0  # when the current block is computed, in seconds of time.monotonic()
        self._delay = 0.0  # how many seconds later it is heard
        self._block = 1  # its length in frames
        self._fade = np.linspace(1, 0, int(samplerate * FADE_SECONDS), dtype=np.float32)[:, None]

    # Called from the MIDI thread

    def trigger(self, sound: np.ndarray, gain: float = 1.0, choke: str | None = None) -> None:
        """Play a sound. It cuts off sounds that are playing in the same choke group."""
        self._commands.append(partial(self._play_live, Hit(sound, gain, choke)))

    def play_or_stop(self) -> None:
        """Start the loop if it is stopped, otherwise stop it and silence everything."""
        self._commands.append(self._play_or_stop)

    def record(self) -> None:
        self._commands.append(self.looper.record)

    def capture(self, recording: Recording) -> None:
        """Record from the microphone into the loop, for one round or until it is finished."""
        self._commands.append(partial(self._capture, recording))

    def finish_recording(self) -> None:
        """End the recording from the microphone, and repeat it."""
        self._commands.append(self.looper.finish_recording)

    def discard(self, recording: Recording) -> None:
        """Remove a recording from the loop, no matter whether it has ended."""
        self._commands.append(partial(self.looper.discard, recording))

    def undo(self) -> None:
        self._commands.append(self.looper.undo)

    def delete_loop(self) -> None:
        self._commands.append(self._delete_loop)

    def set_volume(self, volume: float) -> None:
        self.volume = round(min(1.0, max(0.0, volume)), 3)

    # Called from the audio thread

    def render(self, out: np.ndarray, now: float = 0.0, delay: float = 0.0) -> None:
        """Fill `out` (float32, shape (frames, 2)) with the next block of audio.

        `now` is the time in seconds of time.monotonic(), and the block is heard `delay` later.
        """
        self._now, self._delay, self._block = now, delay, len(out)
        while self._commands:
            self._commands.popleft()()
        self.voices += [Voice(hit, frame, faded_in=0) for hit, frame in self.looper.joining]
        self.looper.joining.clear()
        for hit in self.looper.advance(len(out)):
            self._play(hit)
        for voice in self.voices:
            if isinstance(voice.hit, Recording) and voice.hit.cancelled:
                self._fade_out(voice)
        self._limit_voices()
        out.fill(0)
        self.voices = [voice for voice in self.voices if self._mix(voice, out)]
        self._apply_volume(out)
        self._limit(out)

    def _play_live(self, hit: Hit) -> None:
        self.looper.hit(hit)
        self._play(hit)

    def _capture(self, recording: Recording) -> None:
        # The loop starts hits together with a block, so the recording has to begin accordingly.
        lead = math.ceil(self._delay * self.samplerate / self._block) * self._block
        self.looper.capture(recording, lead)
        recording.begin = self._now
        if self.looper.state is State.ADDING:
            recording.begin += self._delay - lead / self.samplerate

    def _play(self, hit: Hit | Recording) -> None:
        for voice in self.voices:
            if hit.choke is not None and hit.choke == voice.hit.choke:
                self._fade_out(voice)
        self.voices.append(Voice(hit))

    def _play_or_stop(self) -> None:
        if self.looper.state is State.STOPPED:
            self.looper.play()
        else:
            self.looper.stop()
            self._silence()

    def _delete_loop(self) -> None:
        self.looper.delete()
        self._silence()

    def _silence(self) -> None:
        for voice in self.voices:
            self._fade_out(voice)

    def _limit_voices(self) -> None:
        # Many short hits must not cut off a recording that plays all the time.
        sounding = [
            voice
            for voice in self.voices
            if voice.faded is None and not isinstance(voice.hit, Recording)
        ]
        for voice in sounding[: max(0, len(sounding) - self.max_voices)]:
            self._fade_out(voice)

    @staticmethod
    def _fade_out(voice: Voice) -> None:
        if voice.faded is None:
            voice.faded = 0

    def _mix(self, voice: Voice, out: np.ndarray) -> bool:
        """Add the voice to `out` and return whether it has anything left to play."""
        sound = voice.hit.sound
        frames = min(len(out), len(sound) - voice.position)
        if voice.faded is not None:
            frames = min(frames, len(self._fade) - voice.faded)
        block = sound[voice.position : voice.position + frames] * voice.hit.gain
        if voice.faded_in is not None:
            fade = self._fade[::-1][voice.faded_in : voice.faded_in + frames]
            block[: len(fade)] *= fade
            voice.faded_in = voice.faded_in + frames if len(fade) else None
        if voice.faded is not None:
            block *= self._fade[voice.faded : voice.faded + frames]
            voice.faded += frames
        out[:frames] += block
        voice.position += frames
        return voice.position < len(sound) and (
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
