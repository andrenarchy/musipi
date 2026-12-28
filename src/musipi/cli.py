"""Command line interface."""

import argparse
import getpass
import logging
import queue
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from musipi import MusipiError, config, soundfont, sounds
from musipi.config import ACTIONS, BUILTIN_KIT, PAD_NUMBERS, Pad
from musipi.midi import MidiInput, describe, input_ports, note_on

# `musipi.app` and `musipi.audio` need PortAudio, so only the commands that use audio
# import them.

SERVICE = """\
[Unit]
Description=musipi drum pad
After=sound.target
StartLimitIntervalSec=0

[Service]
User={user}
ExecStart={python} -m musipi --config {config} run
Restart=always
RestartSec=2
LimitRTPRIO=80

[Install]
WantedBy=multi-user.target
"""

SAVED = """\
Saved to {path}
If musipi runs as a service, apply the change with: sudo systemctl restart musipi"""


def main(arguments: list[str] | None = None) -> None:
    args = _parser().parse_args(arguments)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        args.command(args)
    except KeyboardInterrupt:
        sys.exit(130)
    except MusipiError as error:
        sys.exit(f"Error: {error}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="musipi", description="Drum pad for the Raspberry Pi")
    parser.add_argument(
        "--config",
        type=lambda value: Path(value).expanduser().absolute(),
        default=config.default_path(),
        help="configuration file (default: %(default)s)",
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def command(
        name: str, function: Callable[[argparse.Namespace], None], description: str
    ) -> argparse.ArgumentParser:
        subparser = commands.add_parser(name, help=description, description=description)
        subparser.set_defaults(command=function)
        return subparser

    command("run", run, "play sounds when pads are hit")
    command("test", test, "play the sound of every pad once, without a controller")
    command("devices", devices, "list MIDI inputs, audio outputs and microphones")
    command("monitor", monitor, "print the messages sent by the controller")
    command("learn", learn, "find out which pad sends which note")
    command("pads", pads, "show what every pad does")
    assign_parser = command("assign", assign, "choose what a pad does")
    assign_parser.add_argument("pad", type=int, choices=PAD_NUMBERS, metavar="PAD", help="1 to 16")
    assign_parser.add_argument(
        "target",
        metavar="SOUND",
        help=f"an audio file, a sound ({', '.join(sounds.BUILTIN)}) "
        f"or an action ({', '.join(ACTIONS)})",
    )
    kit_parser = command("kit", kit, "choose where sounds like kick and snare come from")
    kit_parser.add_argument(
        "source",
        metavar="KIT",
        help=f'"{BUILTIN_KIT}", a folder with kick.wav, snare.wav etc., or a SoundFont (.sf2)',
    )
    command("service", service, "print a systemd unit that starts musipi at boot")
    return parser


def run(args: argparse.Namespace) -> None:
    from musipi import app

    # The way systemd stops services. Without this, nothing would be cleaned up.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    app.run(config.load(args.config))


def test(args: argparse.Namespace) -> None:
    from musipi import app

    app.demo(config.load(args.config))


def devices(_args: argparse.Namespace) -> None:
    from musipi import audio

    print("Audio outputs:")
    for _, name in audio.output_devices():
        print(f"  {name}")
    print("Audio inputs:")
    for _, name in audio.input_devices():
        print(f"  {name}")
    print("MIDI inputs:")
    for port in input_ports():
        print(f"  {port}")


def monitor(args: argparse.Namespace) -> None:
    messages: queue.Queue[str] = queue.Queue()
    midi = MidiInput(
        config.load(args.config).midi.device, lambda message: messages.put(describe(message))
    )
    print("Press Ctrl+C to stop.")
    while True:
        print(_next(midi, messages))


def learn(args: argparse.Namespace) -> None:
    hits: queue.Queue[tuple[int, int]] = queue.Queue()

    def receive(message: Sequence[int]) -> None:
        if (hit := note_on(message)) is not None:
            hits.put(hit)

    midi = MidiInput(config.load(args.config).midi.device, receive)
    print("Press the pads one by one, from the bottom left to the top right.")
    print("Ctrl+C cancels without saving. If pads don't react, try `musipi monitor`.")
    learned: dict[int, int] = {}  # pad number by note
    for number in PAD_NUMBERS:
        row, column = divmod(number - 1, 4)
        print(f"Pad {number:2} (row {row + 1} from the bottom, column {column + 1}) ...")
        note, _velocity = _next(midi, hits)
        while note in learned:
            print(f"  That was pad {learned[note]} again (note {note}), please press pad {number}")
            note, _velocity = _next(midi, hits)
        learned[note] = number
        print(f"  note {note}")
    midi.close()
    config.set_notes(args.config, {number: note for note, number in learned.items()})
    print(SAVED.format(path=args.config))


def _next[T](midi: MidiInput, messages: queue.Queue[T]) -> T:
    """Wait for a message while keeping the controller connected."""
    while True:
        midi.poll()
        try:
            return messages.get(timeout=0.5)
        except queue.Empty:
            continue


def pads(args: argparse.Namespace) -> None:
    configured = config.load(args.config).pads
    border = "+".join(["", *["-" * 18] * 4, ""])
    print(border)
    for row in reversed(range(4)):
        numbers = [row * 4 + column + 1 for column in range(4)]
        print("|".join(["", *[f" {_label(configured.get(n)):16.16} " for n in numbers], ""]))
        print("|".join(["", *[f" {_note(n, configured.get(n)):16} " for n in numbers], ""]))
        print(border)


def _label(pad: Pad | None) -> str:
    if pad is None:
        return "-"
    if pad.action is not None:
        return f"[{pad.action}]"
    return Path(pad.sound).stem if pad.sound else "-"


def _note(number: int, pad: Pad | None) -> str:
    return f"pad {number}" + (f", note {pad.note}" if pad else "")


def assign(args: argparse.Namespace) -> None:
    target = args.target
    if target not in ACTIONS and target not in sounds.BUILTIN:
        path = Path(target).expanduser().resolve()
        try:
            sounds.load(path, config.load(args.config).audio.samplerate)
        except (OSError, ValueError, RuntimeError) as error:
            raise MusipiError(
                f"{target} is neither a sound name, an action nor a readable audio file: {error}"
            ) from error
        target = str(path)
    config.assign(args.config, args.pad, target)
    print(SAVED.format(path=args.config))


def kit(args: argparse.Namespace) -> None:
    source = args.source
    if source != BUILTIN_KIT:
        path = Path(source).expanduser().resolve()
        if path.is_file():
            source = f"kits/{path.stem}"
            print(f"Rendering the drum sounds of {path.name} ...")
            soundfont.render_kit(path, args.config.parent / source)
        elif any((path / f"{name}.wav").exists() for name in sounds.BUILTIN):
            source = str(path)
        else:
            raise MusipiError(
                f"{path} is neither a SoundFont nor a folder with files like kick.wav"
            )
    config.set_kit(args.config, source)
    print(SAVED.format(path=args.config))


def service(args: argparse.Namespace) -> None:
    config.load(args.config)  # report mistakes now rather than in the service's log
    print(
        SERVICE.format(user=getpass.getuser(), python=sys.executable, config=args.config),
        end="",
    )
