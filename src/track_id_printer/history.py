# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""History of the tracks that were played, for the tracklist receipt.

:class:`TrackHistory` is fed with source snapshots and has no clock of its
own. A track counts as played once it has been audible long enough (see
docs/settings.md, "Tracklist receipt"): :data:`ON_AIR_THRESHOLD_S` seconds on
air while a link-capable mixer is present, otherwise
:data:`PLAYING_THRESHOLD_S` seconds of playing time. The history lives in RAM
only and keeps at most :data:`MAX_ENTRIES` entries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from track_id_printer.library.pdb import TrackInfo
from track_id_printer.prodj.state import DECK_STALE_S, TrackIdentity, track_identity
from track_id_printer.sources import EnrichedDeck, SourceSnapshot

ON_AIR_THRESHOLD_S: Final = 10.0
"""Seconds on air after which a track counts as played (link-capable mixer present)."""

PLAYING_THRESHOLD_S: Final = 60.0
"""Seconds of playing time after which a track counts as played (no mixer)."""

MAX_ENTRIES: Final = 50
"""Entries kept in RAM; the oldest one is dropped first."""

MAX_GAP_S: Final = DECK_STALE_S
"""Longest interval between two updates that still counts as time played."""


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """A track that was played."""

    identity: TrackIdentity
    track: TrackInfo
    first_played: float
    """When the track first became audible, in the time base of the snapshots."""


@dataclass(slots=True)
class _DeckProgress:
    """What is known about the track currently loaded in one deck."""

    identity: TrackIdentity
    playing_s: float = 0.0
    on_air_s: float = 0.0
    audible_since: float | None = None
    """Start of the first audible moment of this load; ``None`` while not yet audible."""
    recorded: bool = False


class TrackHistory:
    """Played tracks, fed with source snapshots.

    :meth:`update` has to be called regularly (about once per second or more
    often); an interval longer than :data:`MAX_GAP_S` counts as unknown and
    adds no playing time.
    """

    def __init__(self) -> None:
        """Create an empty history."""
        self._entries: list[HistoryEntry] = []  # ordered by first_played, oldest first
        self._progress: dict[int, _DeckProgress] = {}
        self._last_update: float | None = None

    def __len__(self) -> int:
        """Return the number of entries."""
        return len(self._entries)

    def recent(self, n: int) -> tuple[HistoryEntry, ...]:
        """Return up to ``n`` entries, newest first."""
        if n <= 0:
            return ()
        return tuple(reversed(self._entries[-n:]))

    def update(self, snapshot: SourceSnapshot, now: float) -> None:
        """Account the time since the last update and record tracks that count as played."""
        elapsed = self._elapsed(now)
        present = {enriched.deck.device_number for enriched in snapshot.decks}
        for number in list(self._progress):
            if number not in present:
                del self._progress[number]
        due: list[HistoryEntry] = []
        for enriched in snapshot.decks:
            entry = self._advance(enriched, snapshot.mixer_present, now, elapsed)
            if entry is not None:
                due.append(entry)
        for entry in sorted(due, key=lambda e: e.first_played):
            self._record(entry)

    def _elapsed(self, now: float) -> float:
        previous = self._last_update
        if previous is not None and now < previous:
            return 0.0  # Time went backwards: ignore, keep the latest time as reference.
        self._last_update = now
        if previous is None or now - previous > MAX_GAP_S:
            return 0.0
        return now - previous

    def _advance(
        self, enriched: EnrichedDeck, mixer_present: bool, now: float, elapsed: float
    ) -> HistoryEntry | None:
        deck = enriched.deck
        identity = track_identity(deck.status)
        progress = self._progress.get(deck.device_number)
        if progress is None or progress.identity != identity:
            progress = _DeckProgress(identity)
            self._progress[deck.device_number] = progress
        audible = deck.status.is_playing and (deck.status.on_air or not mixer_present)
        if deck.status.is_playing:
            progress.playing_s += elapsed
        if deck.status.is_playing and deck.status.on_air:
            progress.on_air_s += elapsed
        if audible and progress.audible_since is None:
            progress.audible_since = now
        if progress.recorded or enriched.track is None or progress.audible_since is None:
            return None
        reached = progress.on_air_s if mixer_present else progress.playing_s
        threshold = ON_AIR_THRESHOLD_S if mixer_present else PLAYING_THRESHOLD_S
        if reached < threshold:
            return None
        progress.recorded = True
        return HistoryEntry(identity, enriched.track, progress.audible_since)

    def _record(self, entry: HistoryEntry) -> None:
        # Metadata may arrive late, so an entry can belong before ones recorded
        # earlier: insert by start time (after equal times), then merge repeats
        # and trim, so the order and the limit never depend on resolution time.
        position = len(self._entries)
        while position > 0 and self._entries[position - 1].first_played > entry.first_played:
            position -= 1
        self._entries.insert(position, entry)
        merged: list[HistoryEntry] = []
        for item in self._entries:
            if not merged or merged[-1].identity != item.identity:
                merged.append(item)  # The same track directly after itself is one entry.
        self._entries = merged[-MAX_ENTRIES:]
