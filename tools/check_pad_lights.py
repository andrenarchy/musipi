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
WRITE_INTERVAL = 0.005  # the controller loses messages that follow each other immediately

IDENTIFY, WRITE, READ = 0x11, 0x22, 0x23

# What is being read or written
STATUS, PRESETS = 4, 5

PADS = 16
PRESET_SIZE, BANK_SIZE, PAD_SIZE = 4723, 672, 42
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


def read_pads(controller: Controller, bank_address: int) -> list[bytes]:
    bank = controller.read(PRESETS, bank_address, BANK_SIZE)
    if len(bank) != BANK_SIZE:
        raise CheckError(f"Expected {BANK_SIZE} bytes of pad settings, got {len(bank)}")
    return [bank[i * PAD_SIZE :][:PAD_SIZE] for i in range(PADS)]


def show(controller: Controller, bank_address: int, colors: list[Color]) -> bool:
    """Set the colors of all pads. Returns whether the controller has accepted them."""
    for i, color in enumerate(colors):
        controller.write_color(bank_address + i * PAD_SIZE + COLOR, color)
    time.sleep(0.05)
    return colors_of(read_pads(controller, bank_address)) == colors


def colors_of(pads: list[bytes]) -> list[Color]:
    return [tuple(pad[COLOR : COLOR + 3]) for pad in pads]


def rainbow() -> list[Color]:
    hues = (colorsys.hsv_to_rgb(i / PADS, 1, 1) for i in range(PADS))
    return [tuple(round(255 * value) for value in rgb) for rgb in hues]


def check() -> None:
    controller = Controller()
    identity = controller.identify()
    print(f"Controller: {identity.decode('ascii', 'replace')!r} ({identity.hex(' ')})")

    status = controller.read(STATUS, 0, 12)
    print(f"Status: {status.hex(' ')}")
    preset = status[7]
    if preset > 3 or status[8 + preset] > 6:
        raise CheckError("Unknown status, so it is unclear where the colors are. Nothing changed.")
    bank = status[8 + preset]
    print(f"Preset {preset + 1}, bank {bank + 1}")

    bank_address = preset * PRESET_SIZE + bank * BANK_SIZE
    pads = read_pads(controller, bank_address)
    original = colors_of(pads)
    for i, (pad, color) in enumerate(zip(pads, original, strict=True), start=1):
        print(
            f"  Pad {i:2}: channel {pad[CHANNEL] + 1:2}, note {pad[NOTE]:3}, "
            f"color #{bytes(color).hex()}"
        )

    try:
        accepted = show(controller, bank_address, rainbow())
        print(f"\nThe controller has {'accepted' if accepted else 'NOT accepted'} the new colors.")
        input("Do the pads show a rainbow? Press Enter to restore the original colors. ")
    finally:
        restored = show(controller, bank_address, original)
        print("Original colors restored." if restored else "Could NOT restore the original colors.")


if __name__ == "__main__":
    try:
        check()
    except CheckError as error:
        sys.exit(f"Error: {error}")
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
