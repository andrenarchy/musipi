"""MIDI input that survives unplugging the controller."""

import logging
from collections.abc import Callable, Sequence

import rtmidi

from musipi import MusipiError

log = logging.getLogger(__name__)

NOTE_OFF, NOTE_ON = 0x80, 0x90

# Ports that exist without any controller being connected.
VIRTUAL_PORTS = ("Midi Through", "PipeWire")

# The Starrypad Mini has a "Private" port besides the "Master" port meant for playing.
AVOIDED_PORT = "private"

MESSAGE_NAMES = {
    0x80: "note off",
    0x90: "note on",
    0xA0: "pad pressure",
    0xB0: "control change",
    0xC0: "program change",
    0xD0: "channel pressure",
    0xE0: "pitch bend",
}

Handler = Callable[[Sequence[int]], None]


def note_on(message: Sequence[int]) -> tuple[int, int] | None:
    """The (note, velocity) of a pad hit, or None for any other message."""
    # A note on with velocity 0 is another way of saying note off.
    if len(message) == 3 and message[0] & 0xF0 == NOTE_ON and message[2] > 0:
        return message[1], message[2]
    return None


def note_off(message: Sequence[int]) -> int | None:
    """The note of a released pad, or None for any other message."""
    kind = message[0] & 0xF0
    if len(message) == 3 and (kind == NOTE_OFF or (kind == NOTE_ON and message[2] == 0)):
        return message[1]
    return None


def describe(message: Sequence[int]) -> str:
    if message[0] >= 0xF0:
        return "system " + " ".join(f"{byte:02X}" for byte in message)
    name = MESSAGE_NAMES[message[0] & 0xF0]
    values = " ".join(f"{value:3}" for value in message[1:])
    return f"{name:16} channel {(message[0] & 0x0F) + 1:2}  data {values}"


def input_ports() -> list[str]:
    return _midi_in().get_ports()


def _midi_in() -> rtmidi.MidiIn:
    try:
        return rtmidi.MidiIn()
    except rtmidi.SystemError as error:
        raise MusipiError(f"MIDI is not available on this system: {error}") from error


def find_port(ports: Sequence[str], device: str) -> str | None:
    """The best port whose name contains `device`, or the best real one if it is empty."""
    matching = [
        port
        for port in ports
        if device.lower() in port.lower() and (device or not port.startswith(VIRTUAL_PORTS))
    ]
    return min(matching, key=lambda port: AVOIDED_PORT in port.lower(), default=None)


class MidiInput:
    """Passes messages from a controller to `handler`. Call `poll` regularly."""

    def __init__(
        self, device: str, handler: Handler, on_connect: Callable[[], None] = lambda: None
    ) -> None:
        self.port: str | None = None
        self._device = device
        self._handler = handler
        self._on_connect = on_connect
        self._scanner = _midi_in()
        self._input: rtmidi.MidiIn | None = None
        self._waiting = False

    def poll(self) -> None:
        """Connect to the controller if it has appeared, let go of it if it has gone."""
        ports = self._scanner.get_ports()
        if self.port is not None and self.port not in ports:
            log.warning("MIDI controller disconnected: %s", self.port)
            self.close()
        if self.port is None:
            port = find_port(ports, self._device)
            if port is not None:
                self._open(port, ports.index(port))
            elif not self._waiting:
                log.info("Waiting for a MIDI controller ...")
                self._waiting = True

    def _open(self, port: str, index: int) -> None:
        midi_in = _midi_in()
        midi_in.set_callback(self._receive)
        try:
            midi_in.open_port(index)
        except (rtmidi.SystemError, rtmidi.InvalidPortError) as error:
            # Unplugged between listing and opening; the next poll tries again.
            log.warning("Could not open %s: %s", port, error)
            midi_in.delete()
            return
        self._input, self.port, self._waiting = midi_in, port, False
        log.info("MIDI controller connected: %s", port)
        self._on_connect()

    def _receive(self, event: tuple[Sequence[int], float], _data: object) -> None:
        message, _delta = event
        self._handler(message)

    def close(self) -> None:
        if self._input is not None:
            self._input.close_port()
            self._input.delete()
        self._input = self.port = None
