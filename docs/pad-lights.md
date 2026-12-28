# Pad lights

The colors of the Starrypad Mini's pads can be changed over MIDI, to any RGB color and for each pad
separately. Donner doesn't document how, but others have worked it out:

- [companion-surface-starrypad-mini](https://github.com/Allcrafter1/companion-surface-starrypad-mini)
  does it on a Starrypad Mini with firmware 010, connected to a Raspberry Pi.
- [smc-pad](https://github.com/spectalive/smc-pad) found the same message format in the M-VAVE SMC-PAD,
  a related controller, by taking the manufacturer's software apart.

It also works with firmware 001, which is what musipi is developed with. `lights.py` contains musipi's
implementation. The colors themselves are chosen in `app.py`, see `PadController.colors`.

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

- **Area 4** is the status, 12 bytes. In firmware 010, byte 7 is the active preset (0 to 3) and bytes 8
  to 11 are the active bank (0 to 6) of each preset. This is not confirmed for firmware 001.
- **Area 5** holds the presets, starting with the first one. Each consists of banks of 16 pads (7 banks
  in firmware 010), beginning at the bottom left. The settings of a pad start like this:

| Byte   | Content                                |
| ------ | -------------------------------------- |
| 0      | Unknown                                |
| 1      | MIDI channel, counted from 0           |
| 2      | Note                                   |
| 3 to 4 | `00 7F`, maybe the range of velocities |
| 5 to 7 | Color: red, green, blue                |
| 8      | Unknown, `FF`                          |

How many bytes belong to each pad depends on the firmware:

| Firmware           | Bytes per pad | Known from                                          |
| ------------------ | ------------- | --------------------------------------------------- |
| Starrypad Mini 001 | 26            | Reading the settings; the SMC-PAD has the same size |
| Starrypad Mini 010 | 42            | The code of companion-surface-starrypad-mini        |

So in the first preset, the color of a pad is at `(bank * 16 + pad) * size + 5`, counting from 0. Setting
the first pad of the first bank to red:

```
F0 00 32 09 59 00 00 40 02 05 00 00 00 30 00 00 00 7F 01 00 18 0F F7
```

## What to look out for

- Messages that follow each other immediately can get lost. 1 ms in between was enough in the other
  project.
- The SMC-PAD ignored colors until the software had asked for its name and read its settings. musipi
  does both first.
- With the wrong number of bytes per pad, a color ends up in other settings, such as the note of a pad.
  Check that channels and notes make sense before writing anything.
- The controller lights up a pad in white by itself for as long as it is held.
- Colors are only kept until the controller is switched off, so changing them often doesn't wear out its
  memory. Unplugging is not enough to reset them, because the controller has a battery.
- A color only shows while its preset and bank are active. The note of a hit tells which bank that is.

## Use in musipi

Whenever the controller is connected, musipi reads the first preset, looks for the notes of its own pads,
sets their colors and checks the result. Everything else on the controller stays as it is. If something
looks wrong, musipi changes nothing and logs the reason.

After that, the connection stays open. The main loop computes all colors 50 times per second and sends
only those that have changed. Reading them back would take too long, so each change is sent a second time
shortly after, in case the first message got lost.

When musipi ends, it restores the colors it has found at first.
