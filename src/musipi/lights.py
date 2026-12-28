"""Colors of the Starrypad Mini's pads. The protocol is described in docs/pad-lights.md."""

import logging
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence

import rtmidi

from musipi import MusipiError

log = logging.getLogger(__name__)

PORT = "STARRYPAD MINI-Private"
ATTEMPTS = 2
TIMEOUT = 1.0  # seconds to wait for an answer
WRITE_INTERVAL = 0.005  # the controller loses messages that follow each other immediately
SETTLE_TIME = 0.05  # before reading back what was written
REPEAT_SECONDS = 0.2  # later changes are not read back, but sent twice in case one gets lost

IDENTIFY, WRITE, READ = 0x11, 0x22, 0x23
PRESETS = 5  # the area of the controller's memory with the settings of the pads

PADS, BANKS = 16, 7
PAD_SIZES = (26, 42)  # bytes of settings for each pad, in firmware 001 and 010
CHANNEL, NOTE, COLOR = 1, 2, 5  # positions within the settings of a pad

Color = tuple[int, int, int]  # red, green and blue, from 0 to 255


class LightsError(MusipiError):
    pass


class Lights:
    """Keeps the pads of a Starrypad Mini in the wanted colors. Does nothing without one.

    This doesn't use the controller's command for saving settings.
    """

    def __init__(self) -> None:
        self._starrypad: _Starrypad | None = None
        self._pads: dict[int, bytes] = {}  # the settings found when connecting, by address
        self._original: dict[int, bytes] = {}  # colors before the first change, by address
        self._shown: dict[int, Color] = {}  # by address
        self._repeat: dict[int, float] = {}  # when to send a color again, by address

    def connect(self, colors: Mapping[int, Color]) -> None:
        """Set the colors of pads by the notes they send, and get ready for changing them."""
        self._disconnect()
        try:
            self._starrypad = _Starrypad()
            if self._starrypad.open():
                self._pads = _set_colors(self._starrypad, colors)
                self._shown = dict(_by_address(self._pads, colors))
                for address in self._shown:
                    # After reconnecting, the controller often still has the colors set here.
                    color = self._pads[address][COLOR : COLOR + 3]
                    self._original.setdefault(address, color)
                log.info("Pad colors set")
            else:
                self._disconnect()
        except (LightsError, rtmidi.RtMidiError) as error:
            self._give_up(error)

    def show(self, colors: Mapping[int, Color]) -> None:
        """Change the colors that are different from before. Call this regularly."""
        if self._starrypad is None:
            return
        now = time.monotonic()
        try:
            self._starrypad.ignore_answers()
            for address, color in _by_address(self._pads, colors):
                if color != self._shown[address]:
                    self._shown[address] = color
                    self._repeat[address] = now + REPEAT_SECONDS
                elif address in self._repeat and now >= self._repeat[address]:
                    del self._repeat[address]
                else:
                    continue
                self._starrypad.write(address + COLOR, bytes(color))
        except rtmidi.RtMidiError as error:
            self._give_up(error)

    def close(self) -> None:
        """Give the pads the colors back that they had before, so that they don't show old news."""
        if self._starrypad is not None:
            try:
                for address in self._shown:
                    self._starrypad.write(address + COLOR, self._original[address])
            except rtmidi.RtMidiError as error:
                log.debug("Could not restore the pad colors: %s", error)
        self._disconnect()

    def _give_up(self, error: Exception) -> None:
        log.warning("Could not set the pad colors: %s", error)
        self._disconnect()

    def _disconnect(self) -> None:
        if self._starrypad is not None:
            self._starrypad.close()
        self._starrypad = None
        self._pads, self._shown, self._repeat = {}, {}, {}


def _set_colors(starrypad: "_Starrypad", colors: Mapping[int, Color]) -> dict[int, bytes]:
    """Set colors and check the result. Returns the settings of all pads from before."""
    starrypad.identify()
    pad_size = starrypad.pad_size()
    before = starrypad.pads(pad_size)
    wrong = _wrong_colors(before, colors)
    for _ in range(ATTEMPTS):
        if not wrong:
            break
        for address, color in wrong.items():
            starrypad.write(address + COLOR, bytes(color))
        time.sleep(SETTLE_TIME)
        wrong = _wrong_colors(starrypad.pads(pad_size), colors)
    if wrong:
        raise LightsError(f"the controller did not accept the colors of {len(wrong)} pads")
    return before


def _by_address(
    pads: Mapping[int, bytes], colors: Mapping[int, Color]
) -> Iterator[tuple[int, Color]]:
    """The address and wanted color of every pad that has one."""
    for address, pad in pads.items():
        if pad[NOTE] in colors:
            yield address, colors[pad[NOTE]]


