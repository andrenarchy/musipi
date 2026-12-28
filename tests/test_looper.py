import numpy as np
import pytest

from musipi.looper import Hit, Looper, State
from musipi.recording import Recording

BLOCK = 256
SOUND = np.zeros((10, 2), dtype=np.float32)
KICK, SNARE, HAT = Hit(SOUND), Hit(SOUND), Hit(SOUND)


@pytest.fixture
def looper():
    return Looper()


def play(looper, *blocks):
    """Play hits live, one entry per block, and return what the loop plays in each block."""
    due = []
    for hit in blocks:
        if hit is not None:
            looper.hit(hit)
        due.append(looper.advance(BLOCK))
    return due


@pytest.fixture
def loop(looper):
    """A playing loop of four blocks: kick, nothing, snare, nothing."""
    looper.record()
    play(looper, KICK, None, SNARE, None)
    looper.record()
    return looper


def test_hits_are_not_recorded_without_asking(looper):
    assert play(looper, KICK, SNARE) == [[], []]
    assert looper.state is State.EMPTY
    assert looper.layers == []


def test_loop_starts_with_the_first_hit_and_repeats(looper):
    looper.record()
    assert looper.state is State.READY
    play(looper, None, None, None)  # waiting doesn't become part of the loop
    assert play(looper, KICK, None, SNARE, None) == [[]] * 4
    assert looper.state is State.RECORDING
    looper.record()
    assert looper.state is State.PLAYING
    assert play(looper, *[None] * 8) == [[KICK], [], [SNARE], []] * 2


def test_getting_ready_can_be_cancelled(looper):
    looper.record()
    looper.record()
    assert looper.state is State.EMPTY


def test_layers_are_added_and_repeated(loop):
    loop.record()
    assert loop.state is State.ADDING
    # The hat was played live, so the loop must not play it again in the same block.
    assert play(loop, None, HAT, None, None) == [[KICK], [], [SNARE], []]
    # It is already repeated while the layer is still being added to.
    assert play(loop, None, None, None, HAT) == [[KICK], [HAT], [SNARE], []]
    loop.record()
    assert loop.state is State.PLAYING
    assert play(loop, KICK, None, None, None) == [[KICK], [HAT], [SNARE], [HAT]]
    assert play(loop, *[None] * 4) == [[KICK], [HAT], [SNARE], [HAT]]


def test_undo_removes_one_layer_at_a_time(loop):
    for hit in (HAT, SNARE):
        loop.record()
        play(loop, hit, None, None, None)
        loop.record()
    loop.undo()
    assert play(loop, *[None] * 4) == [[KICK, HAT], [], [SNARE], []]
    loop.undo()
    assert play(loop, *[None] * 4) == [[KICK], [], [SNARE], []]
    assert loop.state is State.PLAYING
    loop.undo()
    assert loop.state is State.EMPTY


def test_undo_ignores_a_layer_without_any_hits(loop):
    # Holding record and pressing stop begins with pressing record.
    loop.record()
    play(loop, HAT, None, None, None)
    loop.record()
    loop.record()
    loop.undo()
    assert loop.state is State.PLAYING
    assert play(loop, *[None] * 4) == [[KICK], [], [SNARE], []]


def test_undo_while_adding_removes_only_the_new_layer(loop):
    loop.record()
    play(loop, HAT)
    loop.undo()
    assert loop.state is State.PLAYING
    assert play(loop, *[None] * 3) == [[], [SNARE], []]


def test_empty_layers_are_not_kept(loop):
    loop.record()
    loop.record()
    assert len(loop.layers) == 1


def test_stopped_loop_starts_again_from_the_beginning(loop):
    play(loop, None, None)
    loop.stop()
    assert loop.state is State.STOPPED
    assert play(loop, KICK, None) == [[], []]
    loop.play()
    assert play(loop, *[None] * 4) == [[KICK], [], [SNARE], []]


def test_stop_closes_a_loop_that_is_being_recorded(looper):
    looper.record()
    play(looper, KICK, None)
    looper.stop()
    assert looper.state is State.STOPPED
    looper.record()
    assert play(looper, *[None] * 4) == [[KICK], []] * 2


def test_delete_makes_room_for_a_new_loop(loop):
    loop.stop()
    loop.delete()
    assert loop.state is State.EMPTY
    loop.record()
    play(loop, HAT)
    loop.record()
    assert play(loop, None, None) == [[HAT], [HAT]]


def test_nothing_to_stop_undo_or_close(looper):
    looper.stop()
    looper.undo()
    assert looper.state is State.EMPTY
    looper.record()
    looper.stop()
    assert looper.state is State.EMPTY
    looper.record()
    looper.hit(KICK)
    looper.record()  # in the same block as the first hit, a loop without a length
    assert looper.state is State.RECORDING


def test_no_hit_is_lost_or_doubled_with_changing_block_sizes(looper):
    looper.record()
    looper.hit(KICK)
    looper.advance(100)
    looper.hit(SNARE)
    looper.advance(900)
    looper.record()
    due = [hit for frames in (7, 93, 100, 300, 499, 1) * 5 for hit in looper.advance(frames)]
    assert due == [KICK, SNARE] * 5


