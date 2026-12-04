# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Track the state of the decks from parsed Pro DJ Link packets.

:class:`DeckTracker` is a pure state machine: no sockets, no threads and no
clock of its own. The caller passes every packet together with a timestamp in
seconds (any monotonic origin) and asks for an immutable :class:`DeckSnapshot`
at a given time.

Per deck the tracker keeps the latest player status and how long the current
track has been playing. The playing time is accumulated only while the deck is
playing and restarts when the identity of the loaded track changes
(see ``docs/adr/0013-track-selection-audible-and-mid-track.md``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from track_id_printer.prodj.packets import KeepAlive, MixerStatus, Packet, PlayerStatus

DECK_STALE_S: Final = 2.0
"""A deck whose last status packet is older than this is ignored."""

MIXER_STALE_S: Final = 10.0
"""A mixer counts as present for this long after its last packet."""

TrackIdentity = tuple[int, int, int]
"""Loaded track as (source player, slot, rekordbox ID)."""


def track_identity(status: PlayerStatus) -> TrackIdentity:
    """Return the identity of the track loaded in the player."""
    return (status.track_source_player, status.track_slot, status.rekordbox_id)


def estimate_position_s(status: PlayerStatus) -> float | None:
    """Estimate the track position in seconds from the beat number.

    Uses the track BPM before pitch, which is the right tempo for a position
    within the track. Returns ``None`` if beat number or BPM is unknown.
    """
    if status.beat_number is None or status.beat_number < 1:
        return None
    if status.bpm is None or status.bpm <= 0:
        return None
    return (status.beat_number - 1) * 60 / status.bpm


@dataclass(frozen=True, slots=True)
class DeckState:
    """A fresh deck as seen in a snapshot."""

    device_number: int
    status: PlayerStatus
    playing_time_s: float
    """Seconds this track has been playing since it was loaded."""
    position_estimate_s: float | None
    """Position in the track from the beat number, if it can be computed."""


@dataclass(frozen=True, slots=True)
class DeckSnapshot:
    """All fresh decks at one point in time."""

    decks: tuple[DeckState, ...]
    """Fresh decks ordered by device number."""
    mixer_present: bool
    any_loading: bool
    """Whether any fresh deck is loading a track (media access must pause)."""


@dataclass(slots=True)
class _Deck:
    """Mutable bookkeeping for one deck; never leaves this module."""

    status: PlayerStatus
    seen_at: float
    identity: TrackIdentity
    playing_time_s: float = 0.0


class DeckTracker:
    """Consume packets and expose snapshots; the caller supplies all timestamps."""

    def __init__(self) -> None:
        """Create a tracker that has seen nothing yet."""
        self._decks: dict[int, _Deck] = {}
        self._mixer_seen_at: float | None = None

    def update(self, packet: Packet, now: float) -> None:
        """Feed one parsed packet received at time ``now``."""
        if isinstance(packet, PlayerStatus):
            self._update_deck(packet, now)
        elif isinstance(packet, MixerStatus) or (isinstance(packet, KeepAlive) and packet.is_mixer):
            self._mixer_seen_at = now

    def snapshot(self, now: float) -> DeckSnapshot:
        """Return the state of all decks that are fresh at time ``now``."""
        decks = tuple(
            DeckState(
                device_number=number,
                status=deck.status,
                playing_time_s=deck.playing_time_s,
                position_estimate_s=estimate_position_s(deck.status),
            )
            for number, deck in sorted(self._decks.items())
            if 0 <= now - deck.seen_at <= DECK_STALE_S
        )
        mixer_present = (
            self._mixer_seen_at is not None and 0 <= now - self._mixer_seen_at <= MIXER_STALE_S
        )
        return DeckSnapshot(
            decks=decks,
            mixer_present=mixer_present,
            any_loading=any(deck.status.is_loading for deck in decks),
        )

    def _update_deck(self, status: PlayerStatus, now: float) -> None:
        identity = track_identity(status)
        deck = self._decks.get(status.device_number)
        if deck is None or deck.identity != identity:
            self._decks[status.device_number] = _Deck(status, now, identity)
            return
        elapsed = now - deck.seen_at
        # Count the interval only if the deck was playing at its start and the
        # gap is short enough to be known; a stale gap says nothing about playback.
        if deck.status.is_playing and 0 < elapsed <= DECK_STALE_S:
            deck.playing_time_s += elapsed
        deck.status = status
        deck.seen_at = now
