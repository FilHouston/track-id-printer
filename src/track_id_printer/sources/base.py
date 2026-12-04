# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The transport-independent view of what is playing.

Selection, layout and printing only see :class:`SourceSnapshot` and
:class:`track_id_printer.selection.SelectionInput`; nothing in them depends on
Pro DJ Link. A concrete source implements :class:`TrackSource`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from track_id_printer.library.pdb import TrackInfo
from track_id_printer.prodj.state import DeckState, track_identity
from track_id_printer.selection import SelectionInput


@dataclass(frozen=True, slots=True)
class EnrichedDeck:
    """A fresh deck together with the metadata of its loaded track."""

    deck: DeckState
    track: TrackInfo | None
    """Resolved metadata, or ``None`` while it is not (yet) available."""


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    """All fresh decks at one point in time, with metadata where known."""

    decks: tuple[EnrichedDeck, ...]
    """Fresh decks ordered by device number."""
    mixer_present: bool


class TrackSource(Protocol):
    """Anything that can report the current decks with their tracks."""

    def snapshot(self, now: float) -> SourceSnapshot:
        """Return the state at time ``now`` (seconds, same origin as the inputs)."""


def to_selection_inputs(snapshot: SourceSnapshot) -> tuple[SelectionInput, ...]:
    """Map every deck of a snapshot to an input of the selection rule."""
    return tuple(_to_selection_input(enriched) for enriched in snapshot.decks)


def _to_selection_input(enriched: EnrichedDeck) -> SelectionInput:
    deck, track = enriched.deck, enriched.track
    status = deck.status
    return SelectionInput(
        device_number=deck.device_number,
        is_playing=status.is_playing,
        on_air=status.on_air,
        tempo_master=status.tempo_master,
        track_key=track_identity(status),
        title=track.title if track is not None else None,
        artist=track.artist if track is not None else None,
        duration_s=float(track.duration_s) if track is not None else None,
        position_s=deck.position_estimate_s,
        playing_time_s=deck.playing_time_s,
    )
