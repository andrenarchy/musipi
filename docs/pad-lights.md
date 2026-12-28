# Pad lights

The colors of the Starrypad Mini's pads can be changed over MIDI, to any RGB color and for each pad
separately. Donner doesn't document how, but others have worked it out:

- [companion-surface-starrypad-mini](https://github.com/Allcrafter1/companion-surface-starrypad-mini)
  does it on a Starrypad Mini with firmware 010, connected to a Raspberry Pi.
- [smc-pad](https://github.com/spectalive/smc-pad) found the same message format in the M-VAVE SMC-PAD,
  a related controller, by taking the manufacturer's software apart.

**Not yet tested with musipi.** To try it, connect the controller and run this in the repository:

```bash
uv run tools/check_pad_lights.py
```

It shows a rainbow on the pads until you press Enter, then restores the original colors.

## Protocol

Colors are set with SysEx messages to the port whose name contains `STARRYPAD MINI-Private`. Ordinary
notes sent to the controller did not light any pads on the SMC-PAD.

Before it is packed into a SysEx message, each message looks like this. Numbers with several bytes
start with the lowest one.

| Bytes | Content                                                    |
| ----- | ---------------------------------------------------------- |
| 2     | `00 59`                                                    |
| 1     | Command                                                    |
| 3     | Length of the data                                         |
| any   | Data                                                       |
| 1     | Checksum: the sum of all data bytes, with all bits flipped |

SysEx only allows 7 bits per byte. The message is therefore treated as one long sequence of bits,
lowest bits first, and cut into pieces of 7 bits between `F0` and `F7`.

| Command | Data                                     | Meaning                                         |
| ------- | ---------------------------------------- | ----------------------------------------------- |
| `11`    | none                                     | Ask for the name and version                    |
| `23`    | area (1), address (4), size (3)          | Read; the answer repeats this, then the content |
| `22`    | area (1), address (4), size (3), content | Write                                           |

- **Area 4** is the status, 12 bytes. Byte 7 is the active preset (0 to 3), bytes 8 to 11 are the
  active bank (0 to 6) of each preset.
- **Area 5** holds the presets. The color of a pad is 3 bytes (red, green, blue) at
  `preset * 4723 + bank * 672 + pad * 42 + 5`, where preset, bank and pad count from 0 and pad 0 is at
  the bottom left. The other project only uses the first preset and bank. The rest of the formula is
  derived from its code, and matches the one example it gives for another preset:

```
Pad 13 in preset 3, bank 3, red:
F0 00 32 09 59 00 00 40 02 23 58 00 00 30 00 00 00 7F 01 00 48 0A F7
```

## What to look out for

- Messages that follow each other immediately can get lost. 1 ms in between was enough in the other
  project.
- The SMC-PAD ignored colors until the software had asked for its name and read its settings. The test
  script does both first.
- The controller lights up a pad in white by itself while it is hit.
- The manufacturer's software has a separate command for saving, so changing colors probably doesn't
  wear out the controller's memory. This is known from the SMC-PAD only.
- The address only applies to the active preset and bank, so both have to be read again when they are
  changed on the controller.

## Use in musipi

The lights could show the state of the looper, for example *Record* in red while recording, and which
pads are assigned. This needs `MidiInput` to open the "Private" port for output as well.
