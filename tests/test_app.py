import itertools

import numpy as np
import pytest

from musipi import app, config
from musipi.app import PadController
from musipi.config import ACTIONS, Pad
from musipi.engine import Engine
from musipi.looper import State
from musipi.recording import Recording

PADS = {
    1: Pad(note=36, sound="kick"),
    2: Pad(note=37, sound="snare", gain=0.5, choke="x"),
    3: Pad(note=38, sound="missing.wav"),
    11: Pad(note=52, action="volume"),
    12: Pad(note=53, action="mic"),
    13: Pad(note=48, action="volume-down"),
    14: Pad(note=49, action="volume-up"),
    15: Pad(note=50, action="record"),
    16: Pad(note=51, action="stop"),
}
SOUNDS = {number: np.full((48000, 2), 0.1, dtype=np.float32) for number in (1, 2)}


@pytest.fixture
def engine():
    return Engine(volume=0.5)


@pytest.fixture
def hit(engine):
    controller = PadController(engine, PADS, SOUNDS)

    def hit(note, velocity=127):
        controller.handle([0x90, note, velocity])
        engine.render(np.zeros((256, 2), dtype=np.float32))
        return [voice for voice in engine.voices if voice.faded is None]

    return hit


def test_pads_play_their_sound(hit):
    (voice,) = hit(36)
    assert voice.hit.sound is SOUNDS[1]
    assert voice.hit.gain == 1
    voice = hit(37)[-1]
    assert (voice.hit.sound is SOUNDS[2], voice.hit.gain, voice.hit.choke) == (True, 0.5, "x")


def test_velocity_controls_loudness(hit):
    gains = [hit(36, velocity)[-1].hit.gain for velocity in (1, 64, 127)]
    assert 0 < gains[0] < gains[1] < gains[2] == 1


def test_unknown_and_silent_pads_do_nothing(hit):
    assert hit(99) == hit(38) == []


def test_control_pads(hit, engine):
    hit(49)
    assert engine.volume == 0.55
    hit(48)
    hit(48)
    assert engine.volume == 0.45
    assert len(hit(36)) == 1
    assert hit(51) == []


@pytest.fixture
def pads(engine, monkeypatch):
    """Presses and releases pads, with a clock that only moves when told to."""

    class Pads:
        now = 0.0
        controller = PadController(engine, PADS, SOUNDS)

        def send(self, *message):
            self.controller.handle(message)
            return self.render()

        def press(self, note):
            return self.send(0x99, note, 100)

        def release(self, note):
            return self.send(0x89, note, 0)

        def wait(self, seconds):
            self.now += seconds
            self.controller.tick()
            return self.render()

        def render(self):
            engine.render(np.zeros((256, 2), dtype=np.float32))
            return engine.looper.state

        def tap(self, note):
            self.press(note)
            return self.release(note)

    pads = Pads()
    monkeypatch.setattr(app.time, "monotonic", lambda: pads.now)
    return pads


KICK, SNARE, SILENT, RECORD, STOP, VOLUME, MIC = 36, 37, 38, 50, 51, 52, 53


def test_record_and_stop_pads(pads, engine):
    assert pads.tap(RECORD) is State.READY
    assert pads.tap(KICK) is State.RECORDING
    assert pads.tap(RECORD) is State.PLAYING
    assert pads.tap(RECORD) is State.ADDING
    pads.tap(KICK)
    assert pads.tap(RECORD) is State.PLAYING
    assert len(engine.looper.layers) == 2
    assert pads.tap(STOP) is State.STOPPED
    assert pads.tap(STOP) is State.PLAYING
    pads.tap(STOP)
    assert pads.tap(RECORD) is State.ADDING


def test_holding_record_and_pressing_stop_undoes(pads, engine):
    for note in (RECORD, KICK, RECORD, RECORD, KICK, RECORD):
        pads.tap(note)
    pads.press(RECORD)
    pads.press(STOP)
    pads.wait(5)  # holding stop for long must not delete the loop here
    pads.release(STOP)
    assert pads.release(RECORD) is State.PLAYING
    assert len(engine.looper.layers) == 1
    assert pads.tap(STOP) is State.STOPPED  # record is not held any more


