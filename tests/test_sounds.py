import numpy as np
import pytest
import soundfile

from musipi import sounds


@pytest.mark.parametrize("rate", [44100, 48000])
@pytest.mark.parametrize("name", sounds.BUILTIN)
def test_builtin_sounds(name, rate):
    sound = sounds.synthesize(name, rate)
    level = np.abs(sound).max(axis=1)
    assert sound.dtype == np.float32
    assert sound.shape[1] == 2
    assert 0.2 < level.max() < 1
    # The hit must be audible right away, anything else is perceived as latency.
    assert level[: rate * 5 // 1000].max() > 0.4 * level.max()
    assert level[-1] == 0


def test_builtin_sounds_are_reproducible():
    np.testing.assert_array_equal(
        sounds.synthesize("snare", 48000), sounds.synthesize("snare", 48000)
    )


def test_load_makes_mono_files_stereo(tmp_path):
    soundfile.write(tmp_path / "a.wav", np.array([0.0, 0.5, -0.5]), 48000, subtype="FLOAT")
    np.testing.assert_allclose(
        sounds.load(tmp_path / "a.wav", 48000), [[0, 0], [0.5] * 2, [-0.5] * 2]
    )


@pytest.mark.parametrize("source_rate", [22050, 44100, 96000])
def test_load_resamples(tmp_path, source_rate):
    def tone(rate):
        t = np.arange(rate // 2) / rate
        return 0.5 * np.sin(2 * np.pi * 1000 * t) * np.sin(2 * np.pi * t)

    soundfile.write(tmp_path / "a.wav", tone(source_rate), source_rate, subtype="FLOAT")
    np.testing.assert_allclose(sounds.load(tmp_path / "a.wav", 48000)[:, 0], tone(48000), atol=1e-3)


def test_load_rejects_empty_files(tmp_path):
    soundfile.write(tmp_path / "a.wav", np.zeros((0, 2)), 48000)
    with pytest.raises(ValueError, match="no audio"):
        sounds.load(tmp_path / "a.wav", 48000)
