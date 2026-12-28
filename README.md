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

|             |            |               |                 |
| ----------- | ---------- | ------------- | --------------- |
| **Volume**  | **Record** | **Mic**       | **Play / Stop** |
| Crash       | Ride       | Rim           | Cowbell         |
| Low tom     | Mid tom    | High tom      | Clap            |
| Kick        | Snare      | Closed hi-hat | Open hi-hat     |

| Gesture                               | Effect                                                     |
| ------------------------------------- | ---------------------------------------------------------- |
| Hold *Volume* and hit a drum pad      | Set the volume: bottom left is quietest, top right loudest |
| Tap *Record*                          | Record a loop or add a layer, see [Loops](#loops)          |
| Tap *Mic*                             | Record the microphone into the loop, see [Loops](#loops)   |
| Hold *Mic* and hit a drum pad         | Record a new sound for the pad, see [Sampling](#sampling)  |
| Tap *Play / Stop*                     | Silence everything and stop the loop, or start it again    |
| Hold *Play / Stop*                    | Undo, see below                                            |

Hitting a drum pad harder makes it louder. The volume returns to its configured value after a restart.

### Undo

Hold *Play / Stop* for a second. The loop keeps playing, and everything that can be undone turns pink:

- Hit *Record* or *Mic* to remove the last layer, no matter which of the two has recorded it.
- Hit a pink drum pad to give it its original drum back.

You can undo several things before letting go. If you let go without hitting anything, nothing happens.

**To delete the loop,** keep holding *Play / Stop* for 5 seconds without hitting anything. All pads blink red
for the last two seconds, so you can still let go.

### Lights

On the Starrypad Mini, the pads show what is happening:

| Pad           | Color           | Meaning                                                    |
| ------------- | --------------- | ---------------------------------------------------------- |
| *Record*      | Dark red        | Ready                                                      |
|               | Blinking red    | Waiting for your first hit                                 |
|               | Red             | Recording the first layer                                  |
|               | Yellow          | Adding a layer                                             |
| *Mic*         | Dark red        | Ready                                                      |
|               | Red             | Recording the first layer                                  |
|               | Yellow          | Adding a layer                                             |
|               | Green, briefly  | The recording is part of the loop                          |
|               | Orange, briefly | Nothing was heard, the loop is as before                   |
|               | Off             | No microphone                                              |
| *Play / Stop* | Orange          | Tap to stop. A white flash shows where the loop starts     |
|               | Green           | Tap to play the loop                                       |
|               | Off             | There is no loop                                           |
| All pads      | Pink            | *Play / Stop* is held: hit a pad to undo                   |
|               | Off             | *Play / Stop* is held: there is nothing to undo            |
|               | Blinking red    | *Play / Stop* is held: the loop is about to be deleted     |
| Drums         | Violet          | Ready to play                                              |
|               | Pink            | *Mic* is held: hit a pad to record onto it                 |
|               | Red             | Recording onto this pad                                    |
|               | Green, briefly  | The pad has a new sound, or its original one back          |
|               | Orange, briefly | Nothing was heard, the pad keeps its sound                 |
|               | Cyan            | *Volume* is held: the bright pads show the current volume  |

A pad is white for as long as you hold it. When musipi ends, the pads get their original colors back.

**Coming from an older version?** Your configuration still has the old top row. This changes it:

```bash
musipi assign 13 volume
musipi assign 14 record
musipi assign 15 mic
musipi assign 16 stop
```

## Loops

1. Tap *Record* and start playing. The loop begins with your first hit.
2. Tap *Record* again at the moment where the loop should start over. It keeps repeating from now on.
3. Tap *Record* to add a layer, and once more when you are done.

**The first layer decides how long the loop is.** Everything you add later keeps its place in the loop:

```
first layer             K . . . S . . .
added in several rounds . a . . . . . .   . . b . . . . .   . . . . . c . .
result                  K a b . S c . .
```

So you can start and end a layer anywhere, also across the end of the loop. What you add repeats from the
next round on, even before the layer is finished.

If the loop is stopped, *Play / Stop* starts it without recording. *Record* and *Mic* start it and add a
layer.

### With the microphone

Sing, clap or play an instrument into a USB microphone, and **wear headphones**. Otherwise, the microphone
records the loop again with every layer.

- **Add a layer:** tap *Mic* anywhere in the loop. Recording ends by itself after one full round, or
  earlier if you tap *Mic* again.
- **Start a loop:** without a loop, the first tap on *Mic* is where it begins, and the second one where it
  starts over.

If your last note is still ringing at the end, it fades away on top of the beginning. musipi brings every
recording to a similar level and takes care of the delay of the audio devices, so that layers are where
you heard them.

*Record* and *Mic* take turns: tapping one ends what the other one is recording. A recording can be up to
two minutes long.

musipi prints what the loop is doing, for example `Loop: recording`. Loops are gone after a restart.

## Sampling

With a USB microphone, any drum pad can also get a new sound:

1. Hold *Mic* and hit the pad. It stays silent.
2. Make your sound, for up to 30 seconds, then let go of *Mic*.

The pad plays the new sound a moment later. musipi cuts off the silence around it and brings it to the
same level as the drums. Tapping *Play / Stop* before letting go of *Mic* cancels the recording. Later, you
can give the pad its original drum back, see [Undo](#undo). This also works after a restart.

- The microphone also hears what is playing, so use headphones or stop the loop first.
- A loop that is playing continues, and keeps the pad's old sound where it was already used.
- Samples are kept in `~/.config/musipi/samples`, also those that are not used any more.
  `musipi assign 1 ~/.config/musipi/samples/sample-001.wav` brings an earlier one back, and
  `musipi assign 1 kick` the drum.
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

- If layers from the microphone are too early or too late, test it without your own reaction time: hold
  the headphones to the microphone and add a layer to a loop of drums. Each hit should still sound like
  one hit.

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
| `looper.py`    | Records layers and repeats them, without any I/O             |
| `sounds.py`    | Synthesizes the built-in sounds, loads audio files           |
| `midi.py`      | Receives MIDI messages, handles plugging and unplugging      |
| `lights.py`    | Sets the colors of the Starrypad Mini's pads                 |
| `audio.py`     | Passes the engine's output to the sound card, listens to the microphone |
| `recording.py` | Recordings from the microphone that become part of the loop  |
| `sampling.py`  | Turns recordings into sounds for the pads and saves them     |
| `app.py`       | Connects pads to sounds and actions                          |
| `config.py`    | Reads and edits the configuration file                       |
| `soundfont.py` | Renders SoundFont drums to WAV files                         |
| `cli.py`       | The `musipi` command                                         |

## License

[GPL-3.0-or-later](LICENSE)
