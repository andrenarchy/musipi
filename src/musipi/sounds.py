"""Drum sounds: a synthesized built-in kit, and loading of audio files.

A sound is a float32 array of shape (frames, 2) at the output sample rate.
"""

import math
from collections.abc import Callable
from pathlib import Path

import numpy as np
import soundfile

# Frequencies of the six square wave oscillators behind the TR-808's cymbals.
METAL_FREQUENCIES = (205.3, 304.4, 369.6, 522.7, 540.0, 800.0)


def load(path: Path, samplerate: int) -> np.ndarray:
    """Load an audio file (WAV, FLAC, OGG, MP3) as a stereo sound."""
    data, source_rate = soundfile.read(path, dtype="float32", always_2d=True)
    if len(data) == 0:
        raise ValueError(f"{path} contains no audio")
    data = data[:, :2] if data.shape[1] >= 2 else np.repeat(data, 2, axis=1)
    return np.ascontiguousarray(resample(data, source_rate, samplerate))


def resample(data: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    """Change the sample rate by cropping or zero-padding the spectrum."""
    if source_rate == target_rate:
        return data
    divisor = math.gcd(source_rate, target_rate)
    up, down = target_rate // divisor, source_rate // divisor
    # Pad with silence so that the end doesn't wrap around into the beginning, to a
    # length that is fast to transform and maps to a whole number of output frames.
    blocks = 2 ** math.ceil(math.log2((len(data) + 1024) / down))
    spectrum = np.fft.rfft(data, blocks * down, axis=0)
    resampled = np.fft.irfft(spectrum, blocks * up, axis=0) * (up / down)
    return resampled[: math.ceil(len(data) * up / down)].astype(np.float32)


def synthesize(name: str, samplerate: int) -> np.ndarray:
    """Create one of the built-in sounds."""
    mono = BUILTIN[name](samplerate)
    fade = min(len(mono), samplerate // 100)
    mono[-fade:] *= np.linspace(1, 0, fade)
    return np.repeat(mono.astype(np.float32)[:, None], 2, axis=1)


def _time(seconds: float, rate: int) -> np.ndarray:
    return np.arange(int(seconds * rate)) / rate


def _decay(t: np.ndarray, seconds: float) -> np.ndarray:
    """Exponential decay, starting at t=0 and silent before."""
    return np.where(t >= 0, np.exp(-np.maximum(t, 0) / seconds), 0)


def _peak(signal: np.ndarray, level: float) -> np.ndarray:
    return signal * (level / np.abs(signal).max())


def _band(signal: np.ndarray, rate: int, low: float, high: float) -> np.ndarray:
    """Band-pass filter with a second-order roll-off on both sides."""
    f = np.fft.rfftfreq(len(signal), 1 / rate)
    f[0] = 1e-9
    response = 1 / np.sqrt((1 + (low / f) ** 4) * (1 + (f / high) ** 4))
    return _peak(np.fft.irfft(np.fft.rfft(signal) * response, len(signal)), 1)


def _noise(t: np.ndarray, rate: int, low: float, high: float) -> np.ndarray:
    # A fixed seed gives the same sound on every start.
    return _band(np.random.default_rng(808).standard_normal(len(t)), rate, low, high)


def _metal(t: np.ndarray, rate: int, low: float, high: float) -> np.ndarray:
    squares = sum(np.sign(np.sin(2 * np.pi * f * t)) for f in METAL_FREQUENCIES)
    return _band(squares, rate, low, high)


def _sweep(t: np.ndarray, rate: int, start: float, end: float, seconds: float) -> np.ndarray:
    """Sine wave whose pitch drops from `start` to `end` Hz."""
    frequency = end + (start - end) * _decay(t, seconds)
    return np.sin(2 * np.pi * np.cumsum(frequency) / rate)


def _kick(rate: int) -> np.ndarray:
    t = _time(0.6, rate)
    body = _sweep(t, rate, 190, 48, 0.035) * _decay(t, 0.14)
    click = _noise(t, rate, 1000, 6000) * _decay(t, 0.003)
    return _peak(body + 0.3 * click, 0.95)


def _snare(rate: int) -> np.ndarray:
    t = _time(0.4, rate)
    body = _sweep(t, rate, 290, 180, 0.02) * _decay(t, 0.06)
    rattle = _noise(t, rate, 1200, 9000) * _decay(t, 0.08)
    return _peak(0.6 * body + rattle, 0.8)


def _clap(rate: int) -> np.ndarray:
    t = _time(0.4, rate)
    bursts = sum(_decay(t - start, 0.004) for start in (0, 0.011, 0.022))
    envelope = bursts + 0.8 * _decay(t - 0.032, 0.07)
    return _peak(_noise(t, rate, 900, 4000) * envelope, 0.75)


def _rim(rate: int) -> np.ndarray:
    t = _time(0.1, rate)
    tones = np.sin(2 * np.pi * 1700 * t) + 0.7 * np.sin(2 * np.pi * 480 * t)
    return _peak(tones * _decay(t, 0.009), 0.7)


def _tom(pitch: float) -> Callable[[int], np.ndarray]:
    def tom(rate: int) -> np.ndarray:
        t = _time(0.7, rate)
        body = _sweep(t, rate, pitch * 1.7, pitch, 0.04) * _decay(t, 0.16)
        stick = _noise(t, rate, 800, 4000) * _decay(t, 0.006)
        return _peak(body + 0.15 * stick, 0.8)

    return tom


def _hihat(seconds: float) -> Callable[[int], np.ndarray]:
    def hihat(rate: int) -> np.ndarray:
        t = _time(seconds * 7, rate)
        body = _metal(t, rate, 8000, 16000) + 0.6 * _noise(t, rate, 8000, 16000)
        return _peak(body * _decay(t, seconds), 0.45)

    return hihat


def _crash(rate: int) -> np.ndarray:
    t = _time(3.0, rate)
    body = _metal(t, rate, 5000, 14000) + 1.5 * _noise(t, rate, 3500, 14000)
    return _peak(body * (_decay(t, 0.6) + 0.6 * _decay(t, 0.05)), 0.6)


def _ride(rate: int) -> np.ndarray:
    t = _time(2.0, rate)
    wash = _metal(t, rate, 6000, 14000) + 0.3 * _noise(t, rate, 6000, 14000)
    ping = np.sin(2 * np.pi * 3150 * t) + 0.6 * np.sin(2 * np.pi * 4730 * t)
    return _peak(wash * _decay(t, 0.45) + 0.4 * ping * _decay(t, 0.12), 0.45)


def _cowbell(rate: int) -> np.ndarray:
    t = _time(0.5, rate)
    tones = np.sign(np.sin(2 * np.pi * 540 * t)) + np.sign(np.sin(2 * np.pi * 800 * t))
    body = _band(tones, rate, 600, 3500)
    return _peak(body * (_decay(t, 0.012) + 0.5 * _decay(t, 0.1)), 0.55)


BUILTIN: dict[str, Callable[[int], np.ndarray]] = {
    "kick": _kick,
    "snare": _snare,
    "closed-hat": _hihat(0.035),
    "open-hat": _hihat(0.2),
    "low-tom": _tom(85),
    "mid-tom": _tom(120),
    "high-tom": _tom(170),
    "clap": _clap,
    "crash": _crash,
    "ride": _ride,
    "rim": _rim,
    "cowbell": _cowbell,
}
