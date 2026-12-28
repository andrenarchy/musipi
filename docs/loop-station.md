# Loop station

This document explains the design of loops and sampling. How to use them is described in the README, see
[Loops](../README.md#loops) and [Sampling](../README.md#sampling).

## Goals

- Record what is played on the pads as a loop, and add more layers on top. *(done)*
- Record sound from a microphone or instrument, into the loop or onto a pad. *(done)*
- Usable without a screen: every control pad has one purpose.

## One mechanism for everything

**Loops are stored as hits, not as mixed audio.** A layer is a list of hits with their position in the
loop. That makes layers tiny, undo trivial, and leaves room for correcting the timing later.

**What the microphone adds to the loop is a layer with a single long hit.** So stopping, repeating and undo
work the same for both.

**What is recorded onto a pad becomes the sound of that pad**, exactly like a WAV file assigned with
`musipi assign`. Playing that pad while recording a loop puts the sample into the loop.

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
  length. *Stop* acts when it is released, because it can also be held to undo something while the loop
  plays. Only while the first layer is recorded, it acts immediately, again because of the length.
- **Undo:** layers are removed from the last to the first, including one that is not complete yet.
- **Lights:** the pads show the state of the loop, see [pad-lights.md](pad-lights.md).
- **Holding *Stop*** deletes the loop after five seconds, unless something was undone in the meantime.

## How the microphone gets into the loop

- **No gap:** a `Recording` can be played while the microphone is still adding to it. When the round is
  over, it starts again from its beginning, although its last moments have not arrived yet.
- **Timing:** the microphone hears a sound together with what is audible at that moment. This was computed
  earlier, and the recording arrives later. PortAudio tells when each block is heard or was recorded, so
  musipi can put the recording where it belongs. `test_recording.py` checks this in a simulated room.
- **Clocks:** two audio devices never run at exactly the same speed. This doesn't add up, because the
  recording starts together with the loop in every round.
- **The end:** after the round, recording goes on until the sound has faded away, for up to 4 seconds. The
  next round has already begun by then, so this is heard on top of its beginning. If the sound gets louder
  again, something new has begun, which doesn't belong to the recording any more.
- **Starting in the middle:** a recording usually doesn't begin where the loop begins. When a stopped loop
  is started, recordings that go across its beginning are continued from the right moment.
- **Gestures:** *Mic* starts recording when it is pressed. If a drum pad follows while it is held, this is
  taken back. Only a stopped loop waits for the release, because it has to stay silent for sampling.
- **Silence** doesn't become a layer.

## How sampling works

Holding *Mic* and hitting a pad records onto that pad until *Mic* is released. This has its own pad because
*Record* and the first hit of the next round often come at the same time when a loop is closed.

- **Undo:** the configuration remembers what a pad was before the first recording, including its loudness
  and choke group. Pads from older versions, which didn't do that, get the standard drum of their place.
- **Input:** `AudioInput` listens all the time, because opening a microphone takes too long, but only
  keeps what comes after the pad was hit. It uses musipi's sample rate if the microphone supports it.
- **Trimming:** the first 0.1 seconds are left out, because the microphone hears the pad being hit. What
  counts as sound depends on how loud the quietest moments of the recording are.
- **Saving:** a background thread trims the recording, writes a WAV file and assigns it to the pad in the
  configuration. The audio thread never accesses files. Existing samples are never overwritten.

## Open questions

- **Should the timing be corrected?** Aligning hits to a grid needs a tempo, which could be derived
  from the length of the first loop.
- **Should loops survive a restart?** Samples do, because they are files. Loops could be saved too.

## Next steps

1. Layers that are longer than the first one, if they are missed.
2. Timing correction, if it is missed.
