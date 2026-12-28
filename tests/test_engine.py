import numpy as np
import pytest

from musipi.engine import Engine

RATE = 48000
FADE = 240  # 5 ms


def constant(frames, level=0.1):
    return np.full((frames, 2), level, dtype=np.float32)


def render(engine, frames=256):
    out = np.full((frames, 2), 9.0, dtype=np.float32)  # garbage that must be overwritten
    engine.render(out)
    return out


@pytest.fixture
def engine():
    return Engine(RATE, volume=1.0)


def test_silent_without_sounds(engine):
    assert not render(engine).any()


def test_sound_continues_across_blocks_and_ends(engine):
    sound = np.linspace(0, 0.5, 600 * 2, dtype=np.float32).reshape(600, 2)
    engine.trigger(sound)
    out = np.concatenate([render(engine) for _ in range(3)])
    np.testing.assert_allclose(out[:600], sound, atol=1e-6)
    assert not out[600:].any()
    assert engine.voices == []


def test_sounds_overlap(engine):
    engine.trigger(constant(1000, 0.1))
    engine.trigger(constant(1000, 0.2), gain=0.5)
    np.testing.assert_allclose(render(engine), 0.2, atol=1e-6)


def test_same_sound_can_overlap_itself(engine):
    sound = constant(1000)
    engine.trigger(sound)
    render(engine)
    engine.trigger(sound)
    np.testing.assert_allclose(render(engine), 0.2, atol=1e-6)


def test_loud_sounds_are_not_distorted(engine):
    engine.trigger(constant(1000, 0.8))
    np.testing.assert_allclose(render(engine), 0.8, atol=1e-6)


def test_limiter_keeps_the_waveform_smooth(engine):
    ramp = np.linspace(-3, 3, 256, dtype=np.float32)[:, None].repeat(2, axis=1)
    engine.trigger(ramp)
    out = render(engine)[:, 0]
    assert np.abs(out).max() <= 1
    assert (np.diff(out) >= 0).all()
    assert np.diff(out).max() <= np.diff(ramp[:, 0]).max() + 1e-6


def test_output_never_exceeds_full_scale(engine):
    for _ in range(20):
        engine.trigger(constant(1000, 1.0))
    assert np.abs(render(engine)).max() <= 1


def test_choke_fades_out_only_the_same_group(engine):
    engine.trigger(constant(5000, 0.1), choke="hat")
    engine.trigger(constant(5000, 0.2))
    render(engine)
    engine.trigger(constant(5000, 0.0), choke="hat")
    out = render(engine)[:, 0]
    assert out[0] == pytest.approx(0.3, abs=1e-5)
    np.testing.assert_allclose(out[FADE:], 0.2, atol=1e-5)
    assert np.abs(np.diff(out)).max() < 0.001  # no click


def test_fade_spans_small_blocks(engine):
    engine.trigger(constant(5000))
    render(engine, 64)
    engine.play_or_stop()
    out = np.concatenate([render(engine, 64) for _ in range(5)])[:, 0]
    assert (np.diff(out[:FADE]) < 0).all()
    assert not out[FADE:].any()
    assert engine.voices == []


def test_stop_keeps_later_hits(engine):
    engine.trigger(constant(5000, 0.1))
    engine.play_or_stop()
    engine.trigger(constant(5000, 0.2))
    render(engine)
    np.testing.assert_allclose(render(engine), 0.2, atol=1e-6)


def test_oldest_sound_makes_room(engine):
    engine.max_voices = 2
    for level in (0.1, 0.2, 0.3):
        engine.trigger(constant(5000, level))
    render(engine)
    np.testing.assert_allclose(render(engine), 0.5, atol=1e-6)


def test_volume_is_limited_and_changes_without_steps(engine):
    engine.set_volume(1.5)
    assert engine.volume == 1.0
    engine.trigger(constant(5000))
    render(engine)
    engine.set_volume(0.5)
    out = render(engine)[:, 0]
    assert np.abs(np.diff(out)).max() < 0.001
    np.testing.assert_allclose(render(engine), 0.1 * 0.25, atol=1e-6)
    engine.set_volume(-1)
    assert engine.volume == 0


def test_loop_repeats_exactly_what_was_heard(engine):
    rng = np.random.default_rng(1)
    kick, hat = (rng.uniform(-0.1, 0.1, (n, 2)).astype(np.float32) for n in (700, 300))

    def play_pattern(live):
        out = []
        for block in range(16):
            if live and block in (0, 5, 8):
                engine.trigger(kick, 0.8)
            if live and block in (2, 3, 11):
                engine.trigger(hat, 0.5, choke="hat")
            out.append(render(engine))
        return np.concatenate(out)

    engine.record()
    heard = play_pattern(live=True)
    engine.record()
    assert np.abs(heard).max() > 0.05
    for _ in range(3):
        np.testing.assert_array_equal(play_pattern(live=False), heard)


def test_stopping_starting_and_deleting_the_loop(engine):
    engine.record()
    engine.trigger(constant(256))
    render(engine)
    engine.record()
    assert render(engine).any()
    engine.play_or_stop()
    render(engine)
    assert not render(engine).any()
    engine.play_or_stop()
    assert render(engine).any()
    engine.trigger(constant(48000))
    render(engine)
    engine.delete_loop()  # silences everything as well
    render(engine)
    assert not render(engine).any()