@pytest.mark.parametrize("taps", [0, 1])  # while the loop is playing, and while it is stopped
def test_holding_stop_deletes_the_loop(pads, taps):
    for note in (RECORD, KICK, RECORD) + (STOP,) * taps:
        pads.tap(note)
    pads.press(STOP)
    assert pads.wait(0.9) is not State.EMPTY
    assert pads.wait(0.2) is State.EMPTY  # without letting go
    pads.tap(RECORD)
    assert pads.wait(5) is State.READY


def test_velocity_zero_is_a_release(pads):
    for note in (RECORD, KICK, RECORD):
        pads.tap(note)
    pads.press(STOP)
    pads.send(0x99, STOP, 0)
    assert pads.wait(5) is State.STOPPED


def test_drum_pads_are_a_level_bar_while_volume_is_held(pads, engine):
    pads.tap(RECORD)
    pads.press(VOLUME)
    for note, volume in ((KICK, 0.333), (SILENT, 1.0), (SNARE, 0.667)):
        assert pads.tap(note) is State.READY  # neither played nor recorded
        assert engine.volume == volume
    assert engine.voices == []
    pads.release(VOLUME)
    pads.tap(KICK)
    assert (engine.volume, len(engine.voices)) == (0.667, 1)


class FakeSampler:
    available, full = True, False

    def __init__(self):
        self.events = []

    def start(self, number):
        self.events.append(number)
        return True

    def capture(self):
        self.captured = Recording(48000, 48000)
        return self.captured

    def cancel(self):
        self.events.append("cancel")

    def finish(self, use, report):
        self.events.append("finish")
        self.use, self.report = use, report

    def undo(self, restore):
        self.events.append("undo")
        self.restored = restore()


@pytest.fixture
def sampler(pads, engine):
    sampler = FakeSampler()
    pads.controller = PadController(engine, PADS, SOUNDS, sampler)
    return sampler


NEW = np.full((48000, 2), 0.2, dtype=np.float32)


def test_holding_mic_and_hitting_a_pad_samples(pads, engine, sampler):
    pads.press(MIC)
    pads.tap(SNARE)
    assert engine.voices == []
    pads.tap(KICK)  # only the first pad is sampled onto
    assert len(engine.voices) == 1
    pads.release(MIC)
    assert sampler.events == [2, "finish"]

    sampler.use(2, "samples/sample-001.wav", NEW)
    pads.press(SNARE)
    hit = engine.voices[-1].hit
    assert (hit.sound is NEW, hit.choke) == (True, None)
    assert hit.gain > 0.5  # the old gain is gone, too


def test_samples_can_be_undone_one_by_one(pads, engine, sampler):
    for number, name in ((2, "a.wav"), (2, "b.wav"), (3, "c.wav")):
        pads.controller._use_sample(number, name, NEW)
    restored = []
    for _ in range(4):
        pads.press(MIC)
        pads.press(STOP)
        pads.wait(5)  # the loop is not deleted
        pads.release(STOP)
        pads.release(MIC)
        restored.append(sampler.restored)
    assert restored == [(3, PADS[3]), (2, Pad(note=37, sound="a.wav")), (2, PADS[2]), None]
    pads.tap(SILENT)
    assert engine.voices == []
    pads.press(SNARE)
    assert engine.voices[-1].hit.sound is SOUNDS[2]


def test_sampling_leaves_the_loop_alone(pads, engine, sampler):
    for note in (RECORD, KICK, RECORD):
        pads.tap(note)
    pads.press(MIC)
    assert pads.tap(SNARE) is State.PLAYING
    assert pads.release(MIC) is State.PLAYING
    assert len(engine.looper.layers) == 1


def test_stop_cancels_sampling(pads, engine, sampler):
    for note in (RECORD, KICK, RECORD):
        pads.tap(note)
    pads.press(MIC)
    pads.tap(SNARE)
    assert pads.tap(STOP) is State.PLAYING
    pads.tap(KICK)  # second try
    pads.release(MIC)
    assert sampler.events == [2, "cancel", 1, "finish"]


def test_without_a_microphone_every_hit_is_played(pads, engine):
    pads.press(MIC)
    assert pads.tap(KICK) is State.EMPTY
    assert len(engine.voices) == 1
    pads.tap(STOP)
    assert [voice for voice in engine.voices if voice.faded is None] == []


