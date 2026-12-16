# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decide which track(s) count as "currently playing".

Pure functions over deck snapshots (ADR 0013): decks that are playing, audible
(on air if a link-capable mixer is present) and mid-track, tempo master first,
with a fallback (ADR 0023: with a mixer only an on-air deck, without one the
playing master). Returns nothing when title and artist are unknown, so the
device never prints a wrong or empty track.

Public API: :func:`select_tracks` takes :class:`SelectionInput` items, the
mixer presence and :class:`SelectionSettings`, and returns a
:class:`SelectionResult` with the tracks and a :class:`Reason` for every deck.
"""

from track_id_printer.selection.rule import (
    Reason,
    SelectionInput,
    SelectionResult,
    SelectionSettings,
    played_position_s,
    select_tracks,
)

__all__ = [
    "Reason",
    "SelectionInput",
    "SelectionResult",
    "SelectionSettings",
    "played_position_s",
    "select_tracks",
]
