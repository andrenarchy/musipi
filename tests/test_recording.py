import numpy as np
import pytest

from musipi.recording import MAX_GAIN, PEAK, Recording, Resampler

RATE = 48000
BLOCK = 1000


def tone(frames, frequency=440, rate=RATE, start=0):
    return np.sin(2 * np.pi * frequency * (start + np.arange(frames)) / rate)[:, None]


@pytest.fixture
def recording():
    recording = Recording(RATE, RATE)
    recording.begin = 0.0
    return recording


def hear(recording, sound, start=0):
    """Pass on a sound in blocks, like the microphone does."""
    for i in range(0, len(sound), BLOCK):
        recording.add(sound[i : i + BLOCK], (start + i) / RATE)


@pytest.mark.parametrize("source", [44100, 48000, 96000, 16000])
def test_resampling_in_blocks(source):
    resampler, converted, starts = Resampler(source, RATE), [], []
    sound = tone(source, 1000, source).astype(np.float32)
    for i in range(0, source, 1024):
        block, delay = resampler.convert(sound[i : i + 1024])
        starts.append((i / source - delay) * RATE - sum(map(len, converted)))
        converted.append(block)
    converted = np.concatenate(converted)
    assert np.abs(starts).max() < 0.01  # seamless, and the times are right
    assert len(converted) == pytest.approx(RATE, abs=30)
    expected = tone(len(converted), 1000)
    np.testing.assert_allclose(converted[100:-100], expected[100:-100], atol=0.01)


def test_a_recording_can_be_played_while_it_grows(recording):
    hear(recording, 0.1 * tone(10 * BLOCK), start=-500)
    assert recording.size == 10 * BLOCK - 500
    heard = 0.1 * tone(9 * BLOCK, start=500)
    np.testing.assert_allclose(
        recording.sound[300 : 9 * BLOCK], np.repeat(heard, 2, 1)[300:], atol=1e-6
    )
    assert recording.sound[0, 0] == 0  # fades in
    assert recording.gain * 0.1 == pytest.approx(PEAK, rel=0.01)
    assert not recording.done


def test_sound_may_fade_away_after_the_end(recording):
    level = np.exp(-np.maximum(0, np.arange(60 * BLOCK) - 9 * BLOCK) / 8000)[:, None]
    hear(recording, 0.3 * tone(10 * BLOCK))
    recording.finish(10 * BLOCK, RATE)
    hear(recording, (0.3 * level * tone(60 * BLOCK))[10 * BLOCK :], start=10 * BLOCK)
    assert recording.done
    assert 25 * BLOCK < recording.size < 45 * BLOCK
    assert np.abs(recording.sound[recording.size - 1]).max() < 1e-6
    assert not recording.sound[recording.size :].any()


def test_a_new_sound_after_the_end_does_not_belong_to_it(recording):
    decay = np.exp(-np.arange(10 * BLOCK) / 4000)[:, None]
    strum = 0.3 * decay * tone(10 * BLOCK)
    hear(recording, strum)
    recording.finish(10 * BLOCK, RATE)
    hear(recording, strum, start=10 * BLOCK)
    assert recording.done
    assert recording.size == 10 * BLOCK


@pytest.mark.parametrize(("loop", "tail"), [(20 * BLOCK, 20 * BLOCK), (10 * RATE, 4 * RATE)])
def test_sound_that_never_fades_ends_at_some_point(recording, loop, tail):
    hear(recording, 0.3 * tone(10 * BLOCK))
    recording.finish(10 * BLOCK, loop)
    hear(recording, 0.3 * tone(300 * BLOCK), start=10 * BLOCK)
    assert recording.done
    assert recording.size == pytest.approx(10 * BLOCK + tail, abs=BLOCK)


def test_silence_is_recognized_and_not_amplified(recording):
    hear(recording, 0.004 * tone(10 * BLOCK))
    assert recording.silent
    assert recording.gain == 0
    hear(recording, 0.006 * tone(BLOCK), start=10 * BLOCK)
    assert not recording.silent
    assert recording.gain == MAX_GAIN


def test_lost_blocks_do_not_shift_the_rest(recording):
    hear(recording, 0.1 * tone(5 * BLOCK))
    hear(recording, 0.2 * tone(5 * BLOCK), start=20 * BLOCK + 100)  # 100 frames are just jitter
    assert recording.size == 25 * BLOCK + 100
    hear(recording, 0.2 * tone(BLOCK), start=25 * BLOCK)
    assert recording.size == 26 * BLOCK + 100


def test_nothing_is_recorded_before_it_begins_or_beyond_the_limit():
    recording = Recording(RATE, RATE)
    hear(recording, tone(BLOCK))
    assert recording.size == 0
    recording.begin = 0.0
    recording.add(tone(BLOCK), 1000.0)
    assert (recording.size, recording.done) == (0, True)