def test_playing_and_recording_a_stopped_loop(loop):
    loop.stop()
    loop.play()
    assert (loop.state, loop.position) == (State.PLAYING, 0)
    loop.stop()
    loop.record()
    assert loop.state is State.ADDING
    assert play(loop, HAT, None, None, None) == [[KICK], [], [SNARE], []]
    loop.record()
    assert play(loop, None) == [[KICK, HAT]]


def test_play_needs_a_stopped_loop(looper):
    looper.play()
    assert looper.state is State.EMPTY


def test_undo_keeps_a_stopped_loop_stopped(loop):
    loop.record()
    play(loop, HAT)
    loop.stop()
    loop.undo()
    assert (loop.state, len(loop.layers)) == (State.STOPPED, 1)
    loop.undo()
    assert (loop.state, len(loop.layers)) == (State.EMPTY, 0)


@pytest.fixture
def voice():
    return Recording(48000, 48000)


@pytest.mark.parametrize("lead", [0, 1, 3])
def test_the_microphone_records_one_full_round(loop, voice, lead):
    play(loop, None, None)
    loop.capture(voice, lead * BLOCK)
    assert loop.state is State.ADDING
    assert play(loop, *[None] * (4 - lead)) == [[SNARE], [], [KICK], []][: 4 - lead]
    due = play(loop, *[None] * 8)
    assert loop.state is State.PLAYING
    assert loop.since_full_round < 9 * BLOCK
    place = (2 - lead) % 4
    assert [voice in hits for hits in due] == [(4 - lead + i + 2) % 4 == place for i in range(8)]
    assert loop.length == 4 * BLOCK


def test_the_microphone_can_record_the_first_layer(looper, voice):
    looper.capture(voice, 2 * BLOCK)
    assert looper.state is State.RECORDING
    assert play(looper, KICK, None, None) == [[], [], []]  # only one of them records at a time
    looper.finish_recording()
    assert play(looper, *[None] * 4) == [[voice], [], [], [voice]]


def test_ending_early_keeps_the_place_and_the_length(loop, voice):
    play(loop, None)
    loop.capture(voice)
    play(loop, None)
    loop.finish_recording()
    assert play(loop, *[None] * 5) == [[SNARE], [], [KICK], [voice], [SNARE]]


def test_pads_and_microphone_take_turns(looper, voice):
    looper.record()
    looper.capture(voice)  # instead of waiting for the first hit
    play(looper, None, None)
    looper.record()  # closes the loop and adds a layer
    assert (looper.state, looper.recording) == (State.ADDING, None)
    play(looper, HAT)
    other = Recording(48000, 48000)
    looper.capture(other)
    assert looper.recording is other
    assert [len(layer) for layer in looper.layers] == [1, 1, 0]
    looper.stop()
    assert looper.state is State.STOPPED
    assert [len(layer) for layer in looper.layers] == [1, 1, 1]


def test_closing_a_loop_of_pads_with_the_microphone(looper, voice):
    looper.record()
    play(looper, KICK, None)
    looper.capture(voice)
    assert (looper.state, looper.length, len(looper.layers)) == (State.ADDING, 2 * BLOCK, 2)


def test_stopping_the_first_recording_keeps_it(looper, voice):
    looper.capture(voice)
    play(looper, None, None)
    looper.stop()
    assert looper.state is State.STOPPED
    looper.play()
    assert play(looper, None, None) == [[voice], []]


@pytest.mark.parametrize("blocks", [1, 6])  # while it is running, and when it is complete
def test_undoing_a_recording(loop, voice, blocks):
    loop.capture(voice)
    play(loop, *[None] * blocks)
    loop.undo()
    assert (loop.state, len(loop.layers), loop.recording) == (State.PLAYING, 1, None)
    assert voice.cancelled


def test_undoing_the_first_recording(looper, voice):
    looper.capture(voice)
    play(looper, None)
    looper.undo()
    assert (looper.state, looper.recording, voice.cancelled) == (State.EMPTY, None, True)


def test_discarding_a_recording(loop, voice):
    loop.capture(voice)
    play(loop, None)
    loop.discard(voice)
    assert (loop.state, len(loop.layers), loop.recording) == (State.PLAYING, 1, None)
    other = Recording(48000, 48000)
    loop.capture(other)
    play(loop, *[None] * 5)
    loop.record()
    play(loop, HAT)
    loop.discard(other)  # it has turned out to be silent
    assert (loop.state, len(loop.layers)) == (State.ADDING, 2)
    loop.discard(other)
    assert (loop.state, len(loop.layers)) == (State.ADDING, 2)


@pytest.mark.parametrize("blocks", [0, 3])
def test_discarding_the_first_recording(looper, voice, blocks):
    looper.capture(voice)
    play(looper, *[None] * blocks)
    looper.discard(voice)
    assert (looper.state, looper.layers) == (State.EMPTY, [])
    looper.record()
    looper.discard(voice)
    assert looper.state is State.READY


def test_recordings_end_at_the_limit(looper, voice):
    voice.limit = 5 * BLOCK
    looper.capture(voice)
    play(looper, *[None] * 7)
    assert (looper.state, looper.length) == (State.PLAYING, 5 * BLOCK)


def test_ending_a_recording_immediately_leaves_no_loop(looper, voice):
    looper.capture(voice)
    looper.finish_recording()
    assert (looper.state, voice.cancelled) == (State.EMPTY, True)
