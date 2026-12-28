# musipi

Music pad for Raspberry Pi (drum pad, loop station)

musipi turns a Raspberry Pi and a USB MIDI pad controller into a drum machine: hit a pad, hear a
drum, record what you play as a loop, and add more layers on top. With a USB microphone, you can record
your own sounds onto the pads. It runs without a screen and starts at boot. The design is explained in
[docs/loop-station.md](docs/loop-station.md).

> **Status:** works on a Raspberry Pi 4 with the headphone jack and a Donner Starrypad Mini.

## Hardware

- Raspberry Pi 4 Model B with the 64-bit Raspberry Pi OS. The Lite version is the better choice,
  because on the desktop version other programs may be using the audio output.
- Donner Starrypad Mini, connected by USB. Other controllers with 16 pads that send notes should
  work as well.
- Headphones or speakers on the headphone jack. A USB audio interface will have lower latency and
  better sound.
- Optional: a USB microphone, or an audio interface with an input, for sampling.

## Installation

On the Raspberry Pi:

```bash
sudo apt install git libportaudio2 pipx
pipx install uv
pipx ensurepath    # then open a new shell
git clone https://github.com/andrenarchy/musipi.git
cd musipi
uv tool install .
```

uv downloads the right Python version by itself. To update later, run
`git pull && uv tool install --reinstall .` in the same folder.

## Setup

1. **Check the sound:** `musipi test` plays all drum sounds, without needing the controller. If it is
   too quiet, raise the level of the headphone jack in `alsamixer` (F6 selects the sound card), but
   keep the displayed gain at 0 dB or below. Its maximum is +4 dB, which distorts loud sounds.
2. **Teach musipi your pads:** `musipi learn` asks you to press all 16 pads once.
3. **Play:** `musipi run`
4. **Start at boot:**

   ```bash
   musipi service | sudo tee /etc/systemd/system/musipi.service
   sudo systemctl enable --now musipi
   ```

   The log is available with `journalctl -u musipi -f`.

## Pads

The top row controls musipi, the others play sounds. `musipi pads` shows the current layout.

On the Starrypad Mini, musipi also sets the colors of the pads: dark green for *Volume −*, bright green
for *Volume +*, red for *Record*, orange for *Stop*, and violet for all drums. The colors move along when
you give a pad another function.

|             |           |                       |          |
| ----------- | --------- | --------------------- | -------- |
| **Volume −** | **Volume +** | **Record**            | **Stop** |
| Crash       | Ride      | Rim                   | Cowbell  |
| Low tom     | Mid tom   | High tom              | Clap     |
| Kick        | Snare     | Closed hi-hat         | Open hi-hat |

Hitting a pad harder makes it louder. The volume returns to its configured value after a restart.

## Loops

1. Press *Record* and start playing. The loop begins with your first hit.
2. Press *Record* again at the moment where the loop should start over. It keeps repeating from now on.
3. Press *Record* to add a layer, and once more when you are done.

| Gesture                        | Effect                                                       |
| ------------------------------ | ------------------------------------------------------------ |
| Press *Stop*                   | Silence everything and stop the loop; *Record* starts it again |
| Hold *Record* and press *Stop* | Undo: remove the last layer                                  |
| Hold *Stop* for a second       | Delete the loop when you let go, to record a new one         |

musipi prints what the loop is doing, for example `Loop: recording`. Loops are gone after a restart.

## Sampling

With a USB microphone, any drum pad can get a new sound:

1. Hold *Record* for at least half a second.
2. While holding it, hit the pad. It stays silent; if you hear its drum, you were too fast.
3. Make your sound, for up to 30 seconds, then let go of *Record*.

The pad plays the new sound a moment later. musipi cuts off the silence around it and brings it to the
same level as the drums. Pressing *Stop* before letting go of *Record* cancels the recording.

- The microphone also hears what is playing, so use headphones or stop the loop first.
- A loop that is playing continues, and keeps the pad's old sound where it was already used.
- Samples are kept in `~/.config/musipi/samples`, also those that are not used any more.
  `musipi assign 1 kick` gives a pad its drum back.
- The microphone has to be connected when musipi starts. If there are several, set `input` in the
  `[audio]` section of the configuration.