def _wrong_colors(pads: Mapping[int, bytes], colors: Mapping[int, Color]) -> dict[int, Color]:
    """The colors that still have to be set, by the address of the pad."""
    wanted = dict(_by_address(pads, colors))
    if not wanted:
        raise LightsError("the controller's first preset has none of the configured notes")
    return {
        address: color
        for address, color in wanted.items()
        if pads[address][COLOR : COLOR + 3] != bytes(color)
    }


class _Starrypad:
    """The port of a Starrypad Mini that gives access to its settings."""

    def __init__(self) -> None:
        self._in, self._out = rtmidi.MidiIn(), rtmidi.MidiOut()
        self._in.ignore_types(sysex=False)

    def open(self) -> bool:
        for midi in (self._in, self._out):
            index = next((i for i, name in enumerate(midi.get_ports()) if PORT in name), None)
            if index is None:
                return False
            midi.open_port(index)
        return True

    def close(self) -> None:
        for midi in (self._in, self._out):
            midi.close_port()
            midi.delete()

    def identify(self) -> bytes:
        return self._request(IDENTIFY)

    def pad_size(self) -> int:
        """The size of a pad's settings differs between firmware versions."""
        for pad_size in PAD_SIZES:
            if _plausible(self._bank(0, pad_size).values()):
                return pad_size
        raise LightsError("this firmware of the controller is not supported")

    def pads(self, pad_size: int) -> dict[int, bytes]:
        """The settings of all pads in the first preset, by their address."""
        banks = [self._bank(bank, pad_size) for bank in range(BANKS)]
        return {
            address: pad
            for bank in banks
            if _plausible(bank.values())
            for address, pad in bank.items()
        }

    def write(self, address: int, data: bytes) -> None:
        self._out.send_message(encode(WRITE, _location(address, len(data)) + data))
        time.sleep(WRITE_INTERVAL)

    def ignore_answers(self) -> None:
        while self._in.get_message() is not None:
            pass

    def _bank(self, bank: int, pad_size: int) -> dict[int, bytes]:
        start, size = bank * PADS * pad_size, PADS * pad_size
        where = _location(start, size)
        settings = self._request(READ, where).removeprefix(where)
        return {start + i: settings[i : i + pad_size] for i in range(0, size, pad_size)}

    def _request(self, command: int, data: bytes = b"") -> bytes:
        """Send a command and return the data of its answer, which starts with the same data."""
        for _ in range(ATTEMPTS):
            self._out.send_message(encode(command, data))
            deadline = time.monotonic() + TIMEOUT
            while time.monotonic() < deadline:
                event = self._in.get_message()
                if event is None:
                    time.sleep(0.001)
                    continue
                answer = decode(event[0])
                if answer and answer[0] == command and answer[1].startswith(data):
                    return answer[1]
        raise LightsError("the controller does not answer")


def _plausible(pads: Iterable[bytes]) -> bool:
    """Whether this looks like a bank of pads, rather than other settings or a wrong pad size."""
    notes = {pad[NOTE] for pad in pads if len(pad) > COLOR and pad[CHANNEL] < 16}
    return len(notes) == PADS and max(notes) < 128


def _location(address: int, size: int) -> bytes:
    return bytes([PRESETS]) + address.to_bytes(4, "little") + size.to_bytes(3, "little")


def encode(command: int, data: bytes = b"") -> list[int]:
    """Pack 8-bit data into the 7-bit bytes of a SysEx message, lowest bits first."""
    checksum = ~sum(data) & 0xFF
    raw = bytes([0x00, 0x59, command]) + len(data).to_bytes(3, "little") + data + bytes([checksum])
    bits = int.from_bytes(raw, "little")
    length = -(-len(raw) * 8 // 7)
    return [0xF0, *(bits >> 7 * i & 0x7F for i in range(length)), 0xF7]


def decode(message: Sequence[int]) -> tuple[int, bytes] | None:
    """The (command, data) of a message, or None if it is something else or damaged."""
    if len(message) < 10 or message[0] != 0xF0 or message[-1] != 0xF7:
        return None
    packed = message[1:-1]
    bits = sum(byte << 7 * i for i, byte in enumerate(packed))
    raw = bits.to_bytes(-(-len(packed) * 7 // 8), "little")
    end = 6 + int.from_bytes(raw[3:6], "little")
    if raw[:2] != b"\x00\x59" or end >= len(raw) or raw[end] != ~sum(raw[6:end]) & 0xFF:
        return None
    return raw[2], raw[6:end]
