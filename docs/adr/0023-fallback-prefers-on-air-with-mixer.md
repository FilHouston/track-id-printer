# 0023: Selection fallback prefers on-air decks when a mixer is present

- Status: accepted (amends [0013](0013-track-selection-audible-and-mid-track.md))
- Date: 2026-12-16

## Context

ADR 0013 lets the fallback run when the strict pass finds no deck that is
audible and mid-track. The fallback chose the playing tempo master first, then
a playing on-air deck, then any playing deck. With a link-capable mixer this
can print the track nobody is hearing:

- Deck 1 is tempo master, faded out (not on air) and at 287 of 300 s.
- Deck 2 is on air at 15 of 300 s.

Deck 1 fails the strict pass (off air, after the window), deck 2 fails it too
(before the window). The fallback then picked deck 1 because it is the master,
although the mixer says it is silent. ADR 0013 accepted this as a trade-off,
but it contradicts the purpose of the on-air information.

## Decision

The fallback depends on whether a link-capable mixer is present.

- **With a mixer:** the fallback considers only playing decks that are on air
  and have title and artist. The time window is relaxed, so an on-air deck
  outside 10-90 % of its track qualifies. Order: tempo master, then device
  number. A deck that is not on air is never chosen, even if it is the tempo
  master.
- **Without a mixer:** unchanged from ADR 0013: the playing tempo master, then
  a playing on-air deck, then any playing deck, each with title and artist.

If no deck is eligible, nothing is selected: no receipt is printed and the LED
ring does not breathe. The LED ring and the status page use the same function
as the button, so the light still never promises a receipt that the button
would not deliver. A deck that is off air with a mixer present is reported
with the existing reason `not_on_air`; no new reason is needed.

The strict pass, the cooldown and the settings are unchanged.

## Consequences

- With a mixer, the button never prints a track the mixer reports as silent.
- If the only on-air deck has no resolved title and artist, or no deck is on
  air (for example all faders down), a press prints nothing and the LED ring
  stays off, even while a deck plays.
- Setups without a mixer behave as before.

## Alternatives considered

- **Keep ADR 0013:** simple, but prints the faded-out master in the situation
  above.
- **Disable the fallback with a mixer entirely:** would print nothing for the
  first 10 % and the last 10 % of the only audible track, which makes the
  button feel broken.
