import pytest

from musipi.midi import MidiInput, describe, find_port, note_off, note_on

THROUGH = "Midi Through:Midi Through Port-0 14:0"
PAD = "STARRYPAD MINI:STARRYPAD MINI MIDI 1 24:0"


@pytest.mark.parametrize(
    ("message", "hit"),
    [
        ([0x90, 36, 100], (36, 100)),
        ([0x99, 36, 1], (36, 1)),  # any channel
        ([0x90, 36, 0], None),  # note off in disguise
        ([0x80, 36, 64], None),
        ([0xA0, 36, 64], None),  # aftertouch
        ([0xC0, 5], None),
    ],
)
def test_note_on(message, hit):
    assert note_on(message) == hit


@pytest.mark.parametrize(
    ("message", "note"),
    [
        ([0x89, 36, 64], 36),
        ([0x90, 36, 0], 36),
        ([0x90, 36, 1], None),
        ([0xA0, 36, 0], None),
        ([0xC0, 5], None),
        ([0xFA], None),
    ],
)
def test_note_off(message, note):
    assert note_off(message) == note


def test_describe():
    assert describe([0x99, 36, 100]) == "note on          channel 10  data  36 100"
    assert describe([0xFA]) == "system FA"


def test_find_port():
    assert find_port([THROUGH], "") is None
    assert find_port([THROUGH, PAD], "") == PAD
    assert find_port(["Other 20:0", PAD], "starrypad") == PAD
    assert find_port(["Other 20:0"], "starrypad") is None
    assert find_port([THROUGH], "through") == THROUGH


def test_find_port_of_the_starrypad_mini():
    private, master, unnamed = (
        "SINCO:SINCO STARRYPAD MINI-Private 28:0",
        "SINCO:SINCO STARRYPAD MINI-Master 28:1",
        "SINCO:SINCO  28:2",
    )
    ports = [THROUGH, private, master, unnamed]
    assert find_port(ports, "") == master
    assert find_port(ports, "starrypad") == master
    assert find_port(ports, "Private") == private
    assert find_port([THROUGH, private], "") == private


def test_controller_can_be_plugged_in_and_out(fake_midi):
    received, connected = [], []
    midi = MidiInput("", received.append, lambda: connected.append(midi.port))
    midi.poll()
    assert midi.port is None

    fake_midi.ports = [THROUGH, PAD]
    midi.poll()
    fake_midi.send(PAD, 0x90, 36, 100)
    assert received == [[0x90, 36, 100]]

    fake_midi.ports = [THROUGH]
    midi.poll()
    assert midi.port is None
    assert fake_midi.open == {}

    fake_midi.ports = [THROUGH, PAD]
    midi.poll()
    midi.poll()
    assert midi.port == PAD
    assert connected == [PAD, PAD]


def test_failure_to_open_is_retried(fake_midi):
    midi = MidiInput("", lambda message: None)
    fake_midi.ports = [PAD]
    fake_midi.fail_to_open = True
    midi.poll()
    assert midi.port is None
    fake_midi.fail_to_open = False
    midi.poll()
    assert midi.port == PAD
