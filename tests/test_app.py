import numpy as np
import pytest

from musipi import app, config
from musipi.app import PadController
from musipi.config import Pad
from musipi.engine import Engine
from musipi.looper import State

PADS = {
    1: Pad(note=36, sound="kick"),
    2: Pad(note=37, sound="snare", gain=0.5, choke="x"),
    3: Pad(note=38, sound="missing.wav"),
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
            engine.render(np.zeros((256, 2), dtype=np.float32))
            return engine.looper.state

        def press(self, note):
            return self.send(0x99, note, 100)

        def release(self, note):
            return self.send(0x89, note, 0)

        def tap(self, note):
            self.press(note)
            return self.release(note)

    pads = Pads()
    monkeypatch.setattr(app.time, "monotonic", lambda: pads.now)
    return pads


KICK, RECORD, STOP = 36, 50, 51


def test_record_and_stop_pads(pads, engine):
    assert pads.tap(RECORD) is State.READY
    assert pads.tap(KICK) is State.RECORDING
    assert pads.tap(RECORD) is State.PLAYING
    assert pads.tap(RECORD) is State.ADDING
    pads.tap(KICK)
    assert pads.tap(RECORD) is State.PLAYING
    assert len(engine.looper.layers) == 2
    assert pads.tap(STOP) is State.STOPPED
    assert pads.tap(RECORD) is State.PLAYING


def test_holding_record_and_pressing_stop_undoes(pads, engine):
    for note in (RECORD, KICK, RECORD, RECORD, KICK, RECORD):
        pads.tap(note)
    pads.press(RECORD)
    pads.press(STOP)
    pads.now += 5  # holding stop for long must not delete the loop here
    pads.release(STOP)
    assert pads.release(RECORD) is State.PLAYING
    assert len(engine.looper.layers) == 1
    assert pads.tap(STOP) is State.STOPPED  # record is not held any more


@pytest.mark.parametrize(("seconds", "state"), [(0.5, State.STOPPED), (1.5, State.EMPTY)])
def test_holding_stop_deletes_the_loop(pads, seconds, state):
    for note in (RECORD, KICK, RECORD):
        pads.tap(note)
    assert pads.press(STOP) is State.STOPPED
    pads.now += seconds
    assert pads.send(0x99, STOP, 0) is state  # velocity 0 is a release, too


def test_unreadable_files_silence_only_their_pad(tmp_path, caplog):
    (tmp_path / "noise.wav").write_text("not audio")
    path = tmp_path / "config.toml"
    config.assign(path, 1, "missing.wav")
    config.assign(path, 2, "noise.wav")
    loaded = app.load_sounds(config.load(path))
    assert sorted(loaded) == list(range(3, 13))
    assert "Pad 1 stays silent" in caplog.text
    assert "Pad 2 stays silent" in caplog.text
