"""Audio output through PortAudio."""

import logging
import os

import numpy as np

from musipi import MusipiError
from musipi.config import Audio
from musipi.engine import Engine

try:
    import sounddevice as sd
except OSError as error:
    raise MusipiError(
        "PortAudio not found, install it with: sudo apt install libportaudio2"
    ) from error

log = logging.getLogger(__name__)

REALTIME_PRIORITY = 70


class AudioError(MusipiError):
    pass


def output_devices() -> list[tuple[int, str]]:
    return [
        (index, device["name"])
        for index, device in enumerate(sd.query_devices())
        if device["max_output_channels"] > 0
    ]


def find_output(name: str) -> int | None:
    """Index of the first output device whose name contains `name`, None for the default."""
    if not name:
        return None
    devices = output_devices()
    for index, device in devices:
        if name.lower() in device.lower():
            return index
    available = "\n".join(f"  {device}" for _, device in devices) or "  (none)"
    raise AudioError(
        f'No audio output matches "{name}". Set audio.device in the configuration to part of '
        f'one of these names, or to "" for the system default:\n{available}'
    )


class AudioOutput:
    """Plays what the engine renders. Use as a context manager."""

    def __init__(self, settings: Audio, engine: Engine) -> None:
        self.underruns = 0
        self.realtime: bool | None = None  # unknown until the audio thread has started
        self._engine = engine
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

    def _callback(self, out: np.ndarray, _frames: int, _time: object, status: object) -> None:
        if self.realtime is None:
            self.realtime = _make_thread_realtime()
        if status.output_underflow:
            self.underruns += 1
        self._engine.render(out)


def _make_thread_realtime() -> bool:
    """Let the calling thread preempt everything else, so other programs can't cause dropouts."""
    try:
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(REALTIME_PRIORITY))
    except (AttributeError, OSError):  # not Linux, or not permitted
        return False
    return True
