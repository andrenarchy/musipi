"""The looper: records pad hits and sounds from the microphone, and repeats them.

Loops consist of hits rather than audio. What comes from the microphone is a single long hit.
Like the engine it belongs to, `Looper` does no I/O. All its methods are called from the audio
thread.
"""

import math
from dataclasses import dataclass
from enum import Enum

import numpy as np

from musipi.recording import Recording


class State(Enum):
    EMPTY = "empty"
    READY = "ready, recording starts with the first hit"
    RECORDING = "recording"
    PLAYING = "playing"
    ADDING = "playing, adding a layer"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True, eq=False)
class Hit:
    """A sound to play, and how."""

    sound: np.ndarray  # float32, shape (frames, 2)
    gain: float = 1.0
    choke: str | None = None


class Looper:
    def __init__(self) -> None:
        self.state = State.EMPTY
        self.layers: list[list[tuple[int, Hit | Recording]]] = []  # with their frame in the loop
        self.length = 0  # in frames, set when the first layer is complete
        self.position = 0
        self._restarted = False  # whether the last `record` has started a stopped loop
        self._live: list[Hit] = []  # recorded in this block, so they are playing already
        self.recording: Recording | None = None  # what the microphone is adding at the moment
        self.since_full_round = math.inf  # frames since a recording has ended by itself
        self.joining: list[tuple[Recording, int]] = []  # to be continued from these frames
        self._recording_start = 0  # in the loop
        self._recorded = 0  # frames

    def record(self) -> None:
        """Go to the next step: get ready, close the loop, start or stop adding a layer."""
        self._restarted = self.state is State.STOPPED
        self.finish_recording()
        match self.state:
            case State.EMPTY:
                self.state = State.READY
            case State.READY:
                self.state = State.EMPTY
            case State.RECORDING if self.position > 0:
                self._close()
                self.state = State.PLAYING
            case State.PLAYING:
                self.layers.append([])
                self.state = State.ADDING
            case State.ADDING:
                self._finish_layer()
                self.state = State.PLAYING
            case State.STOPPED:
                self.play()
                self.layers.append([])
                self.state = State.ADDING

    def capture(self, recording: Recording, lead: int = 0) -> None:
        """Record from the microphone, as the first layer or for one round of the loop.

        What is played now will be heard `lead` frames later. So what the microphone hears now
        belongs to an earlier position of the loop.
        """
        self.finish_recording()
        match self.state:
            case State.READY:
                self.state = State.EMPTY
            case State.RECORDING:
                self.record()
            case State.ADDING:
                self._finish_layer()
                self.state = State.PLAYING
            case State.STOPPED:
                self.play()
        self.layers.append([])
        self.recording, self._recorded = recording, 0
        if self.state is State.PLAYING:
            self.state = State.ADDING
            self._recording_start = (self.position - lead) % self.length
        else:
            self.state = State.RECORDING
            self.position = self._recording_start = 0

    def finish_recording(self) -> None:
        """End what the microphone is adding, and repeat it."""
        if self.recording is None:
            return
        if self.state is State.ADDING:
            self._finish_layer()
            self.state = State.PLAYING
        elif self.position > 0:
            self._close()
            self.state = State.PLAYING
        else:
            self.delete()

    def discard(self, recording: Recording) -> None:
        """Remove a recording, no matter whether it has ended."""
        recording.cancel()
        layers = [layer for layer in self.layers if all(hit is not recording for _, hit in layer)]
        if self.recording is recording:
            self.recording = None
            layers.pop()
            self.state = State.PLAYING
        if len(layers) < len(self.layers):
            self.layers = layers
            if not layers:
                self.delete()

    def play(self) -> None:
        """Start a stopped loop from the beginning."""
        if self.state is State.STOPPED:
            self.position = 0
            self.state = State.PLAYING
            for start, hit in (item for layer in self.layers for item in layer):
                if isinstance(hit, Recording):
                    first = -start % self.length or self.length
                    frames = range(first, hit.size, self.length)
                    self.joining += [(hit, frame) for frame in frames]

    def stop(self) -> None:
        """Stop, but keep the loop."""
        match self.state:
            case State.RECORDING if self.position > 0:
                self._close()
                self.state = State.STOPPED
            case State.READY | State.RECORDING:
                self.delete()
            case State.PLAYING | State.ADDING:
                self._finish_layer()
                self.state = State.STOPPED

    def undo(self) -> None:
        """Remove the last layer. Without any layers left, the loop is gone.

        The record pad is held for this, so what pressing it has started is taken back as well.
        """
        if self.state is State.ADDING:
            untouched = not self.layers[-1] and self.recording is None
            self._finish_layer()
            self.state = State.STOPPED if untouched and self._restarted else State.PLAYING
        if self.layers:
            self._cancel_recordings(self.layers.pop())
        if not self.layers:
            self.delete()

    def delete(self) -> None:
        if self.recording is not None:
            self.recording.cancel()
            self.recording = None
        for layer in self.layers:
            self._cancel_recordings(layer)
        self.layers.clear()
        self.joining.clear()
        self.state = State.EMPTY

    def hit(self, hit: Hit) -> None:
        """Record a hit at the current position, if recording."""
        if self.state is State.READY:
            self.layers.append([])
            self.position = 0
            self.state = State.RECORDING
        if self.state in (State.RECORDING, State.ADDING) and self.recording is None:
            self.layers[-1].append((self.position, hit))
            self._live.append(hit)

    def advance(self, frames: int) -> list[Hit | Recording]:
        """Move on by one block and return the hits of the loop that belong into it."""
        self.since_full_round += frames
        if self.recording is not None:
            self._end_recording_in_time(frames)
            self._recorded += frames
        due = []
        if self.state in (State.PLAYING, State.ADDING):
            due = [
                hit
                for layer in self.layers
                for frame, hit in layer
                if (frame - self.position) % self.length < frames and hit not in self._live
            ]
            self.position = (self.position + frames) % self.length
        elif self.state is State.RECORDING:
            self.position += frames
        self._live.clear()
        return due

    def _end_recording_in_time(self, frames: int) -> None:
        """End what the microphone is adding if a full round ends in this block."""
        if self.state is State.ADDING:
            left = (self._recording_start - self.position) % self.length
            if left < frames and self._recorded > left:
                self._recorded = self.length
                self.finish_recording()
                self.since_full_round = 0
                return
        if self._recorded + frames > self.recording.limit:
            self.finish_recording()

    def _close(self) -> None:
        self.length = self.position
        self._finish_layer()
        self.position = 0

    def _finish_layer(self) -> None:
        if self.recording is not None:
            self.recording.finish(self._recorded, self.length)
            self.layers[-1].append((self._recording_start, self.recording))
            self.recording = None
        elif self.state is State.ADDING and not self.layers[-1]:
            self.layers.pop()

    @staticmethod
    def _cancel_recordings(layer: list[tuple[int, Hit | Recording]]) -> None:
        for _, hit in layer:
            if isinstance(hit, Recording):
                hit.cancel()
