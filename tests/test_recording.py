import time
from types import SimpleNamespace

import numpy as np
import pytest

from musipi import audio
from musipi.engine import Engine
from musipi.looper import State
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


class Room:
    """Headphones, and a microphone that hears them. Both have delays and their own clocks."""

    OUTPUT, OUTPUT_DELAY = 256, 0.025
    INPUT, INPUT_RATE, INPUT_DELAY = 1024, 44100, 0.1

    def __init__(self, engine, monkeypatch):
        self.engine, self.now = engine, 0.0
        self.played = np.zeros((40 * RATE, 2), dtype=np.float32)
        self.blocks = self.input_blocks = 0
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        self.output = audio.AudioOutput.__new__(audio.AudioOutput)
        self.output._engine, self.output._clock, self.output.realtime = engine, audio._Clock(), True
        self.input = audio.AudioInput.__new__(audio.AudioInput)
        self.input._blocks, self.input._recordings = None, audio.deque()
        self.input._offset, self.input._clock = 0.0, audio._Clock()
        self.input.samplerate, self.input._target_rate = self.INPUT_RATE, RATE

    def wait(self, seconds):
        end = self.now + seconds
        while True:
            next_output = self.blocks * self.OUTPUT / RATE
            captured = (self.input_blocks + 1) * self.INPUT / self.INPUT_RATE
            next_input = captured + self.INPUT_DELAY
            if min(next_output, next_input) > end:
                self.now = end
                return
            if next_output <= next_input:
                self.now, start = next_output, self.blocks * self.OUTPUT
                clock = 5000 + self.now
                self.output._callback(
                    self.played[start : start + self.OUTPUT],
                    self.OUTPUT,
                    SimpleNamespace(
                        currentTime=clock, outputBufferDacTime=clock + self.OUTPUT_DELAY
                    ),
                    SimpleNamespace(output_underflow=False),
                )
                self.blocks += 1
            else:
                self.now = next_input
                begin = self.input_blocks * self.INPUT / self.INPUT_RATE
                clock = 1.8e9 + self.now
                adc = clock - self.INPUT_DELAY - self.INPUT / self.INPUT_RATE
                self.input._callback(
                    self.heard(begin),
                    self.INPUT,
                    SimpleNamespace(currentTime=clock, inputBufferAdcTime=adc),
                    None,
                )
                self.input_blocks += 1

    def heard(self, begin):
        times = begin + np.arange(self.INPUT) / self.INPUT_RATE
        frames = (times - self.OUTPUT_DELAY) * RATE
        sound = np.interp(frames, np.arange(len(self.played)), self.played[:, 0], left=0)
        return (0.2 * sound + 0.03)[:, None].astype(np.float32)


def singing(begin):
    times = begin + np.arange(Room.INPUT) / Room.INPUT_RATE
    return (0.1 * np.sin(2 * np.pi * 150 * times))[:, None].astype(np.float32)


@pytest.fixture
def room(monkeypatch):
    return Room(Engine(volume=1.0), monkeypatch)


def click():
    """A short sound with a distinct peak."""
    t = np.arange(2000) / RATE
    return (
        (0.4 * np.exp(-t / 0.004) * np.sin(2 * np.pi * 900 * t))[:, None]
        .repeat(2, 1)
        .astype(np.float32)
    )


@pytest.mark.parametrize(
    ("pause", "seconds", "clicks"),  # where in the loop recording starts, and for how long
    [(0.31, None, 2), (0.77, None, 2), (0.985, None, 2), (0.31, 0.6, 1), (0.985, 0.6, 2)],
)
def test_layers_are_where_they_were_heard(room, pause, seconds, clicks):
    """The microphone records the loop itself, so everything has to be in the same place."""
    engine = room.engine
    engine.record()
    engine.trigger(click())
    room.wait(0.35)
    engine.trigger(click())
    room.wait(0.65)
    engine.record()
    room.wait(1 + pause)
    recording = room.input.capture()
    engine.capture(recording)
    if seconds is not None:
        room.wait(seconds)
        engine.finish_recording()
    room.wait(1.6)
    assert engine.looper.state is State.PLAYING
    assert recording.done
    loop, start = engine.looper.length, room.blocks * room.OUTPUT
    start -= engine.looper.position
    room.wait(2)
    both = room.played[start + loop : start + 2 * loop, 0]
    ((only, _), (_, _)) = engine.looper.layers[0]
    assert only == 0
    before = room.played[loop : 2 * loop, 0]
    added = both - before
    found = 0
    for place in (0, int(0.35 * RATE) // 256 * 256):
        area = slice(place, place + 1500)
        if np.abs(added[area]).max() < 0.05:
            continue  # not recorded, because it was ended before
        found += 1
        shifts = range(-300, 301)
        match = [np.dot(np.roll(added, -shift)[area], before[area]) for shift in shifts]
        assert abs(shifts[int(np.argmax(match))]) <= 24  # half a millisecond
    assert found == clicks


def test_the_first_layer_repeats_without_a_gap(room):
    room.heard = singing
    engine, recording = room.engine, room.input.capture()
    engine.capture(recording)
    room.wait(1.0)
    assert engine.looper.state is State.RECORDING
    engine.finish_recording()
    start = room.blocks * room.OUTPUT
    room.wait(1.5)
    heard = room.played[start : start + RATE, 0]
    levels = [np.abs(heard[i : i + 480]).max() for i in range(480, RATE - 480, 480)]
    assert min(levels) > 0.3


def test_a_sound_across_the_start_continues_after_stopping(room):
    engine = room.engine
    engine.record()
    engine.trigger(np.zeros((10, 2), dtype=np.float32))
    room.wait(1.0)
    engine.record()
    room.wait(0.5)
    room.heard = singing
    recording = room.input.capture()
    engine.capture(recording)
    room.wait(2.5)
    assert recording.done
    engine.play_or_stop()
    room.wait(0.2)
    start = room.blocks * room.OUTPUT
    assert not room.played[start - 256 : start].any()
    engine.play_or_stop()
    room.wait(0.2)
    heard = room.played[start : start + 9000, 0]
    assert np.abs(heard[1000:]).max() > 0.2  # although the recording starts later in the loop
    assert np.abs(np.diff(heard)).max() < 0.02  # no click


def test_microphone_layers_outlast_many_quick_hits_but_not_undo(room):
    engine = room.engine
    recording = Recording(RATE, RATE)
    recording.gain = 1.0
    recording.sound[:] = 0.1
    engine.capture(recording)
    room.wait(1.0)
    engine.finish_recording()
    room.wait(0.1)
    for _ in range(40):
        engine.trigger(np.full((RATE, 2), 0.001, np.float32))
        room.wait(0.006)
    playing = [voice for voice in engine.voices if voice.hit is recording]
    assert [voice.faded for voice in playing] == [None]
    engine.undo()
    room.wait(0.05)
    assert recording.cancelled
    assert all(voice.hit is not recording for voice in engine.voices)
