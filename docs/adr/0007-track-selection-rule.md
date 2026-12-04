# 0007: Track selection rule

- Status: superseded by [0013](0013-track-selection-audible-and-mid-track.md)
- Date: 2026-12-04

## Context

Several decks can be loaded and even playing at the same time, for example
during a transition or while a DJ pre-listens on headphones. The device must
decide what "currently playing" means, and it must never print a wrong track.

## Decision

1. A deck is a candidate if its status is fresh, it is playing (playing or
   looping), and its metadata are resolved.
2. **With on-air information** (a link-capable mixer is present): all
   candidates that are on air.
3. **Without on-air information:** all candidates — normally that is just the
   playing tempo master; during a transition it is every playing deck.
4. Order: tempo master first, then by device number.
5. No candidate: print nothing; the LED ring does not breathe.

The rule is a pure function in `selection` with exhaustive table-driven tests.

## Consequences

- During transitions, the receipt can list two (or more) tracks. This is
  intended: both are audible.
- Without a mixer on the network, a deck that is playing silently (fader
  down) is printed as well. A link-capable mixer removes this case.
- Decks whose metadata could not be read are never printed, even if they are
  playing.

## Alternatives considered

- **Only the tempo master:** wrong during transitions and when the DJ does not
  use sync (the master flag may stay on the outgoing deck).
- **Most recently started deck:** a heuristic that is wrong when the DJ
  restarts the outgoing deck or cues on headphones.
