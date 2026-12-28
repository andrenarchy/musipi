"""Connects controller, sounds and audio output."""

import gc
import logging
import time
from collections.abc import Mapping, Sequence

import numpy as np

from musipi import sounds
from musipi.audio import AudioError, AudioInput, AudioOutput
from musipi.config import Config, Pad
from musipi.engine import Engine
from musipi.lights import Color, Lights
from musipi.looper import Looper, State
from musipi.midi import MidiInput, note_off, note_on
from musipi.sampling import Sampler

log = logging.getLogger(__name__)

OFF: Color = (0, 0, 0)
WHITE: Color = (250, 250, 250)
RED: Color = (250, 0, 0)
DARK_RED: Color = (40, 0, 0)
ORANGE: Color = (250, 80, 0)
YELLOW: Color = (250, 220, 0)
GREEN: Color = (0, 250, 0)
CYAN: Color = (0, 160, 160)
DARK_CYAN: Color = (0, 30, 30)
VIOLET: Color = (90, 0, 250)
PINK: Color = (250, 0, 120)

VOLUME_STEP = 0.05
TICK_SECONDS = 0.02
POLL_SECONDS = 0.5

# Holding the stop pad for this long deletes the loop.
HOLD_SECONDS = 1.0

BLINK_SECONDS = 0.5  # on and off once
FLASH_SECONDS = 0.1  # at the start of the loop
RESULT_SECONDS = 0.8  # for showing what became of a recording


class PadController:
    """Translates pad hits into calls to the engine and the sampler."""

    def __init__(
        self,
        engine: Engine,
        pads: Mapping[int, Pad],
        pad_sounds: Mapping[int, np.ndarray],
        sampler: Sampler | None = None,
    ) -> None:
        self._engine = engine
        self._pads = dict(pads)
        self._numbers = {pad.note: number for number, pad in pads.items()}
        self._sounds = dict(pad_sounds)
        self._sampler = sampler
        self._sampling: int | None = None  # the pad that is being recorded onto
        self._results: dict[int, tuple[Color, float]] = {}  # to show on pads, and until when
        self._replaced: list[tuple[int, Pad, np.ndarray | None]] = []  # by samples, for undo
        self._held: dict[str, float] = {}  # actions of the pads held down, and since when

    def handle(self, message: Sequence[int]) -> None:
        hit = note_on(message)
        if hit is None:
            pad = self._pads.get(self._numbers.get(note_off(message)))
            if pad is not None and pad.action is not None:
                self._release(pad.action)
            return
        note, velocity = hit
        if note not in self._numbers:
            log.info("No pad uses note %d, run `musipi learn` to set up the pads", note)
            return
        number = self._numbers[note]
        pad = self._pads[number]
        if pad.action is not None:
            self._press(pad.action)
        elif "volume" in self._held:
            self._set_volume(self._level(number))
        elif self._ready_to_sample():
            if self._sampler.start(number):
                self._sampling = number
        elif number in self._sounds:
            gain = pad.gain * (velocity / 127) ** 1.5
            self._engine.trigger(self._sounds[number], gain, pad.choke)

    def tick(self) -> None:
        """Do what depends on how long a pad is held. Has to be called regularly."""
        pressed = self._held.get("stop")
        if pressed is not None and time.monotonic() - pressed >= HOLD_SECONDS:
            self._held.pop("stop", None)
            self._engine.delete_loop()
        if self._sampling is not None and self._sampler.full:
            self._finish_sampling()

    def reset(self) -> None:
        """Forget which pads are held, because a new controller doesn't tell about their release."""
        self._held.clear()
        self._cancel_sampling()

    def _press(self, action: str) -> None:
        match action:
            case "volume-down":
                self._set_volume(self._engine.volume - VOLUME_STEP)
            case "volume-up":
                self._set_volume(self._engine.volume + VOLUME_STEP)
            case "record":
                self._engine.record()
            case "mic" if not self._microphone_connected():
                log.info("There is no microphone. Connect one and restart musipi")
            case "stop" if self._sampling is not None:
                self._cancel_sampling()
                return  # the loop must not be deleted if stop is held for longer
            case "stop" if "mic" in self._held and self._sampler is not None:
                self._sampler.undo(self._restore_sound)
                return
            case "stop" if "record" in self._held:
                self._engine.undo()
                return
            case "stop":
                self._engine.play_or_stop()
        self._held[action] = time.monotonic()

    def _release(self, action: str) -> None:
        self._held.pop(action, None)
        if action == "mic":
            self._finish_sampling()

    def _ready_to_sample(self) -> bool:
        return "mic" in self._held and self._sampling is None and self._microphone_connected()

    def _microphone_connected(self) -> bool:
        return self._sampler is not None and self._sampler.available

    def _finish_sampling(self) -> None:
        if self._sampling is not None:
            self._sampling = None
            self._sampler.finish(self._use_sample, self._show_result)

    def _cancel_sampling(self) -> None:
        if self._sampling is not None:
            self._sampling = None
            self._sampler.cancel()

    def _set_volume(self, volume: float) -> None:
        self._engine.set_volume(volume)
        log.info("Volume %.0f%%", self._engine.volume * 100)

    def _level(self, number: int) -> float:
        """The volume that a pad stands for while the volume pad is held."""
        drums = sorted(other for other, pad in self._pads.items() if pad.action is None)
        return (drums.index(number) + 1) / len(drums)

    def colors(self) -> dict[int, Color]:
        """What the pads look like at the moment, by note."""
        return {pad.note: self._color(number, pad) for number, pad in self._pads.items()}

    def _color(self, number: int, pad: Pad) -> Color:
        now, state = time.monotonic(), self._engine.looper.state
        match pad.action:
            case None:
                return self._drum_color(number, now)
            case "record" if state is State.READY:
                return RED if now % BLINK_SECONDS < BLINK_SECONDS / 2 else OFF
            case "record" if state is State.RECORDING:
                return RED
            case "record" if state is State.ADDING:
                return YELLOW
            case "record":
                return DARK_RED
            case "mic":
                return DARK_RED if self._microphone_connected() else OFF
            case "stop" if state is State.EMPTY:
                return OFF
            case "stop" if state is State.STOPPED:
                return GREEN
            case "stop":
                return WHITE if self._loop_has_just_started() else ORANGE
            case "volume-down":
                return DARK_CYAN
            case _:
                return CYAN

    def _drum_color(self, number: int, now: float) -> Color:
        result, until = self._results.get(number, (OFF, 0.0))
        if number == self._sampling:
            return RED
        if "volume" in self._held:
            return CYAN if self._level(number) <= self._engine.volume + 0.001 else DARK_CYAN
        if now < until:
            return result
        return PINK if self._ready_to_sample() else VIOLET

    def _loop_has_just_started(self) -> bool:
        looper = self._engine.looper
        if looper.state not in (State.PLAYING, State.ADDING):
            return False
        flash = min(FLASH_SECONDS * self._engine.samplerate, looper.length / 4)
        return looper.position < flash

    # Called by the sampler, one after the other

    def _show_result(self, number: int, saved: bool) -> None:
        self._results[number] = GREEN if saved else ORANGE, time.monotonic() + RESULT_SECONDS

    def _use_sample(self, number: int, name: str, sound: np.ndarray) -> None:
        self._replaced.append((number, self._pads[number], self._sounds.get(number)))
        self._sounds[number] = sound
        self._pads[number] = Pad(note=self._pads[number].note, sound=name)

    def _restore_sound(self) -> tuple[int, Pad] | None:
        """Give the last pad that was sampled onto its previous sound back."""
        if not self._replaced:
            return None
        number, pad, sound = self._replaced.pop()
        self._pads[number] = pad
        if sound is None:
            del self._sounds[number]
        else:
            self._sounds[number] = sound
        self._show_result(number, True)
        return number, pad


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


