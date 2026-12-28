import numpy as np
import pytest
import soundfile

from musipi import config
from musipi.sampling import Sampler, trim

RATE = 44100


def recording(*, level=0.3, noise=0.002, offset=0.05, thump=0.0, channels=1):
    """Two seconds with a tone from 0.8 to 1.2 s, the way a cheap microphone hears it."""
    t = np.arange(2 * RATE) / RATE
    signal = np.where((t >= 0.8) & (t < 1.2), level * np.sin(2 * np.pi * 440 * t), 0)
    signal += np.where(t < 0.05, thump * np.sin(2 * np.pi * 90 * t), 0)
    signal += np.random.default_rng(1).normal(0, noise, len(t)) + offset
    return np.repeat(signal[:, None], channels, axis=1).astype(np.float32)


@pytest.mark.parametrize("channels", [1, 2])
@pytest.mark.parametrize("level", [0.03, 0.3, 0.9])
def test_only_the_sound_is_kept(level, channels):
    sound = trim(recording(level=level, thump=0.9, channels=channels), RATE)
    # The tone and 0.2 s to fade away, starting at most two windows early.
    assert 0.6 <= len(sound) / RATE < 0.615
    assert sound.shape[1] == channels
    assert np.abs(sound).max() == pytest.approx(0.8, abs=0.01)
    assert np.abs(sound[[0, -1]]).max() == 0
    assert abs(sound.mean()) < 0.01


def test_sounds_without_a_pause_are_kept_whole():
    t = np.arange(RATE) / RATE
    tone = 0.3 * np.sin(2 * np.pi * 440 * t)[:, None].astype(np.float32)
    assert len(trim(tone, RATE)) == pytest.approx(0.9 * RATE, abs=0.01 * RATE)


def test_silence_and_very_short_recordings_are_rejected():
    assert trim(recording(level=0, noise=0.0005, thump=0.9), RATE) is None
    assert trim(recording()[: RATE // 20], RATE) is None


class FakeInput:
    samplerate = RATE
    connected = True
    recorded = None

    def __init__(self):
        self.events = []

    def start(self):
        self.events.append("start")
        return self.connected

    def stop(self):
        self.events.append("stop")
        return self.recorded

    def close(self):
        self.events.append("close")


@pytest.fixture
def settings(tmp_path):
    return config.load(tmp_path / "my.toml")


def sample(settings, *recordings):
    """Record onto pad 3 and return what the pads get to use, and whether that was reported."""
    used, reports, microphone = [], [], FakeInput()
    sampler = Sampler(microphone, settings)
    for microphone.recorded in recordings:
        sampler.start(3)
        sampler.finish(lambda *result: used.append(result), lambda *report: reports.append(report))
    sampler.close()
    assert microphone.events == ["start", "stop"] * len(recordings) + ["close"]
    assert {number for number, _ in reports} == {3}
    return used, [saved for _, saved in reports]


def test_samples_are_saved_and_assigned(settings):
    ((number, pad, sound),), reports = sample(settings, recording())
    assert reports == [True]
    name = pad.sound
    assert (number, name) == (3, "samples/sample-001.wav")
    assert sound.shape[1] == 2
    assert len(sound) / 48000 == pytest.approx(0.6, abs=0.02)  # at the output's sample rate
    saved = config.load(settings.path)
    assert saved.pads[3] == pad
    assert pad.original == config.Pad(note=38, sound="closed-hat", choke="hat")
    assert soundfile.info(saved.sound_path(name)).samplerate == RATE


def test_earlier_samples_are_never_overwritten(settings):
    names = [pad.sound for _, pad, _ in sample(settings, recording(), recording())[0]]
    names += [pad.sound for _, pad, _ in sample(settings, recording())[0]]
    assert names == [f"samples/sample-00{number}.wav" for number in (1, 2, 3)]


def test_pads_keep_their_sound_if_nothing_was_recorded(settings, caplog):
    caplog.set_level("INFO")
    assert sample(settings, None, recording(level=0, noise=0)) == ([], [False, False])
    assert caplog.text.count("heard nothing") == 2
    assert config.load(settings.path).pads[3].sound == "closed-hat"


def test_problems_with_saving_are_logged(settings, caplog):
    (settings.folder / config.SAMPLES).write_text("a file where the folder should be")
    assert sample(settings, recording()) == ([], [False])
    assert "Pad 3: could not change its sound" in caplog.text
    assert config.load(settings.path).pads[3].original is None


def test_missing_microphone_is_reported(settings, caplog):
    microphone = FakeInput()
    microphone.connected = False
    sampler = Sampler(microphone, settings)
    assert not sampler.start(3)
    sampler.close()
    assert "the microphone is gone" in caplog.text


def restore(settings, number):
    used, reports, sampler = [], [], Sampler(None, settings)  # no microphone is needed
    assert not sampler.available
    sampler.restore(number, lambda *result: used.append(result), lambda *r: reports.append(r))
    sampler.close()
    return used, reports


def test_restoring_works_after_a_restart(settings, caplog):
    caplog.set_level("INFO")
    before = config.load(settings.path)
    sample(settings, recording(), recording())
    ((number, pad, sound),), reports = restore(settings, 3)
    assert (number, pad, reports) == (3, before.pads[3], [(3, True)])
    np.testing.assert_array_equal(sound, settings.load_sound("closed-hat"))
    assert config.load(settings.path) == before
    assert "Pad 3: plays closed-hat again" in caplog.text
    assert len(list((settings.folder / config.SAMPLES).iterdir())) == 2  # recordings are kept
    assert restore(settings, 3) == ([], [(3, True)])


def test_pads_keep_their_sample_if_the_original_is_gone(settings):
    config.assign(settings.path, 3, "deleted.wav")
    sample(settings, recording())
    assert restore(settings, 3) == ([], [(3, False)])
    assert config.load(settings.path).pads[3].sound == "samples/sample-001.wav"
