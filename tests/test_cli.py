import shutil
import signal

import numpy as np
import pytest
import soundfile

from musipi import config
from musipi.cli import main

PORT = "STARRYPAD MINI 24:0"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "config.toml"


@pytest.fixture
def musipi(path):
    return lambda *arguments: main(["--config", str(path), *map(str, arguments)])


def test_learn(musipi, path, fake_midi, capsys):
    fake_midi.ports = [PORT]
    # The second hit repeats the first pad, and must not count as pad 2.
    notes = iter([60, 60, *range(61, 76)])

    def press_next_pad():
        if PORT in fake_midi.open:
            note = next(notes)
            fake_midi.send(PORT, 0x99, note, 100)
            fake_midi.send(PORT, 0xA9, note, 50)
            fake_midi.send(PORT, 0x89, note, 0)

    fake_midi.on_poll = press_next_pad
    musipi("learn")
    pads = config.load(path).pads
    assert {number: pad.note for number, pad in pads.items()} == {n: 59 + n for n in range(1, 17)}
    assert pads[1].sound == "kick"
    assert "That was pad 1 again" in capsys.readouterr().out


def test_assign(musipi, path, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    soundfile.write("mine.wav", np.zeros(100), 44100)
    musipi("assign", 1, "mine.wav")
    musipi("assign", 2, "cowbell")
    musipi("assign", 3, "stop")
    pads = config.load(path).pads
    assert pads[1].sound == str(tmp_path / "mine.wav")
    assert pads[2].sound == "cowbell"
    assert pads[3].action == "stop"


def test_assign_rejects_unknown_sounds(musipi, path):
    with pytest.raises(SystemExit, match="cowbel is neither"):
        musipi("assign", 1, "cowbel")
    assert config.load(path).pads[1].sound == "kick"


def test_kit_folder(musipi, path, tmp_path):
    with pytest.raises(SystemExit, match="neither a SoundFont nor a folder"):
        musipi("kit", tmp_path)
    (tmp_path / "kick.wav").touch()
    musipi("kit", tmp_path)
    assert config.load(path).sound_path("kick") == tmp_path / "kick.wav"
    musipi("kit", "builtin")
    assert config.load(path).sound_path("kick") is None


@pytest.mark.skipif(shutil.which("fluidsynth") is None, reason="needs fluidsynth")
def test_kit_rejects_broken_soundfonts(musipi, path, tmp_path):
    (tmp_path / "broken.sf2").write_text("not a SoundFont")
    with pytest.raises(SystemExit, match="Error"):
        musipi("kit", tmp_path / "broken.sf2")
    assert config.load(path).sounds.kit == "builtin"


def test_pads_and_service(musipi, path, capsys):
    musipi("pads")
    output = capsys.readouterr().out
    assert output.index("[volume]") < output.index("crash") < output.index("kick")
    musipi("service")
    assert f"-m musipi --config {path} run" in capsys.readouterr().out


def test_monitor(musipi, fake_midi, capsys):
    fake_midi.ports = [PORT]

    def press_once_then_interrupt():
        if PORT in fake_midi.open:
            if capsys.readouterr().out.startswith("note on"):
                raise KeyboardInterrupt
            fake_midi.send(PORT, 0x90, 36, 100)

    fake_midi.on_poll = press_once_then_interrupt
    with pytest.raises(SystemExit) as exit_info:
        musipi("monitor")
    assert exit_info.value.code == 130


def test_stopping_the_service_cleans_up(musipi, monkeypatch):
    from musipi import app

    events = []

    def play(_config):
        try:
            signal.raise_signal(signal.SIGTERM)
        finally:
            events.append("cleaned up")

    before = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(app, "run", play)
    try:
        with pytest.raises(SystemExit) as exit_info:
            musipi("run")
    finally:
        signal.signal(signal.SIGTERM, before)
    assert (events, exit_info.value.code) == (["cleaned up"], None)
