import shutil
from pathlib import Path

import pytest

from musipi import sounds
from musipi.soundfont import GENERAL_MIDI, SoundFontError, render_kit

SOUNDFONT = Path("/usr/share/sounds/sf2/FluidR3_GM.sf2")  # Debian: fluid-soundfont-gm

needs_fluidsynth = pytest.mark.skipif(shutil.which("fluidsynth") is None, reason="needs fluidsynth")


def test_every_builtin_sound_has_a_drum_note():
    assert set(GENERAL_MIDI) == set(sounds.BUILTIN)


def test_missing_fluidsynth_is_explained(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(SoundFontError, match="apt install fluidsynth"):
        render_kit(SOUNDFONT, tmp_path / "kit")


@needs_fluidsynth
@pytest.mark.skipif(not SOUNDFONT.exists(), reason="needs fluid-soundfont-gm")
def test_render_kit(tmp_path):
    render_kit(SOUNDFONT, tmp_path / "kit")
    peaks = []
    for name in sounds.BUILTIN:
        level = abs(sounds.load(tmp_path / "kit" / f"{name}.wav", 48000)).max(axis=1)
        assert level[:480].max() > 0.05 * level.max(), f"{name} starts late"
        peaks.append(level.max())
    assert max(peaks) == pytest.approx(0.9, abs=0.01)


@needs_fluidsynth
def test_broken_soundfonts_are_rejected(tmp_path):
    (tmp_path / "broken.sf2").write_text("not a SoundFont")
    with pytest.raises(SoundFontError, match="fluidsynth failed"):
        render_kit(tmp_path / "broken.sf2", tmp_path / "kit")
    assert not (tmp_path / "kit").exists()
