import pytest
import rtmidi

from musipi import midi


class FakeMidi:
    """Stands in for rtmidi. Plug controllers in and out through `ports`."""

    def __init__(self):
        self.ports = []
        self.open = {}  # callbacks by port name
        self.fail_to_open = False
        self.on_poll = lambda: None

    def send(self, port, *message):
        self.open[port]((list(message), 0.0), None)


@pytest.fixture
def fake_midi(monkeypatch):
    fake = FakeMidi()

    class MidiIn:
        port = callback = None

        def get_ports(self):
            fake.on_poll()
            return list(fake.ports)

        def set_callback(self, callback):
            self.callback = callback

        def open_port(self, index):
            if fake.fail_to_open:
                raise rtmidi.SystemError("gone")
            self.port = fake.ports[index]
            fake.open[self.port] = self.callback

        def close_port(self):
            fake.open.pop(self.port, None)

        def delete(self):
            pass

    monkeypatch.setattr(midi.rtmidi, "MidiIn", MidiIn)
    return fake
