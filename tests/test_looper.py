import numpy as np
import pytest

from musipi.looper import Hit, Looper, State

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


def test_undo_gesture_ignores_the_layer_it_just_started(loop):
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


def test_undo_takes_back_the_press_of_record_that_belongs_to_it(loop):
    loop.record()
    play(loop, HAT)
    loop.record()

    loop.record()  # pressed and held to undo
    loop.undo()
    assert (loop.state, len(loop.layers)) == (State.PLAYING, 1)

    loop.record()
    play(loop, HAT)
    loop.record()
    loop.stop()
    loop.record()
    loop.undo()
    assert (loop.state, len(loop.layers)) == (State.STOPPED, 1)
