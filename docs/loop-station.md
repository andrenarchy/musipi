# Loop station (planned)

This is the design for the next version. Nothing described here is implemented yet, except that the
control row and the reserved *Record* pad already exist.

## Goals

- Record what is played on the pads as a loop, and add more layers on top.
- Record sound from a microphone or instrument onto a pad.
- Usable without a screen, with nothing to remember but two pads.

## Hardware

The Raspberry Pi 4 has no audio input. Sampling needs a USB audio interface with an input, used for
output as well so that both run on the same clock. Pad loops also work with the headphone jack.

## Controls

The top row stays as it is: *Volume −*, *Volume +*, *Record*, *Stop*.

| Gesture                       | Effect                                                             |
| ----------------------------- | ------------------------------------------------------------------ |
| Press *Record*                | Get ready; recording starts with the first hit                     |
| Press *Record* again          | The loop is complete and plays from the start                      |
| Press *Record* while looping  | Start or stop adding a layer                                       |
| Hold *Record* and hit a pad   | Sample the audio input onto that pad until *Record* is released    |
| Hold *Record* and press *Stop* | Remove the last layer                                             |
| Press *Stop*                  | Silence everything and stop the loop; *Record* starts it again     |
| Hold *Stop* for a second      | Delete the loop                                                    |

*Record* has to act when it is pressed, not when it is released, or loops would get the wrong length.
This works with the combinations because pressing it while idle or looping changes nothing audible: if a
second pad follows while it is held, getting ready or adding a layer is simply cancelled.

## One mechanism for both kinds of recording

**Pad loops are stored as hits, not as audio.** A layer is a list of `(frame, pad, velocity)`. That
makes layers tiny, undo trivial, and leaves room for correcting the timing later.

**Sampled audio becomes the sound of a pad**, exactly like a WAV file assigned with `musipi assign`.
Playing that pad while recording a loop puts the sample into the loop.

So there is only one kind of loop, and sampling adds nothing to it but new sounds. For long phrases
(such as a guitar riff), a pad could get a `loop = true` setting that repeats its sound until it is
hit again.

## Changes to the code

1. **Clock:** `Engine` counts the frames it has rendered, and voices can start in the middle of a
   block. Hits currently start at the beginning of the next block, so recording that position
   reproduces exactly what was heard.
2. **Looper:** a new `looper.py` with the states *empty*, *ready*, *recording*, *playing*, *adding*
   and *stopped*. It belongs to the audio thread: `Engine.render` asks it for the hits in each block.
   Commands reach it through the queue that already carries the hits. Like the engine, it does no I/O
   and can be tested without hardware.
3. **Gestures:** `PadController` also handles note off messages, to know which pads are held. The
   Starrypad Mini sends them.
4. **Input:** `AudioOutput` opens a `sounddevice.Stream` with input and output. The callback copies the
   input into a buffer allocated in advance; 30 seconds of stereo take about 12 MB.
5. **Saving samples:** a background thread cuts off the silence at the start, writes a WAV file and
   assigns it to the pad. The audio thread must never access files.

## Open questions

- **Can the pads' lights be controlled over MIDI?** They would be the best way to show whether musipi
  is recording. The Donner page checked so far only mentions lighting in its own MDI Suite software.
  The Starrypad Mini has three MIDI ports: "Master" is the one to play on, "Private" may be the one
  that software uses, and the third has no name. The alternative is a short click when recording starts and stops.
- **Should the timing be corrected?** Aligning hits to a grid needs a tempo, which could be derived
  from the length of the first loop.
- **Should loops survive a restart?** Samples do, because they are files. Loops could be saved too.

## Order of implementation

1. Clock and looper for pad loops. Useful on its own, without new hardware.
2. Undo, delete, and feedback through lights or clicks.
3. USB audio input and sampling onto pads.
4. Repeating samples and timing correction, if they are missed.
