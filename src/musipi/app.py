"""Connects controller, sounds and audio output."""

import gc
import logging
import time
from collections.abc import Mapping, Sequence

import numpy as np

from musipi import lights, sounds
from musipi.audio import AudioError, AudioOutput
from musipi.config import Config, Pad
from musipi.engine import Engine
from musipi.midi import MidiInput, note_on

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


class PadController:
    """Translates pad hits into calls to the engine."""

    def __init__(
        self, engine: Engine, pads: Mapping[int, Pad], pad_sounds: Mapping[int, np.ndarray]
    ) -> None:
        self._engine = engine
        self._pads = {pad.note: (number, pad) for number, pad in pads.items()}
        self._sounds = pad_sounds

    def handle(self, message: Sequence[int]) -> None:
        hit = note_on(message)
        if hit is None:
            return
        note, velocity = hit
        if note not in self._pads:
            log.info("No pad uses note %d, run `musipi learn` to set up the pads", note)
            return
        number, pad = self._pads[note]
        if pad.action is not None:
            self._perform(pad.action)
        elif number in self._sounds:
            gain = pad.gain * (velocity / 127) ** 1.5
            self._engine.trigger(self._sounds[number], gain, pad.choke)

    def _perform(self, action: str) -> None:
        match action:
            case "volume-down":
                log.info("Volume %.0f%%", self._engine.change_volume(-VOLUME_STEP) * 100)
            case "volume-up":
                log.info("Volume %.0f%%", self._engine.change_volume(VOLUME_STEP) * 100)
            case "stop":
                self._engine.stop_all()
            case "record":
                log.info("Recording is not available yet, see docs/loop-station.md")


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
    controller = PadController(engine, config.pads, load_sounds(config))
    midi = MidiInput(config.midi.device, controller.handle, lambda: light_pads(config.pads))
    # Exempt everything loaded so far from garbage collection to keep its pauses short.
    gc.collect()
    gc.freeze()
    try:
        with AudioOutput(config.audio, engine) as output:
            _supervise(output, midi)
    finally:
        midi.close()


def _supervise(output: AudioOutput, midi: MidiInput) -> None:
    underruns, realtime = 0, None
    while output.active:
        midi.poll()
        if output.realtime is not realtime:
            realtime = output.realtime
            if not realtime:
                log.info("Playing without realtime priority, see the README if you hear dropouts")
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
