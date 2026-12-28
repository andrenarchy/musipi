"""Check whether the colors of the Starrypad Mini's pads can be changed over MIDI.

Shows a rainbow on the pads, then restores the original colors. Nothing is saved on the
controller. The protocol is described in docs/pad-lights.md.

    uv run tools/check_pad_lights.py
"""

import colorsys
import sys
import time

import rtmidi

PORT = "STARRYPAD MINI-Private"
TIMEOUT = 2.0  # seconds to wait for an answer
HIT_TIMEOUT = 30.0
WRITE_INTERVAL = 0.005  # the controller loses messages that follow each other immediately

IDENTIFY, WRITE, READ = 0x11, 0x22, 0x23

# What is being read or written
STATUS, PRESETS = 4, 5

PADS, BANKS = 16, 7
PAD_SIZES = (26, 42)  # bytes of settings for each pad, in firmware 001 and 010
CHANNEL, NOTE, COLOR = 1, 2, 5  # positions within the settings of a pad

Color = tuple[int, int, int]


class CheckError(Exception):
    pass


def encode(command: int, data: bytes = b"") -> list[int]:
    """Pack 8-bit data into the 7-bit bytes of a SysEx message, lowest bits first."""
    checksum = ~sum(data) & 0xFF
    raw = bytes([0x00, 0x59, command]) + len(data).to_bytes(3, "little") + data + bytes([checksum])
    bits = int.from_bytes(raw, "little")
    length = -(-len(raw) * 8 // 7)
    return [0xF0, *(bits >> 7 * i & 0x7F for i in range(length)), 0xF7]


def decode(message: list[int]) -> tuple[int, bytes] | None:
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


def location(area: int, address: int, size: int) -> bytes:
    return bytes([area]) + address.to_bytes(4, "little") + size.to_bytes(3, "little")


class Controller:
    def __init__(self) -> None:
        self._input, self._output = rtmidi.MidiIn(), rtmidi.MidiOut()
        self._input.ignore_types(sysex=False)
        for midi in (self._input, self._output):
            ports = midi.get_ports()
            index = next((i for i, port in enumerate(ports) if PORT in port), None)
            if index is None:
                raise CheckError(f'No port named "{PORT}", only: {", ".join(ports) or "none"}')
            midi.open_port(index)

    def identify(self) -> bytes:
        self._output.send_message(encode(IDENTIFY))
        return self._answer(IDENTIFY)

    def read(self, area: int, address: int, size: int) -> bytes:
        where = location(area, address, size)
        self._output.send_message(encode(READ, where))
        return self._answer(READ, where)

    def wait_for_hit(self) -> tuple[int, int]:
        """The (channel, note) of the next pad that is hit."""
        while self._input.get_message():
            pass  # Forget earlier hits
        deadline = time.monotonic() + HIT_TIMEOUT
        while time.monotonic() < deadline:
            event = self._input.get_message()
            if event is None:
                time.sleep(0.001)
                continue
            message, _delta = event
            if message[0] & 0xF0 == 0x90 and message[2] > 0:
                return message[0] & 0x0F, message[1]
        raise CheckError("No hit received. Nothing changed.")

    def write_color(self, address: int, color: Color) -> None:
        self._output.send_message(encode(WRITE, location(PRESETS, address, 3) + bytes(color)))
        time.sleep(WRITE_INTERVAL)

    def _answer(self, command: int, start: bytes = b"") -> bytes:
        deadline = time.monotonic() + TIMEOUT
        received = []
        while time.monotonic() < deadline:
            event = self._input.get_message()
            if event is None:
                time.sleep(0.001)
                continue
            message, _delta = event
            answer = decode(message)
            if answer and answer[0] == command and answer[1].startswith(start):
                return answer[1][len(start) :]
            received.append(bytes(message).hex(" "))
        raise CheckError(
            f"The controller did not answer command 0x{command:02x}. "
            f"Received instead: {'; '.join(received) or 'nothing'}"
        )


def read_bank(controller: Controller, bank: int, pad_size: int) -> list[bytes]:
    """The settings of each pad in a bank of the first preset."""
    size = PADS * pad_size
    settings = controller.read(PRESETS, bank * size, size)
    if len(settings) != size:
        raise CheckError(f"Expected {size} bytes of pad settings, got {len(settings)}")
    return [settings[i * pad_size :][:pad_size] for i in range(PADS)]


def find_pad_size(controller: Controller) -> int:
    """The size of a pad's settings differs between firmware versions."""
    for pad_size in PAD_SIZES:
        pads = read_bank(controller, 0, pad_size)
        notes = {pad[NOTE] for pad in pads if pad[CHANNEL] < 16 and pad[NOTE] < 128}
        if len(notes) == PADS:
            return pad_size
    settings = controller.read(PRESETS, 0, PADS * max(PAD_SIZES))
    raise CheckError(f"Unknown layout of the settings. Nothing changed.\n{settings.hex(' ')}")


def show(controller: Controller, bank: int, colors: list[Color], pads: list[bytes]) -> bool:
    """Set the colors of all pads. Returns whether that, and nothing else, has changed."""
    pad_size = len(pads[0])
    for i, color in enumerate(colors):
        controller.write_color((bank * PADS + i) * pad_size + COLOR, color)
    time.sleep(0.05)
    expected = [
        pad[:COLOR] + bytes(color) + pad[COLOR + 3 :]
        for pad, color in zip(pads, colors, strict=True)
    ]
    return read_bank(controller, bank, pad_size) == expected


def channel_note(pad: bytes) -> bytes:
    return pad[CHANNEL : NOTE + 1]


def rainbow() -> list[Color]:
    hues = (colorsys.hsv_to_rgb(i / PADS, 1, 1) for i in range(PADS))
    return [tuple(round(255 * value) for value in rgb) for rgb in hues]


def check() -> None:
    controller = Controller()
    print(f"Controller: {controller.identify().decode('ascii', 'replace').rstrip(chr(0))}")
    print(f"Status: {controller.read(STATUS, 0, 12).hex(' ')}")

    pad_size = find_pad_size(controller)
    banks = [read_bank(controller, bank, pad_size) for bank in range(BANKS)]
    print(f"Settings: {pad_size} bytes per pad")
    for i, pads in enumerate(banks, start=1):
        print(f"  Bank {i}: notes {pads[0][NOTE]} to {pads[-1][NOTE]}")

    print("\nPlease hit a pad.")
    channel, note = controller.wait_for_hit()
    print(f"Hit: channel {channel + 1}, note {note}")
    matching = [
        i for i, pads in enumerate(banks) if bytes([channel, note]) in map(channel_note, pads)
    ]
    if not matching:
        raise CheckError("This note is not in the settings of the first preset. Nothing changed.")
    bank = matching[0]
    pads = banks[bank]
    original = [tuple(pad[COLOR : COLOR + 3]) for pad in pads]
    print(f"Bank {bank + 1}, colors: {' '.join('#' + bytes(color).hex() for color in original)}")

    try:
        accepted = show(controller, bank, rainbow(), pads)
        print(f"\nThe controller has {'accepted' if accepted else 'NOT accepted'} the new colors.")
        print(
            "Do the pads show a rainbow? If not, switch to another bank and back, and look again."
        )
        input("Press Enter to restore the original colors. ")
    finally:
        restored = show(controller, bank, original, pads)
        print("Original colors restored." if restored else "Could NOT restore the original colors.")


if __name__ == "__main__":
    try:
        check()
    except CheckError as error:
        sys.exit(f"Error: {error}")
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
