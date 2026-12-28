import pytest
import rtmidi

from musipi import app, lights
from musipi.config import ACTIONS, Pad

RED, BLUE = (250, 0, 0), (0, 0, 250)
CYAN = (0, 250, 250)


class Starrypad:
    """Simulates the controller. Its settings look like those of a real one."""

    def __init__(self, monkeypatch, pad_size=26):
        self.ports = [
            "SINCO:SINCO STARRYPAD MINI-Private 28:0",
            "SINCO:SINCO STARRYPAD MINI-Master",
        ]
        self.pad_size = pad_size
        self.memory = bytearray(12000)
        for i in range(5 * 16):  # the last two banks are missing
            settings = [0, 9, 4 + i, 0, 127, *(CYAN if i < 16 else RED), 255]
            self.memory[i * pad_size : i * pad_size + 9] = bytes(settings)
        self.answers, self.writes = [], []
        self.ignored_requests = self.ignored_writes = 0
        self.open = 0
        starrypad = self

        class Port:
            def ignore_types(self, sysex):
                assert not sysex

            def get_ports(self):
                return starrypad.ports

            def open_port(self, index):
                assert "Private" in starrypad.ports[index]
                starrypad.open += 1
                self.opened = True

            def close_port(self):
                starrypad.open -= getattr(self, "opened", False)

            def delete(self):
                pass

            def get_message(self):
                return (starrypad.answers.pop(0), 0.0) if starrypad.answers else None

            def send_message(self, message):
                starrypad.receive(message)

        monkeypatch.setattr(rtmidi, "MidiIn", Port)
        monkeypatch.setattr(rtmidi, "MidiOut", Port)
        monkeypatch.setattr(lights, "TIMEOUT", 0.02)

    def receive(self, message):
        command, data = lights.decode(message)
        if self.ignored_requests:
            self.ignored_requests -= 1
            return
        self.answers.append([0x99, 36, 100])  # pads can be hit at any time
        area, address, size = (
            data[:1],
            *(int.from_bytes(d, "little") for d in (data[1:5], data[5:8])),
        )
        if command == lights.IDENTIFY:
            self.answers.append(lights.encode(command, b"STARRYPAD MINI_001"))
        elif command == lights.READ:
            assert area == b"\x05"
            content = bytes(self.memory[address : address + size])
            self.answers.append(lights.encode(command, data + content))
        elif command == lights.WRITE:
            assert area == b"\x05" and size == len(data[8:]) == 3
            self.writes.append(address)
            if self.ignored_writes:
                self.ignored_writes -= 1
            else:
                self.memory[address : address + 3] = data[8:]
            self.answers.append(lights.encode(0, b"\0"))

    def color(self, note):
        return tuple(self.memory[(note - 4) * self.pad_size + 5 :][:3])


@pytest.fixture
def starrypad(monkeypatch):
    return Starrypad(monkeypatch)


def message(text):
    return list(bytes.fromhex(text))


def test_messages():
    # Known from the projects mentioned in docs/pad-lights.md
    assert lights.encode(lights.IDENTIFY) == message("F0 00 32 45 00 00 00 40 7F F7")
    red = bytes([5, *(11299).to_bytes(4, "little"), 3, 0, 0, 255, 0, 0])
    written = message("F0 00 32 09 59 00 00 40 02 23 58 00 00 30 00 00 00 7F 01 00 48 0A F7")
    assert lights.encode(lights.WRITE, red) == written
    assert lights.decode(written) == (lights.WRITE, red)
    assert lights.decode(message("F0 00 32 01 08 00 00 00 00 7F 01 F7")) == (0, b"\0")


def test_other_and_damaged_messages_are_ignored():
    damaged = lights.encode(lights.READ, b"abc")
    damaged[12] ^= 1
    for other in (damaged, [0x90, 36, 100], message("F0 7E 00 06 02 00 01 02 03 04 F7")):
        assert lights.decode(other) is None


@pytest.mark.parametrize("pad_size", [26, 42])
def test_colors_are_set_by_note(monkeypatch, pad_size):
    starrypad = Starrypad(monkeypatch, pad_size)
    before = bytes(starrypad.memory)
    lights.set_colors({36: BLUE, 51: (1, 2, 255), 120: BLUE})
    assert (starrypad.color(36), starrypad.color(51)) == (BLUE, (1, 2, 255))
    changed = {i for i, value in enumerate(starrypad.memory) if value != before[i]}
    first, last = 32 * pad_size + 5, 47 * pad_size + 5
    assert changed <= {*range(first, first + 3), *range(last, last + 3)}
    assert starrypad.open == 0


def test_only_different_colors_are_written(starrypad):
    lights.set_colors({4: CYAN, 5: BLUE})
    assert starrypad.writes == [26 + 5]
    lights.set_colors({4: CYAN, 5: BLUE})
    assert len(starrypad.writes) == 1


def test_lost_messages_are_repeated(starrypad):
    starrypad.ignored_requests = starrypad.ignored_writes = 1
    lights.set_colors({4: BLUE, 5: BLUE})
    assert starrypad.color(4) == starrypad.color(5) == BLUE


def test_nothing_is_written_when_in_doubt(starrypad):
    with pytest.raises(lights.LightsError, match="none of the configured notes"):
        lights.set_colors({100: BLUE})
    starrypad.memory[:] = bytes(range(250)) * 48
    with pytest.raises(lights.LightsError, match="not supported"):
        lights.set_colors({4: BLUE})
    starrypad.ignored_requests = 99
    with pytest.raises(lights.LightsError, match="does not answer"):
        lights.set_colors({4: BLUE})
    assert starrypad.writes == []
    assert starrypad.open == 0


def test_refused_colors_are_reported(starrypad):
    starrypad.ignored_writes = 99
    with pytest.raises(lights.LightsError, match="did not accept the colors of 1 pad"):
        lights.set_colors({4: BLUE})


def test_other_controllers_are_left_alone(starrypad):
    starrypad.ports = ["Other 20:0"]
    lights.set_colors({4: BLUE})
    assert starrypad.answers == starrypad.writes == []


def test_pads_show_what_they_do(starrypad):
    pads = {1: Pad(note=36, sound="kick"), 2: Pad(note=37, sound="snare")}
    pads |= {13 + i: Pad(note=48 + i, action=action) for i, action in enumerate(ACTIONS)}
    app.light_pads(pads)
    assert starrypad.color(36) == starrypad.color(37) == app.DRUM_COLOR
    controls = {starrypad.color(48 + i) for i in range(len(ACTIONS))}
    assert len(controls | {app.DRUM_COLOR}) == len(ACTIONS) + 1


def test_problems_with_the_lights_are_only_logged(starrypad, caplog):
    starrypad.ignored_requests = 99
    app.light_pads({1: Pad(note=36, sound="kick")})
    assert "Could not set the pad colors: the controller does not answer" in caplog.text