## Sounds

Pads are numbered from 1 (bottom left) to 16 (top right).

```bash
musipi assign 8 ~/sounds/airhorn.wav    # your own file: WAV, FLAC, OGG or MP3
musipi assign 8 cowbell                 # one of the named sounds
musipi assign 8 stop                    # an action, so controls can be moved as well
```

The named sounds (`kick`, `snare`, ...) are synthesized by default. `musipi kit` replaces them all
at once:

```bash
musipi kit ~/sounds/my-kit    # a folder with kick.wav, snare.wav, closed-hat.wav, ...
musipi kit builtin            # back to the synthesized sounds
```

For recorded drums, use the drum kit of a SoundFont:

```bash
sudo apt install fluidsynth fluid-soundfont-gm
musipi kit /usr/share/sounds/sf2/FluidR3_GM.sf2
```

FluidSynth is only used to render the sounds to WAV files once, not while playing. This keeps the
load low, and SoundFont drums, your own files and later your recordings all go through the same mixer.

Restart musipi after changing sounds: `sudo systemctl restart musipi`

## Configuration

Everything is stored in `~/.config/musipi/config.toml`, which is created on first use and explains
all settings. Some can only be changed there, such as the loudness of single pads or which sounds cut
each other off (like the open and closed hi-hat).

**Switching to a USB audio interface:** find its name with `musipi devices` and set `device` in the
`[audio]` section to a part of it.

**Latency:** musipi prints the output latency when it starts. If you hear crackling or the log reports
dropouts, increase `latency` in steps of 0.01. If there are none, you can try smaller values to make
the pads respond faster. The headphone jack can't go much below 0.02, because its driver works in
chunks of 10 ms. With a USB audio interface, also try a `blocksize` of 128.

## Troubleshooting

- "Playing without realtime priority" is harmless unless you hear dropouts. The service has the
  permission it needs. To get it for `musipi run` as well, run the following command and log in again:
  `echo '@audio - rtprio 80' | sudo tee /etc/security/limits.d/musipi.conf`
- `musipi devices` lists the MIDI inputs and audio outputs that musipi can see.
- If the pads don't get their colors, the log says why. musipi only knows the controller's first preset:
  if you use another one, switch to the first and run `musipi learn` again.
- If a pad doesn't get its new sound, look at the log. "Sampling is off" means that musipi has not
  found the microphone, "heard nothing" that the recording was too quiet. `alsamixer` can raise the
  level of the microphone (F6 selects the sound card, F4 shows its input).
- `musipi monitor` prints everything the controller sends. If pads don't send `note on`, the
  controller is probably in a different preset.
- "Could not open the audio output" usually means that musipi is already running as a service. Stop
  it with `sudo systemctl stop musipi`.

- If the sound is distorted, look for dropouts in the log (see *Latency* above) and check the gain in
  `alsamixer`. `speaker-test -D plughw:Headphones -c 2 -t sine -l 1` plays a tone without musipi. If
  that is distorted too, the cause is the jack, the cable or the speaker.

## Development

```bash
uv run pytest
uv run ruff check
uv run ruff format
uv run musipi run    # should also work on a Mac or PC with device = "" in the [audio] section
```

| Module         | Purpose                                                      |
| -------------- | ------------------------------------------------------------ |
| `engine.py`    | Mixes the playing sounds into blocks of audio, without any I/O |
| `looper.py`    | Records pad hits and repeats them, without any I/O           |
| `sounds.py`    | Synthesizes the built-in sounds, loads audio files           |
| `midi.py`      | Receives MIDI messages, handles plugging and unplugging      |
| `lights.py`    | Sets the colors of the Starrypad Mini's pads                 |
| `audio.py`     | Passes the engine's output to the sound card, listens to the microphone |
| `sampling.py`  | Turns recordings into sounds and saves them                  |
| `app.py`       | Connects pads to sounds and actions                          |
| `config.py`    | Reads and edits the configuration file                       |
| `soundfont.py` | Renders SoundFont drums to WAV files                         |
| `cli.py`       | The `musipi` command                                         |

## License

[GPL-3.0-or-later](LICENSE)
