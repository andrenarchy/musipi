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

- **Hardware:** the Raspberry Pi 4 has no audio input, so sampling needs a USB microphone or audio
  interface. It can be a different device than the output: a sample is recorded first and played later,
  so it doesn't matter that their clocks differ slightly.
- **Input:** a separate `sounddevice.InputStream`, with a sample rate that the device supports. Its
  callback copies the input into a buffer allocated in advance; 30 seconds of stereo take about 12 MB.
  `sounds.resample` converts the result to musipi's sample rate.
- **Saving:** a background thread cuts off the silence at the start, writes a WAV file and assigns it
  to the pad. The audio thread must never access files.

## Open questions

- **How should the lights show the state of the loop?** musipi already sets the colors of the pads, see
  [pad-lights.md](pad-lights.md), but they don't change while playing yet.
- **Should the timing be corrected?** Aligning hits to a grid needs a tempo, which could be derived
  from the length of the first loop.
- **Should loops survive a restart?** Samples will, because they are files. Loops could be saved too.

## Next steps

1. Feedback through the pads' lights.
2. Audio input and sampling onto pads.
3. Repeating samples and timing correction, if they are missed.
