# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The track selection rule of ADR 0013 as a pure function."""

from __future__ import annotations

import enum
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

_IMPLAUSIBLE_POSITION_FACTOR: Final = 1.5
"""A reported position beyond this multiple of the duration is not trusted."""


class Reason(enum.Enum):
    """Why a deck was or was not selected."""

    SELECTED = "selected"
    SELECTED_FALLBACK = "selected_fallback"
    NOT_PLAYING = "not_playing"
    METADATA_MISSING = "metadata_missing"
    NOT_ON_AIR = "not_on_air"
    BEFORE_WINDOW = "before_window"
    AFTER_WINDOW = "after_window"
    DUPLICATE = "duplicate"
    OVER_LIMIT = "over_limit"


@dataclass(frozen=True, slots=True)
class SelectionSettings:
    """Tunable parameters of the rule."""

    max_tracks: int = 2
    min_percent: float = 10.0
    max_percent: float = 90.0


@dataclass(frozen=True, slots=True)
class SelectionInput:
    """A fresh deck with resolved metadata."""

    device_number: int
    is_playing: bool
    on_air: bool
    tempo_master: bool
    track_key: Hashable
    """Identity of the loaded track; equal keys mean the same track."""
    title: str | None
    artist: str | None
    duration_s: float | None
    position_s: float | None
    """Position reported or estimated by the player, if any."""
    playing_time_s: float
    """Seconds the deck has been playing this track."""

    @property
    def has_title_and_artist(self) -> bool:
        """Whether both title and artist are known and non-empty."""
        return bool(self.title) and bool(self.artist)


@dataclass(frozen=True, slots=True)
class SelectionResult:
    """Selected tracks, best first, and the reason for every deck."""

    tracks: tuple[SelectionInput, ...]
    reasons: Mapping[int, Reason]


def select_tracks(
    decks: Sequence[SelectionInput],
    *,
    mixer_present: bool,
    settings: SelectionSettings = SelectionSettings(),
) -> SelectionResult:
    """Pick the tracks to print according to ADR 0013."""
    reasons: dict[int, Reason] = {}
    qualifying: list[SelectionInput] = []
    for deck in decks:
        reason = _strict_reason(deck, mixer_present, settings)
        if reason is None:
            qualifying.append(deck)
        else:
            reasons[deck.device_number] = reason

    selected: list[SelectionInput] = []
    seen_keys: set[Hashable] = set()
    for deck in sorted(qualifying, key=_order_key):
        if deck.track_key in seen_keys:
            reasons[deck.device_number] = Reason.DUPLICATE
        elif len(selected) >= settings.max_tracks:
            reasons[deck.device_number] = Reason.OVER_LIMIT
        else:
            seen_keys.add(deck.track_key)
            selected.append(deck)
            reasons[deck.device_number] = Reason.SELECTED

    if not selected:
        fallback = _fallback(decks, mixer_present)
        if fallback is not None:
            selected.append(fallback)
            reasons[fallback.device_number] = Reason.SELECTED_FALLBACK

    return SelectionResult(tracks=tuple(selected), reasons=MappingProxyType(reasons))


def played_position_s(deck: SelectionInput) -> float:
    """Return the played position: the reported one if plausible, else the playing time."""
    duration = deck.duration_s or 0.0
    position = deck.position_s
    if position is not None and 0 <= position <= _IMPLAUSIBLE_POSITION_FACTOR * duration:
        return position
    return deck.playing_time_s


def _order_key(deck: SelectionInput) -> tuple[bool, bool, int]:
    """Sort key: tempo master first, then on air, then device number."""
    return (not deck.tempo_master, not deck.on_air, deck.device_number)


def _strict_reason(
    deck: SelectionInput, mixer_present: bool, settings: SelectionSettings
) -> Reason | None:
    """Return why the deck fails the strict pass, or ``None`` if it qualifies."""
    if not deck.is_playing:
        return Reason.NOT_PLAYING
    if not deck.has_title_and_artist or deck.duration_s is None or deck.duration_s <= 0:
        return Reason.METADATA_MISSING
    if mixer_present and not deck.on_air:
        return Reason.NOT_ON_AIR
    percent = played_position_s(deck) / deck.duration_s * 100
    if percent < settings.min_percent:
        return Reason.BEFORE_WINDOW
    if percent > settings.max_percent:
        return Reason.AFTER_WINDOW
    return None


def _fallback(decks: Sequence[SelectionInput], mixer_present: bool) -> SelectionInput | None:
    """Pick the deck to print when the strict pass found nothing (ADR 0023).

    With a link-capable mixer only a playing on-air deck with known title and
    artist qualifies, regardless of its position in the track. Without a mixer
    the first non-empty group of tempo master, on-air deck and any deck wins.
    """
    candidates = sorted(
        (d for d in decks if d.is_playing and d.has_title_and_artist), key=_order_key
    )
    if mixer_present:
        on_air = [d for d in candidates if d.on_air]
        return on_air[0] if on_air else None
    for group in (
        [d for d in candidates if d.tempo_master],
        [d for d in candidates if d.on_air],
        candidates,
    ):
        if group:
            return group[0]
    return None