def run(config: Config) -> None:
    """Play until interrupted. Raises AudioError if the audio output goes away."""
    engine = Engine(config.audio.samplerate, config.audio.volume)
    sampler = _open_sampler(config)
    controller = PadController(engine, config.pads, load_sounds(config), sampler)
    lights = Lights()

    def on_connect() -> None:
        controller.reset()
        lights.connect(controller.colors())

    midi = MidiInput(config.midi.device, controller.handle, on_connect)
    # Exempt everything loaded so far from garbage collection to keep its pauses short.
    gc.collect()
    gc.freeze()
    try:
        with AudioOutput(config.audio, engine) as output:
            _supervise(output, midi, controller, lights, engine.looper)
    finally:
        midi.close()
        lights.close()
        if sampler is not None:
            sampler.close()


def _open_sampler(config: Config) -> Sampler | None:
    try:
        return Sampler(AudioInput(config.audio), config)
    except AudioError as error:
        log.info("Sampling is off: %s", error)
        return None


def _supervise(
    output: AudioOutput,
    midi: MidiInput,
    controller: PadController,
    lights: Lights,
    looper: Looper,
) -> None:
    underruns, realtime, loop, next_poll = 0, None, looper.state, 0.0
    while output.active:
        controller.tick()
        if midi.port is not None:
            lights.show(controller.colors())
        if looper.state is not loop:
            loop = looper.state
            log.info("Loop: %s", loop.value)
        if time.monotonic() >= next_poll:
            next_poll = time.monotonic() + POLL_SECONDS
            midi.poll()
            if output.realtime is not realtime:
                realtime = output.realtime
                if not realtime:
                    log.info(
                        "Playing without realtime priority, see the README if you hear dropouts"
                    )
            _warn_about_dropouts(output.underruns - underruns)
            underruns = output.underruns
        time.sleep(TICK_SECONDS)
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
