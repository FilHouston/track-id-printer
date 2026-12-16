# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the track selection rule (ADR 0013)."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from track_id_printer.selection import (
    Reason,
    SelectionInput,
    SelectionSettings,
    played_position_s,
    select_tracks,
)

DURATION = 300.0


def deck(
    number: int,
    *,
    playing: bool = True,
    on_air: bool = False,
    master: bool = False,
    key: object | None = None,
    title: str | None = "Title",
    artist: str | None = "Artist",
    duration: float | None = DURATION,
    position: float | None = 150.0,
    playing_time: float = 150.0,
) -> SelectionInput:
    return SelectionInput(
        device_number=number,
        is_playing=playing,
        on_air=on_air,
        tempo_master=master,
        track_key=key if key is not None else ("track", number),
        title=title,
        artist=artist,
        duration_s=duration,
        position_s=position,
        playing_time_s=playing_time,
    )


@dataclass
class Case:
    id: str
    decks: list[SelectionInput]
    selected: list[int]
    reasons: dict[int, Reason]
    mixer: bool = False
    settings: SelectionSettings = field(default_factory=SelectionSettings)


CASES = [
    Case("single deck mid-track", [deck(1)], [1], {1: Reason.SELECTED}),
    Case(
        "transition, master first",
        [deck(1, on_air=True), deck(2, on_air=True, master=True)],
        [2, 1],
        {1: Reason.SELECTED, 2: Reason.SELECTED},
        mixer=True,
    ),
    Case(
        "order without master: on air before device number",
        [deck(1), deck(2, on_air=True)],
        [2, 1],
        {1: Reason.SELECTED, 2: Reason.SELECTED},
    ),
    Case(
        "mixed-out master with mixer is excluded",
        [deck(1, master=True, on_air=False), deck(2, on_air=True)],
        [2],
        {1: Reason.NOT_ON_AIR, 2: Reason.SELECTED},
        mixer=True,
    ),
    Case(
        "mixed-out master without mixer is included",
        [deck(1, master=True, on_air=False), deck(2, on_air=True)],
        [1, 2],
        {1: Reason.SELECTED, 2: Reason.SELECTED},
    ),
    Case(
        "track just started: fallback picks master",
        [deck(1, master=True, position=5.0), deck(2, position=5.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK, 2: Reason.BEFORE_WINDOW},
    ),
    Case(
        "track nearly finished: fallback",
        [deck(1, position=290.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK},
    ),
    Case(
        "fallback prefers on air over plain playing",
        [deck(1, position=5.0), deck(2, position=5.0, on_air=True)],
        [2],
        {1: Reason.BEFORE_WINDOW, 2: Reason.SELECTED_FALLBACK},
    ),
    Case(
        "fallback takes any playing deck",
        [deck(2, position=5.0), deck(1, position=295.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK, 2: Reason.BEFORE_WINDOW},
    ),
    Case(
        "fallback without mixer may pick the master that is not on air",
        [deck(1, master=True, position=5.0), deck(2, on_air=True, position=5.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK, 2: Reason.BEFORE_WINDOW},
    ),
    Case(
        "fallback with mixer never picks a master that is not on air",
        [deck(1, master=True, position=5.0), deck(2, on_air=True, position=5.0)],
        [2],
        {1: Reason.NOT_ON_AIR, 2: Reason.SELECTED_FALLBACK},
        mixer=True,
    ),
    Case(
        "regression: off-air master near the end loses to on-air deck at the start",
        [deck(1, master=True, position=287.0), deck(2, on_air=True, position=15.0)],
        [2],
        {1: Reason.NOT_ON_AIR, 2: Reason.SELECTED_FALLBACK},
        mixer=True,
    ),
    Case(
        "same situation without mixer keeps the master",
        [deck(1, master=True, position=287.0), deck(2, on_air=True, position=15.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK, 2: Reason.BEFORE_WINDOW},
    ),
    Case(
        "mixer present and no deck on air gives nothing",
        [deck(1, master=True, position=287.0), deck(2, position=15.0)],
        [],
        {1: Reason.NOT_ON_AIR, 2: Reason.NOT_ON_AIR},
        mixer=True,
    ),
    Case(
        "mixer present: on-air fallback ignores the window, master before device number",
        [
            deck(1, on_air=True, position=295.0),
            deck(2, on_air=True, master=True, position=2.0),
        ],
        [2],
        {1: Reason.AFTER_WINDOW, 2: Reason.SELECTED_FALLBACK},
        mixer=True,
    ),
    Case(
        "mixer present: on-air fallback needs title and artist",
        [deck(1, on_air=True, position=5.0, title=None), deck(2, master=True, position=5.0)],
        [],
        {1: Reason.METADATA_MISSING, 2: Reason.NOT_ON_AIR},
        mixer=True,
    ),
    Case(
        "mixer present: on-air fallback works without duration",
        [deck(1, on_air=True, duration=None)],
        [1],
        {1: Reason.SELECTED_FALLBACK},
        mixer=True,
    ),
    Case(
        "fallback works without duration",
        [deck(1, duration=None, master=True)],
        [1],
        {1: Reason.SELECTED_FALLBACK},
    ),
    Case(
        "missing title is never selected, not even by fallback",
        [deck(1, title=None, master=True)],
        [],
        {1: Reason.METADATA_MISSING},
    ),
    Case(
        "empty artist is missing",
        [deck(1, artist="")],
        [],
        {1: Reason.METADATA_MISSING},
    ),
    Case(
        "zero duration is missing metadata",
        [deck(1, duration=0.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK},
    ),
    Case(
        "metadata-less master does not block a valid deck",
        [deck(1, title=None, master=True), deck(2)],
        [2],
        {1: Reason.METADATA_MISSING, 2: Reason.SELECTED},
    ),
    Case(
        "same track on two decks is selected once",
        [deck(1, key="x", master=True), deck(2, key="x")],
        [1],
        {1: Reason.SELECTED, 2: Reason.DUPLICATE},
    ),
    Case(
        "max_tracks=1",
        [deck(1, master=True), deck(2)],
        [1],
        {1: Reason.SELECTED, 2: Reason.OVER_LIMIT},
        settings=SelectionSettings(max_tracks=1),
    ),
    Case(
        "implausible position falls back to playing time",
        [deck(1, position=900.0, playing_time=150.0)],
        [1],
        {1: Reason.SELECTED},
    ),
    Case(
        "implausible position with small playing time is before window",
        [deck(1, position=900.0, playing_time=3.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK},
    ),
    Case(
        "negative position falls back to playing time",
        [deck(1, position=-5.0, playing_time=150.0)],
        [1],
        {1: Reason.SELECTED},
    ),
    Case(
        "missing position uses playing time",
        [deck(1, position=None, playing_time=100.0)],
        [1],
        {1: Reason.SELECTED},
    ),
    Case(
        "window borders are inclusive",
        [deck(1, position=30.0), deck(2, position=270.0)],
        [1, 2],
        {1: Reason.SELECTED, 2: Reason.SELECTED},
    ),
    Case(
        "custom window",
        [deck(1, position=150.0)],
        [1],
        {1: Reason.SELECTED_FALLBACK},
        settings=SelectionSettings(min_percent=60.0, max_percent=95.0),
    ),
    Case(
        "after window reason when other deck is selected",
        [deck(1, position=295.0), deck(2)],
        [2],
        {1: Reason.AFTER_WINDOW, 2: Reason.SELECTED},
    ),
    Case(
        "paused deck is never selected",
        [deck(1, playing=False, master=True), deck(2)],
        [2],
        {1: Reason.NOT_PLAYING, 2: Reason.SELECTED},
    ),
    Case(
        "nothing playing gives empty result",
        [deck(1, playing=False), deck(2, playing=False, master=True)],
        [],
        {1: Reason.NOT_PLAYING, 2: Reason.NOT_PLAYING},
    ),
    Case("no decks", [], [], {}),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_selection(case: Case) -> None:
    result = select_tracks(case.decks, mixer_present=case.mixer, settings=case.settings)
    assert [t.device_number for t in result.tracks] == case.selected
    assert dict(result.reasons) == case.reasons


def test_fallback_yields_exactly_one_track() -> None:
    decks = [deck(1, position=5.0, master=True), deck(2, position=5.0, on_air=True)]
    result = select_tracks(decks, mixer_present=True)
    assert len(result.tracks) == 1


def test_reasons_are_read_only() -> None:
    result = select_tracks([deck(1)], mixer_present=False)
    with pytest.raises(TypeError):
        result.reasons[1] = Reason.NOT_PLAYING  # type: ignore[index]


def test_input_order_does_not_matter() -> None:
    decks = [deck(3), deck(1), deck(2, master=True)]
    result = select_tracks(decks, mixer_present=False)
    assert [t.device_number for t in result.tracks] == [2, 1]


@pytest.mark.parametrize(
    ("position", "playing_time", "expected"),
    [(10.0, 99.0, 10.0), (450.0, 99.0, 450.0), (450.1, 99.0, 99.0), (-1.0, 99.0, 99.0)],
)
def test_played_position(position: float, playing_time: float, expected: float) -> None:
    assert played_position_s(deck(1, position=position, playing_time=playing_time)) == expected
