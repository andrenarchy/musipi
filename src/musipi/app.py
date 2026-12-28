"""Connects controller, sounds and audio output."""

import gc
import logging
import time
from collections.abc import Mapping, Sequence

import numpy as np

from musipi.audio import AudioError, AudioInput, AudioOutput
from musipi.config import Config, Pad
from musipi.engine import Engine
from musipi.lights import Color, Lights
from musipi.looper import Looper, State
from musipi.midi import MidiInput, note_off, note_on
from musipi.recording import Recording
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

# The pad that records, by the state of the loop.
ACTIVE = {State.RECORDING: RED, State.ADDING: YELLOW}

VOLUME_STEP = 0.05
TICK_SECONDS = 0.02
POLL_SECONDS = 0.5

# After holding the stop pad for this long, other pads undo things, then a warning is shown, and
# finally the loop is deleted.
UNDO_SECONDS = 1.0
WARNING_SECONDS = 3.0
DELETE_SECONDS = 5.0

# Tapping the mic pad to end a recording has no effect if the round has just ended by itself.
GRACE_SECONDS = 0.5

# A pad that is released within this time was only tapped.
TAP_SECONDS = 0.3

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
        sampler: Sampler,
    ) -> None:
        self._engine = engine
        self._pads = dict(pads)
        self._numbers = {pad.note: number for number, pad in pads.items()}
        self._sounds = dict(pad_sounds)
        self._sampler = sampler
        self._sampling: int | None = None  # the pad that is being recorded onto
        self._results: dict[int, tuple[Color, float]] = {}  # to show on pads, and until when
        self._recordings: list[Recording] = []  # for the loop, until they are done
        self._just_started: Recording | None = None  # by the mic pad that is still held
        self._start_on_release = False
        self._stop_on_release = False
        self._undone = False  # whether something was undone since the stop pad is held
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
        if self._ready_to_undo():
            self._undo(number, pad)
        elif pad.action is not None:
            self._press(pad.action)
        elif "volume" in self._held:
            self._set_volume(self._level(number))
        elif self._ready_to_sample():
            self._take_back_recording()
            if self._sampler.start(number):
                self._sampling = number
        elif number in self._sounds:
            gain = pad.gain * (velocity / 127) ** 1.5
            self._engine.trigger(self._sounds[number], gain, pad.choke)

    def tick(self) -> None:
        """Do what depends on how long a pad is held. Has to be called regularly."""
        if self._held_for("stop") >= DELETE_SECONDS and not self._undone:
            self._held.pop("stop", None)
            self._engine.delete_loop()
        if self._sampling is not None and self._sampler.full:
            self._finish_sampling()
        for recording in list(self._recordings):
            if recording.done or not self._microphone_connected():
                self._recordings.remove(recording)
                self._check_recording(recording)

    def reset(self) -> None:
        """Forget which pads are held, because a new controller doesn't tell about their release."""
        self._held.clear()
        self._just_started, self._start_on_release = None, False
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
            case "mic":
                self._press_mic()
            case "stop" if self._sampling is not None:
                self._cancel_sampling()
                return  # holding stop for longer has no meaning here
            case "stop":
                self._undone = False
                # The first layer defines the length of the loop, so it has to end right now.
                # Otherwise, stop could also be held to undo something while the loop plays.
                first = self._engine.looper.state in (State.READY, State.RECORDING)
                self._stop_on_release = not first
                if first:
                    self._engine.play_or_stop()
        self._held[action] = time.monotonic()

    def _release(self, action: str) -> None:
        seconds = self._held_for(action)
        if self._held.pop(action, None) is None:
            return
        if action == "stop" and self._stop_on_release and seconds < UNDO_SECONDS:
            self._engine.play_or_stop()
        if action == "mic":
            self._finish_sampling()
            if self._start_on_release and seconds < TAP_SECONDS:
                self._start_recording()
            self._just_started, self._start_on_release = None, False

    def _held_for(self, action: str) -> float:
        """For how many seconds a pad with this action has been held, 0 if it isn't."""
        now = time.monotonic()
        return now - self._held.get(action, now)

    def _ready_to_undo(self) -> bool:
        return self._held_for("stop") >= UNDO_SECONDS

    def _can_undo(self, pad: Pad) -> bool:
        if pad.action in ("record", "mic"):
            return bool(self._engine.looper.layers)
        return pad.original is not None

    def _undo(self, number: int, pad: Pad) -> None:
        self._undone = True
        if not self._can_undo(pad):
            return
        if pad.action is None:
            self._sampler.restore(number, self._change_pad, self._show_result)
        else:
            log.info("Removing the last layer")
            self._engine.undo()
            self._show_result(number, True)

    def _press_mic(self) -> None:
        looper = self._engine.looper
        if looper.recording is not None:
            self._engine.finish_recording()
        elif looper.since_full_round < GRACE_SECONDS * self._engine.samplerate:
            pass
        elif looper.state is State.STOPPED:
            # The loop must stay silent if the pad is held for sampling.
            self._start_on_release = True
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        self._just_started = self._sampler.capture()
        self._recordings.append(self._just_started)
        self._engine.capture(self._just_started)

    def _take_back_recording(self) -> None:
        """The mic pad is used for something else, so pressing it didn't mean the loop."""
        if self._just_started is not None:
            self._engine.discard(self._just_started)
        self._just_started, self._start_on_release = None, False

    def _check_recording(self, recording: Recording) -> None:
        if recording.cancelled:
            return
        if recording.silent:
            log.info("Heard nothing for the loop")
            self._engine.discard(recording)
        else:
            log.info("Added %.1f s from the microphone to the loop", recording.seconds)
        for number, pad in self._pads.items():
            if pad.action == "mic":
                self._show_result(number, not recording.silent)

    def _ready_to_sample(self) -> bool:
        return "mic" in self._held and self._sampling is None and self._microphone_connected()

    def _microphone_connected(self) -> bool:
        return self._sampler.available

    def _finish_sampling(self) -> None:
        if self._sampling is not None:
            self._sampling = None
            self._sampler.finish(self._change_pad, self._show_result)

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
        if self._ready_to_undo():
            return self._undo_color(number, pad, now)
        recording = self._engine.looper.recording is not None  # from the microphone
        match pad.action:
            case None:
                return self._drum_color(number, now)
            case "record" if state is State.READY:
                return _blinking(RED, now)
            case "mic" if not self._microphone_connected():
                return OFF
            case "record" | "mic" if recording == (pad.action == "mic") and state in ACTIVE:
                return ACTIVE[state]
            case "mic":
                return self._result(number, now) or DARK_RED
            case "record":
                return DARK_RED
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
        if number == self._sampling:
            return RED
        if "volume" in self._held:
            return CYAN if self._level(number) <= self._engine.volume + 0.001 else DARK_CYAN
        # Short taps on the mic pad have another meaning.
        pink = self._held_for("mic") >= TAP_SECONDS and self._ready_to_sample()
        return self._result(number, now) or (PINK if pink else VIOLET)

    def _undo_color(self, number: int, pad: Pad, now: float) -> Color:
        exists = self._engine.looper.state is not State.EMPTY
        if exists and not self._undone and self._held_for("stop") >= WARNING_SECONDS:
            return _blinking(RED, now)
        return self._result(number, now) or (PINK if self._can_undo(pad) else OFF)

    def _result(self, number: int, now: float) -> Color | None:
        color, until = self._results.get(number, (OFF, 0.0))
        return color if now < until else None

    def _loop_has_just_started(self) -> bool:
        looper = self._engine.looper
        if looper.state not in (State.PLAYING, State.ADDING):
            return False
        flash = min(FLASH_SECONDS * self._engine.samplerate, looper.length / 4)
        return looper.position < flash

    # Called by the sampler, one after the other

    def _show_result(self, number: int, saved: bool) -> None:
        self._results[number] = GREEN if saved else ORANGE, time.monotonic() + RESULT_SECONDS

    def _change_pad(self, number: int, pad: Pad, sound: np.ndarray | None) -> None:
        if sound is None:
            self._sounds.pop(number, None)
        else:
            self._sounds[number] = sound
        self._pads[number] = pad


def _blinking(color: Color, now: float) -> Color:
    return color if now % BLINK_SECONDS < BLINK_SECONDS / 2 else OFF


def load_sounds(config: Config) -> dict[int, np.ndarray]:
    """The sound of each pad. A file that can't be loaded silences only its own pad."""
    loaded = {}
    for number, pad in config.pads.items():
        if pad.sound is None:
            continue
        try:
            loaded[number] = config.load_sound(pad.sound)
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
        sampler.close()


def _open_sampler(config: Config) -> Sampler:
    try:
        return Sampler(AudioInput(config.audio), config)
    except AudioError as error:
        log.info("Sampling is off: %s", error)
        return Sampler(None, config)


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
