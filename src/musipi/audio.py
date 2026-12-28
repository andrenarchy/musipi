"""Audio output and input through PortAudio."""

import logging
import math
import os
import time
from collections import deque
from typing import Any

import numpy as np

from musipi import MusipiError
from musipi.config import Audio
from musipi.engine import Engine
from musipi.recording import Recording

try:
    import sounddevice as sd
except OSError as error:
    raise MusipiError(
        "PortAudio not found, install it with: sudo apt install libportaudio2"
    ) from error

log = logging.getLogger(__name__)

REALTIME_PRIORITY = 70

# Recording isn't in a hurry, so it uses large blocks and much reserve.
INPUT_BLOCKSIZE = 1024
INPUT_LATENCY = 0.1
MAX_SECONDS = 30

# How much each block changes the estimate of the microphone's constant offset.
OFFSET_SPEED = 0.05


class AudioError(MusipiError):
    pass


def output_devices() -> list[tuple[int, str]]:
    return _devices("max_output_channels")


def input_devices() -> list[tuple[int, str]]:
    return _devices("max_input_channels")


def _devices(channels: str) -> list[tuple[int, str]]:
    return [
        (index, device["name"])
        for index, device in enumerate(sd.query_devices())
        if device[channels] > 0
    ]


def find_output(name: str) -> int | None:
    """Index of the first output device whose name contains `name`, None for the default."""
    if not name:
        return None
    devices = output_devices()
    index = _find(devices, name)
    if index is None:
        raise AudioError(
            f'No audio output matches "{name}". Set audio.device in the configuration to part of '
            f'one of these names, or to "" for the system default:\n{_list(devices)}'
        )
    return index


def find_input(name: str) -> int:
    """Index of the first input device whose name contains `name`."""
    devices = input_devices()
    if not devices:
        raise AudioError("no microphone found")
    index = _find(devices, name)
    if index is None:
        raise AudioError(
            f'no microphone matches "{name}". Set audio.input in the configuration to part of '
            f'one of these names, or to "" for the first one:\n{_list(devices)}'
        )
    return index


def _find(devices: list[tuple[int, str]], name: str) -> int | None:
    return next((index for index, device in devices if name.lower() in device.lower()), None)


def _list(devices: list[tuple[int, str]]) -> str:
    return "\n".join(f"  {device}" for _, device in devices) or "  (none)"


class AudioOutput:
    """Plays what the engine renders. Use as a context manager."""

    def __init__(self, settings: Audio, engine: Engine) -> None:
        self.underruns = 0
        self.realtime: bool | None = None  # unknown until the audio thread has started
        self._engine = engine
        self._clock = _Clock()
        try:
            self._stream = sd.OutputStream(
                device=find_output(settings.device),
                samplerate=settings.samplerate,
                blocksize=settings.blocksize,
                latency=settings.latency,
                channels=2,
                dtype="float32",
                callback=self._callback,
            )
        except (sd.PortAudioError, ValueError) as error:
            raise AudioError(
                f"Could not open the audio output: {error}\n"
                "If musipi already runs as a service, stop it with: sudo systemctl stop musipi"
            ) from error

    def __enter__(self) -> "AudioOutput":
        self._stream.start()
        name = sd.query_devices(self._stream.device)["name"]
        log.info("Audio output: %s (latency %.1f ms)", name, self._stream.latency * 1000)
        return self

    def __exit__(self, *_: object) -> None:
        self._stream.close()

    @property
    def active(self) -> bool:
        return self._stream.active

    def _callback(self, out: np.ndarray, _frames: int, times: Any, status: Any) -> None:
        if self.realtime is None:
            self.realtime = _make_thread_realtime()
        if status.output_underflow:
            self.underruns += 1
        now = self._clock.convert(times.currentTime, times.currentTime)
        heard = self._clock.convert(times.currentTime, times.outputBufferDacTime)
        self._engine.render(out, now, heard - now)


class AudioInput:
    """Listens to the microphone all the time, but only keeps what comes after `start`."""

    def __init__(self, settings: Audio) -> None:
        self._blocks: list[np.ndarray] | None = None  # None while not recording
        self._recordings: deque[Recording] = deque()  # for the loop
        self._target_rate = settings.samplerate
        self._offset: np.ndarray | float = 0.0  # cheap microphones have a constant one
        self._clock = _Clock()
        try:
            index = find_input(settings.input)
            device = sd.query_devices(index)
            channels = min(2, device["max_input_channels"])
            self.samplerate = settings.samplerate
            try:
                sd.check_input_settings(index, channels, "float32", samplerate=self.samplerate)
            except sd.PortAudioError:
                self.samplerate = int(device["default_samplerate"])
            self._stream = sd.InputStream(
                device=index,
                samplerate=self.samplerate,
                blocksize=INPUT_BLOCKSIZE,
                latency=INPUT_LATENCY,
                channels=channels,
                dtype="float32",
                callback=self._callback,
            )
            self._stream.start()
        except (sd.PortAudioError, ValueError) as error:
            raise AudioError(f"could not open the microphone: {error}") from error
        log.info("Microphone: %s", device["name"])

    def close(self) -> None:
        self._stream.close()

    @property
    def active(self) -> bool:
        """Whether the microphone is still connected."""
        return self._stream.active

    @property
    def full(self) -> bool:
        """Whether the longest possible recording has been reached."""
        blocks = self._blocks
        return blocks is not None and len(blocks) * INPUT_BLOCKSIZE >= MAX_SECONDS * self.samplerate

    def capture(self) -> Recording:
        """Start a recording for the loop, independent of `start` and `stop`."""
        recording = Recording(self.samplerate, self._target_rate)
        self._recordings.append(recording)
        return recording

    def start(self) -> bool:
        """Start recording. Returns False if the microphone has been disconnected."""
        self._blocks = [] if self.active else None
        return self._blocks is not None

    def stop(self) -> np.ndarray | None:
        """Stop recording and return what was recorded, with one column per channel."""
        blocks, self._blocks = self._blocks, None
        return np.concatenate(blocks) if blocks else None

    def _callback(self, data: np.ndarray, _frames: int, times: Any, _status: Any) -> None:
        blocks = self._blocks
        if blocks is not None and not self.full:
            blocks.append(data.copy())
        when = self._clock.convert(times.currentTime, times.inputBufferAdcTime)
        if not self._recordings:
            self._offset += OFFSET_SPEED * (data.mean(axis=0) - self._offset)
        for _ in range(len(self._recordings)):
            recording = self._recordings.popleft()
            recording.add(data - self._offset, when)
            if not recording.done:
                self._recordings.append(recording)


class _Clock:
    """Converts times of a stream to those of time.monotonic(), which all streams share.

    PortAudio's times are precise, but different devices may use different clocks. The callback
    is never too early, only too late, so the smallest difference is the best one.
    """

    def __init__(self) -> None:
        self._difference = math.inf

    def convert(self, current: float, when: float) -> float:
        self._difference = min(self._difference, time.monotonic() - current)
        return when + self._difference


def _make_thread_realtime() -> bool:
    """Let the calling thread preempt everything else, so other programs can't cause dropouts."""
    try:
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(REALTIME_PRIORITY))
    except (AttributeError, OSError):  # not Linux, or not permitted
        return False
    return True