def hear(sampler, level=0.1, seconds=1):
    """Let the microphone hear something, and nothing after that."""
    recording = sampler.captured
    sound = np.full((int(48000 * seconds), 1), level, dtype=np.float32)
    recording.add(sound, recording.begin)
    recording.add(np.zeros((48000, 1), dtype=np.float32), recording.begin + seconds)


def test_tapping_mic_records_the_loop(pads, engine, sampler):
    assert pads.tap(MIC) is State.RECORDING
    assert lit(pads, MIC, RECORD, STOP) == ["RED", "DARK_RED", "ORANGE"]
    for _ in range(200):
        pads.render()
    assert pads.tap(MIC) is State.PLAYING
    hear(sampler)
    pads.wait(0)
    assert lit(pads, MIC) == "GREEN"
    pads.wait(1)
    assert lit(pads, MIC) == "DARK_RED"
    assert pads.tap(MIC) is State.ADDING
    assert lit(pads, MIC, RECORD) == ["YELLOW", "DARK_RED"]
    for _ in range(210):
        pads.render()
    assert engine.looper.state is State.PLAYING
    assert pads.tap(MIC) is State.PLAYING  # a moment too late, so it doesn't start another one
    for _ in range(100):
        pads.render()
    assert pads.tap(MIC) is State.ADDING
    assert pads.tap(RECORD) is State.ADDING
    assert lit(pads, MIC, RECORD) == ["DARK_RED", "YELLOW"]


def test_silence_does_not_become_a_layer(pads, engine, sampler):
    for note in (RECORD, KICK, RECORD, MIC, MIC):
        pads.tap(note)
    assert len(engine.looper.layers) == 2
    hear(sampler, level=0)
    pads.wait(0)
    assert lit(pads, MIC) == "ORANGE"
    assert len(engine.looper.layers) == 1


@pytest.mark.parametrize("other", [SNARE, STOP])  # sampling onto a pad, and undoing that
@pytest.mark.parametrize("loop", [(), (RECORD, KICK, RECORD), (RECORD, KICK, RECORD, STOP)])
def test_holding_mic_for_something_else_does_not_touch_the_loop(pads, engine, sampler, loop, other):
    for note in loop:
        pads.tap(note)
    before = engine.looper.state
    pads.press(MIC)
    if before is State.STOPPED:
        assert engine.looper.state is State.STOPPED  # silence is needed for sampling
    assert pads.tap(other) is before
    pads.release(MIC)
    assert pads.wait(5) is before
    assert len(engine.looper.layers) == (1 if loop else 0)
    assert engine.looper.recording is None


def test_mic_starts_a_stopped_loop_only_when_tapped(pads, engine, sampler):
    for note in (RECORD, KICK, RECORD, STOP):
        pads.tap(note)
    pads.press(MIC)
    pads.wait(1)
    assert pads.release(MIC) is State.STOPPED
    assert pads.tap(MIC) is State.ADDING
    assert engine.looper.recording is sampler.captured


def test_losing_the_microphone_while_recording(pads, engine, sampler):
    for note in (RECORD, KICK, RECORD, MIC):
        pads.tap(note)
    sampler.available = False
    pads.wait(0)
    assert lit(pads, MIC) == "OFF"
    assert len(engine.looper.layers) == 1


def test_long_recordings_end_by_themselves(pads, sampler):
    pads.press(MIC)
    pads.tap(SNARE)
    pads.wait(29)
    assert sampler.events == [2]
    sampler.full = True
    pads.wait(1)
    pads.release(MIC)
    assert sampler.events == [2, "finish"]


def lit(pads, *notes):
    """The names of the colors that pads have now."""
    names = {color: name for name, color in vars(app).items() if isinstance(color, tuple)}
    colors = pads.controller.colors()
    shown = [names[colors[note]] for note in notes]
    return shown[0] if len(shown) == 1 else shown


