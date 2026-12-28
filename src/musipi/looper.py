"""The looper: records pad hits and repeats them.

Loops consist of hits rather than audio. Like the engine it belongs to, `Looper` does no
I/O. All its methods are called from the audio thread.
"""

from dataclasses import dataclass
from enum import Enum

import numpy as np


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
        self.layers: list[list[tuple[int, Hit]]] = []  # hits with their frame in the loop
        self.length = 0  # in frames, set when the first layer is complete
        self.position = 0
        self._restarted = False  # whether the last `record` started a stopped loop
        self._live: list[Hit] = []  # recorded in this block, so they are playing already

    def record(self) -> None:
        """Go to the next step: get ready, close the loop, start or stop adding a layer."""
        self._restarted = self.state is State.STOPPED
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
                self.position = 0
                self.state = State.PLAYING

    def cancel_record(self) -> None:
        """Take back what the last `record` has started, if nothing was recorded since."""
        match self.state:
            case State.READY:
                self.state = State.EMPTY
            case State.ADDING if not self.layers[-1]:
                self._finish_layer()
                self.state = State.PLAYING
            case State.PLAYING if self._restarted:
                self.state = State.STOPPED

    def stop(self) -> None:
        """Stop, but keep the loop. `record` starts it again."""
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
        """Remove the last layer. Without any layers left, the loop is gone."""
        self._finish_layer()
        if self.layers:
            self.layers.pop()
        if not self.layers:
            self.delete()
        elif self.state is State.ADDING:
            self.state = State.PLAYING

    def delete(self) -> None:
        self.layers.clear()
        self.state = State.EMPTY

    def hit(self, hit: Hit) -> None:
        """Record a hit at the current position, if recording."""
        if self.state is State.READY:
            self.layers.append([])
            self.position = 0
            self.state = State.RECORDING
        if self.state in (State.RECORDING, State.ADDING):
            self.layers[-1].append((self.position, hit))
            self._live.append(hit)

    def advance(self, frames: int) -> list[Hit]:
        """Move on by one block and return the hits of the loop that belong into it."""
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

    def _close(self) -> None:
        self.length = self.position
        self.position = 0

    def _finish_layer(self) -> None:
        if self.state is State.ADDING and not self.layers[-1]:
            self.layers.pop()
