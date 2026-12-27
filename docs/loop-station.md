# Loop station

Loops of pad hits are implemented, see [Loops](../README.md#loops) in the README for how to use them.
Sampling is planned. This document explains the design of both.

## Goals

- Record what is played on the pads as a loop, and add more layers on top. *(done)*
- Record sound from a microphone or instrument onto a pad. *(planned)*
- Usable without a screen, with nothing to remember but two pads.

## One mechanism for both kinds of recording

**Pad loops are stored as hits, not as audio.** A layer is a list of hits with their position in the
loop. That makes layers tiny, undo trivial, and leaves room for correcting the timing later.

**Sampled audio becomes the sound of a pad**, exactly like a WAV file assigned with `musipi assign`.
Playing that pad while recording a loop puts the sample into the loop.

So there is only one kind of loop, and sampling adds nothing to it but new sounds. For long phrases
(such as a guitar riff), a pad could get a `loop = true` setting that repeats its sound until it is
hit again.

## How the looper works

`Looper` belongs to the audio thread. Hits and commands reach it through the engine's queue, and
`Engine.render` asks it in every block which hits are due. It is always in one of these states:

| State     | *Record* leads to | *Stop* leads to |
| --------- | ----------------- | --------------- |
| Empty     | Ready             | Empty           |
| Ready     | Empty             | Empty           |
| Recording | Playing           | Stopped         |
| Playing   | Adding            | Stopped         |
| Adding    | Playing           | Stopped         |
| Stopped   | Playing           | Stopped         |

Ready turns into Recording with the first hit, which is the start of the loop.

- **Timing:** hits sound from the beginning of the next block, and that is the position that is
  recorded. A loop therefore repeats exactly what was heard.
- **Gestures:** *Record* acts when it is pressed, not when it is released, or loops would get the wrong
  length. If *Stop* follows while it is held, undo also takes back what pressing *Record* has started.

## Sampling (planned)

Hold *Record* and hit a pad to sample the audio input onto that pad until *Record* is released.
Currently, that hit is simply recorded into the loop.

- **Hardware:** the Raspberry Pi 4 has no audio input. Sampling needs a USB audio interface with an
  input, used for output as well so that both run on the same clock.
- **Input:** `AudioOutput` opens a `sounddevice.Stream` with input and output. The callback copies the
  input into a buffer allocated in advance; 30 seconds of stereo take about 12 MB.
- **Saving:** a background thread cuts off the silence at the start, writes a WAV file and assigns it
  to the pad. The audio thread must never access files.

## Open questions

- **How can musipi show that it is recording?** The pads' lights would be best, if they can be
  controlled over MIDI. The Donner page checked so far only mentions lighting in its own MDI Suite
  software. The Starrypad Mini has three MIDI ports: "Master" is the one to play on, "Private" may be
  the one that software uses, and the third has no name. The alternative is a short click when
  recording starts and stops.
- **Should the timing be corrected?** Aligning hits to a grid needs a tempo, which could be derived
  from the length of the first loop.
- **Should loops survive a restart?** Samples will, because they are files. Loops could be saved too.

## Next steps

1. Feedback through lights or clicks.
2. USB audio input and sampling onto pads.
3. Repeating samples and timing correction, if they are missed.