def test_record_and_stop_show_the_state_of_the_loop(pads):
    assert lit(pads, RECORD, STOP) == ["DARK_RED", "OFF"]
    pads.tap(RECORD)
    blinking = []
    for _ in range(4):
        blinking.append(lit(pads, RECORD))
        pads.wait(0.25)
    assert blinking == ["RED", "OFF"] * 2
    pads.tap(KICK)
    assert lit(pads, RECORD, STOP) == ["RED", "ORANGE"]
    for _ in range(100):
        pads.render()
    pads.tap(RECORD)
    assert lit(pads, RECORD, STOP) == ["DARK_RED", "WHITE"]  # a flash at the start of the loop
    flashes = []
    for _ in range(300):
        pads.render()
        flashes.append(lit(pads, STOP) == "WHITE")
    assert 2 <= sum(a != b for a, b in itertools.pairwise(flashes)) <= 6
    assert 0.1 < np.mean(flashes) < 0.25
    pads.tap(RECORD)
    assert lit(pads, RECORD) == "YELLOW"
    pads.tap(STOP)
    assert lit(pads, RECORD, STOP) == ["DARK_RED", "GREEN"]
    pads.press(STOP)
    pads.wait(1.1)
    assert lit(pads, RECORD, STOP) == ["DARK_RED", "OFF"]


def test_drums_show_what_happens_with_the_microphone(pads, sampler):
    drums = KICK, SNARE, SILENT
    assert lit(pads, MIC, *drums) == ["DARK_RED", "VIOLET", "VIOLET", "VIOLET"]
    pads.press(MIC)
    assert lit(pads, *drums) == ["VIOLET"] * 3  # it could be just a tap
    pads.wait(0.3)
    assert lit(pads, *drums) == ["PINK"] * 3
    pads.tap(SNARE)
    assert lit(pads, *drums) == ["VIOLET", "RED", "VIOLET"]
    pads.release(MIC)
    assert lit(pads, SNARE) == "VIOLET"
    for saved, color in ((True, "GREEN"), (False, "ORANGE")):
        sampler.report(2, saved)
        assert lit(pads, *drums) == ["VIOLET", color, "VIOLET"]
        pads.wait(1)
        assert lit(pads, SNARE) == "VIOLET"
    sampler.report(2, True)
    pads.press(MIC)
    pads.tap(SNARE)  # recording again shows immediately
    assert lit(pads, SNARE) == "RED"


def test_nothing_promises_a_recording_without_a_microphone(pads, sampler):
    sampler.available = False
    pads.press(MIC)
    assert lit(pads, MIC, KICK) == ["OFF", "VIOLET"]
    pads.tap(KICK)
    assert sampler.events == []
    pads.controller = PadController(pads.controller._engine, PADS, SOUNDS)
    pads.press(MIC)
    assert lit(pads, MIC, KICK) == ["OFF", "VIOLET"]


def test_drums_show_the_volume_while_it_is_changed(pads):
    pads.press(VOLUME)
    pads.tap(SNARE)
    assert lit(pads, KICK, SNARE, SILENT) == ["CYAN", "CYAN", "DARK_CYAN"]
    pads.tap(SILENT)
    assert lit(pads, KICK, SNARE, SILENT) == ["CYAN"] * 3
    pads.release(VOLUME)
    assert lit(pads, KICK, SNARE, SILENT) == ["VIOLET"] * 3


def test_every_action_has_a_color(engine):
    actions = {number: Pad(note=number, action=a) for number, a in enumerate(ACTIONS)}
    colors = PadController(engine, actions, {}).colors()
    assert len(colors) == len(ACTIONS)


def test_reconnecting_forgets_which_pads_are_held(pads, sampler):
    for note in (RECORD, KICK, RECORD):
        pads.tap(note)
    pads.press(RECORD)
    pads.press(MIC)
    pads.press(SNARE)
    pads.controller.reset()
    assert sampler.events == [2, "cancel"]
    assert pads.tap(STOP) is State.STOPPED
    assert sampler.events == [2, "cancel"]


def test_unreadable_files_silence_only_their_pad(tmp_path, caplog):
    (tmp_path / "noise.wav").write_text("not audio")
    path = tmp_path / "config.toml"
    config.assign(path, 1, "missing.wav")
    config.assign(path, 2, "noise.wav")
    loaded = app.load_sounds(config.load(path))
    assert sorted(loaded) == list(range(3, 13))
    assert "Pad 1 stays silent" in caplog.text
    assert "Pad 2 stays silent" in caplog.text
