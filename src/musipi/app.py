"""Connects controller, sounds and audio output."""

import gc
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace

import numpy as np

from musipi import lights, sounds
from musipi.audio import AudioError, AudioInput, AudioOutput
from musipi.config import Config, Pad
from musipi.engine import Engine
from musipi.looper import Looper
from musipi.midi import MidiInput, note_off, note_on
from musipi.sampling import Sampler

log = logging.getLogger(__name__)

# Red, green and blue. The volume pads differ in brightness.
ACTION_COLORS: dict[str, lights.Color] = {
    "volume-down": (0, 40, 0),
    "volume-up": (0, 250, 0),
    "record": (250, 0, 0),
    "stop": (250, 160, 0),
}
DRUM_COLOR: lights.Color = (90, 0, 250)

VOLUME_STEP = 0.05
POLL_SECONDS = 0.5

# Holding the stop pad for this long deletes the loop.
HOLD_SECONDS = 1.0

# A pad hit after holding the record pad for this long gets a new sound. When it is hit
# earlier, it is part of the music: the end of a loop is often also the first hit of the next.
SAMPLE_HOLD_SECONDS = 0.5


class PadController:
    """Translates pad hits into calls to the engine."""

    def __init__(
        self,
        engine: Engine,
        pads: Mapping[int, Pad],
        pad_sounds: Mapping[int, np.ndarray],
        sampler: Sampler | None = None,
    ) -> None:
        self._engine = engine
        self._pads = {pad.note: (number, pad) for number, pad in pads.items()}
        self._sounds = dict(pad_sounds)
        self._sampler = sampler
        self._sampling = False
        self._held: dict[str, float] = {}  # actions of the pads held down, and since when
        self._played = False  # whether a sound was played since record was pressed

    def handle(self, message: Sequence[int]) -> None:
        hit = note_on(message)
        if hit is None:
            _, pad = self._pads.get(note_off(message), (None, None))
            if pad is not None and pad.action is not None:
                self._release(pad.action)
            return
        note, velocity = hit
        if note not in self._pads:
            log.info("No pad uses note %d, run `musipi learn` to set up the pads", note)
            return
        number, pad = self._pads[note]
        if pad.action is not None:
            self._press(pad.action)
        elif self._sampler is not None and self._record_held():
            self._engine.cancel_record()
            self._sampler.start(number)
            self._sampling = self._played = True
        else:
            self._played = True
            if number in self._sounds:
                gain = pad.gain * (velocity / 127) ** 1.5
                self._engine.trigger(self._sounds[number], gain, pad.choke)

    def _record_held(self) -> bool:
        """Whether the record pad is held on purpose, not just pressed while playing."""
        pressed = self._held.get("record")
        held_long = pressed is not None and time.monotonic() - pressed >= SAMPLE_HOLD_SECONDS
        return held_long and not self._played

    def _use_sample(self, number: int, name: str, sound: np.ndarray) -> None:
        self._sounds[number] = sound
        for note, (other, pad) in self._pads.items():
            if other == number:
                self._pads[note] = number, replace(pad, sound=name, gain=1.0, choke=None)

    def _press(self, action: str) -> None:
        match action:
            case "volume-down":
                log.info("Volume %.0f%%", self._engine.change_volume(-VOLUME_STEP) * 100)
            case "volume-up":
                log.info("Volume %.0f%%", self._engine.change_volume(VOLUME_STEP) * 100)
            case "stop" if self._sampling:
                self._sampling = False
                self._sampler.cancel()
                return
            case "stop" if "record" in self._held:
                self._engine.undo()
                return  # don't delete the loop if stop is held for longer
            case "stop":
                self._engine.stop()
            case "record":
                self._engine.record()
                self._played = False
        self._held[action] = time.monotonic()

    def _release(self, action: str) -> None:
        pressed = self._held.pop(action, None)
        held_long = pressed is not None and time.monotonic() - pressed >= HOLD_SECONDS
        if action == "stop" and held_long:
            self._engine.delete_loop()
        if action == "record" and self._sampling:
            self._sampling = False
            self._sampler.finish(self._use_sample)


def load_sounds(config: Config) -> dict[int, np.ndarray]:
    """The sound of each pad. A file that can't be loaded silences only its own pad."""
    loaded = {}
    for number, pad in config.pads.items():
        if pad.sound is None:
            continue
        path = config.sound_path(pad.sound)
        try:
            if path is None:
                loaded[number] = sounds.synthesize(pad.sound, config.audio.samplerate)
            else:
                loaded[number] = sounds.load(path, config.audio.samplerate)
        except (OSError, ValueError, RuntimeError) as error:
            log.error("Pad %d stays silent: %s", number, error)
    return loaded


def light_pads(pads: Mapping[int, Pad]) -> None:
    """Show by color what the pads do, if the controller supports it."""
    colors = {pad.note: ACTION_COLORS.get(pad.action, DRUM_COLOR) for pad in pads.values()}
    try:
        lights.set_colors(colors)
    except lights.LightsError as error:
        log.warning("Could not set the pad colors: %s", error)


def run(config: Config) -> None:
    """Play until interrupted. Raises AudioError if the audio output goes away."""
    engine = Engine(config.audio.samplerate, config.audio.volume)
    sampler = _open_sampler(config)
    controller = PadController(engine, config.pads, load_sounds(config), sampler)
    midi = MidiInput(config.midi.device, controller.handle, lambda: light_pads(config.pads))
    # Exempt everything loaded so far from garbage collection to keep its pauses short.
    gc.collect()
    gc.freeze()
    try:
        with AudioOutput(config.audio, engine) as output:
            _supervise(output, midi, engine.looper)
    finally:
        midi.close()
        if sampler is not None:
            sampler.close()


def _open_sampler(config: Config) -> Sampler | None:
    try:
        return Sampler(AudioInput(config.audio), config)
    except AudioError as error:
        log.info("Sampling is off: %s", error)
        return None


def _supervise(output: AudioOutput, midi: MidiInput, looper: Looper) -> None:
    underruns, realtime, loop = 0, None, looper.state
    while output.active:
        midi.poll()
        if output.realtime is not realtime:
            realtime = output.realtime
            if not realtime:
                log.info("Playing without realtime priority, see the README if you hear dropouts")
        if looper.state is not loop:
            loop = looper.state
            log.info("Loop: %s", loop.value)
        _warn_about_dropouts(output.underruns - underruns)
        underruns = output.underruns
        time.sleep(POLL_SECONDS)
    raise AudioError("The audio output stopped unexpectedly")


def _warn_about_dropouts(count: int) -> None:
    if count > 0:
        log.warning(
            "%d audio dropouts, increase latency in the [audio] section of the configuration", count
        )


def demo(config: Config) -> None:
    """Play the sound of every pad once, without needing a controller."""
    engine = Engine(config.audio.samplerate, config.audio.volume)
    loaded = load_sounds(config)
    with AudioOutput(config.audio, engine) as output:
        for number, sound in sorted(loaded.items()):
            pad = config.pads[number]
            print(f"Pad {number:2}: {pad.sound}")
            engine.trigger(sound, pad.gain, pad.choke)
            time.sleep(0.6)
        time.sleep(1)
        _warn_about_dropouts(output.underruns)
