# Loop station

This document explains the design of loops and sampling. How to use them is described in the README, see
[Loops](../README.md#loops) and [Sampling](../README.md#sampling).

## Goals

- Record what is played on the pads as a loop, and add more layers on top. *(done)*
- Record sound from a microphone or instrument onto a pad. *(done)*
- Usable without a screen: every control pad has one purpose.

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
| Stopped   | Adding            | Playing         |

Ready turns into Recording with the first hit, which is the start of the loop.

- **Timing:** hits sound from the beginning of the next block, and that is the position that is
  recorded. A loop therefore repeats exactly what was heard.
- **Length:** the first layer decides how long the loop is. A hit in a later layer is stored with its
  position in the loop, no matter in which round it was played.
- **Gestures:** *Record* acts when it is pressed, not when it is released, or loops would get the wrong
  length. If *Stop* follows while it is held, undo also takes back what pressing *Record* has started.
- **Holding *Stop*** deletes the loop after a second, without waiting for the release.

## How sampling works

Holding *Mic* and hitting a pad records onto that pad until *Mic* is released. This has its own pad because
*Record* and the first hit of the next round often come at the same time when a loop is closed.

- **Undo:** musipi remembers what a sample has replaced until it is restarted, including the loudness and
  choke group of the pad.
- **Hardware:** the microphone can be a different device than the output. A sample is recorded first and
  played later, so it doesn't matter that their clocks differ slightly.
- **Input:** `AudioInput` listens all the time, because opening a microphone takes too long, but only
  keeps what comes after the pad was hit. It uses musipi's sample rate if the microphone supports it.
- **Trimming:** the first 0.1 seconds are left out, because the microphone hears the pad being hit. What
  counts as sound depends on how loud the quietest moments of the recording are.
- **Saving:** a background thread trims the recording, writes a WAV file and assigns it to the pad in the
  configuration. The audio thread never accesses files. Existing samples are never overwritten.

## Open questions

- **How should the lights show the state of the loop?** musipi already sets the colors of the pads, see
  [pad-lights.md](pad-lights.md), but they don't change while playing yet.
- **Should the timing be corrected?** Aligning hits to a grid needs a tempo, which could be derived
  from the length of the first loop.
- **Should loops survive a restart?** Samples do, because they are files. Loops could be saved too.

## Next steps

1. Feedback through the pads' lights, for loops and sampling.
2. Repeating samples and timing correction, if they are missed.
