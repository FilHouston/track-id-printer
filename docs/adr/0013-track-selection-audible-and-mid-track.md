# 0013: Track selection: audible and mid-track

- Status: accepted, amended by [0023](0023-fallback-prefers-on-air-with-mixer.md)
  (fallback with a mixer)
- Date: 2026-12-04
- Supersedes: [0007](0007-track-selection-rule.md)

## Context

ADR 0007 printed every playing deck when no on-air information is available.
Experience with a comparable installation showed two problems:

- A track that has been mixed out (fader down) often keeps playing until its
  end and keeps the tempo-master flag. "The master" or "everything that plays"
  then includes exactly the track a guest is *not* hearing.
- A deck that started a few seconds ago (the next track being brought in) is
  rarely the track someone presses the button for; neither is one that is
  about to end.

## Decision

`selection` returns at most `max_tracks` tracks (default 2), in two passes.

**Strict pass.** A deck qualifies if all of the following hold:

1. Its status is fresh and it is playing (playing or looping).
2. Its metadata are resolved: title, artist and track duration.
3. It is audible: if a link-capable mixer is present on the network, the deck
   must be on air. Without such a mixer the on-air flag is meaningless and is
   ignored.
4. It is mid-track: the played position is between `min_percent` (default 10)
   and `max_percent` (default 90) of the track duration. The position is the
   one the player reports where available, otherwise the time the deck has
   been playing this track. A reported position beyond 1.5× the duration is
   treated as implausible and replaced by the playing time.

Qualifying decks are ordered tempo master first, then on air, then by device
number. The same track on two decks is printed once.

**Fallback.** (Amended by [ADR 0023](0023-fallback-prefers-on-air-with-mixer.md):
with a link-capable mixer only a playing on-air deck is eligible.) If the
strict pass yields nothing, the result is the first
non-empty one of: the playing tempo master, a playing on-air deck, any playing
deck — each restricted to decks with resolved metadata. A track that would
print without title and artist is never selected.

**Nothing.** If both passes yield nothing, nothing is printed and the LED ring
does not breathe. The LED uses the same function as the print, so the light
never promises a receipt that the button would not deliver.

**Cooldown.** After a print, the button is ignored and the LED ring stays off
for 10 seconds (default; the cooldown is adjustable, and the accounting
is refined in the [architecture](../architecture.md#service)). The cooldown
(and the receipts-per-minute limit) starts when the receipt has been transferred to the printer, not when it is queued. A receipt
that never reached the printer only starts a short guard of a few seconds
against a double press, so the button works again as soon as the printer does;
a connection that breaks mid-receipt counts as printed, because part of it may
be on paper.

The tempo-master deck is marked on the receipt when more than one track is
printed, so the reader can tell which one was carrying the room.

The rule is a pure function with table-driven tests; `max_tracks`,
`min_percent` and `max_percent` are settings.

## Consequences

- With a link-capable mixer, a faded-out deck that keeps running is no longer
  printed in the strict pass.
- During a transition the receipt shows up to two tracks, master first.
- The fallback can still pick the playing master even if it is not on air
  (for example in the first 10 % of the only audible track). This keeps the
  button responsive; the strict pass covers the common cases. (With a mixer
  this no longer applies, see ADR 0023.)
- The selection needs the track duration from `export.pdb` and a position
  estimate per deck, so `prodj` must track playing time per deck and track.

## Alternatives considered

- **ADR 0007 (all playing decks):** prints faded-out tracks without a mixer
  and the outgoing track with a mixer if it is still on air at the end.
- **Only the tempo master:** wrong whenever the master flag stays on a track
  that has been mixed out.
