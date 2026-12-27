import numpy as np
import pytest

from musipi import app, config
from musipi.app import PadController
from musipi.config import Pad
from musipi.engine import Engine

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
    assert voice.sound is SOUNDS[1]
    assert voice.gain == 1
    voice = hit(37)[-1]
    assert (voice.sound is SOUNDS[2], voice.gain, voice.choke) == (True, 0.5, "x")


def test_velocity_controls_loudness(hit):
    gains = [hit(36, velocity)[-1].gain for velocity in (1, 64, 127)]
    assert 0 < gains[0] < gains[1] < gains[2] == 1


def test_unknown_silent_and_reserved_pads_do_nothing(hit):
    assert hit(99) == hit(38) == hit(50) == []


def test_control_pads(hit, engine):
    hit(49)
    assert engine.volume == 0.55
    hit(48)
    hit(48)
    assert engine.volume == 0.45
    assert len(hit(36)) == 1
    assert hit(51) == []


def test_unreadable_files_silence_only_their_pad(tmp_path, caplog):
    (tmp_path / "noise.wav").write_text("not audio")
    path = tmp_path / "config.toml"
    config.assign(path, 1, "missing.wav")
    config.assign(path, 2, "noise.wav")
    loaded = app.load_sounds(config.load(path))
    assert sorted(loaded) == list(range(3, 13))
    assert "Pad 1 stays silent" in caplog.text
    assert "Pad 2 stays silent" in caplog.text
