# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the played-track history."""

from __future__ import annotations

import pytest

from track_id_printer.history import (
    MAX_ENTRIES,
    ON_AIR_THRESHOLD_S,
    PLAYING_THRESHOLD_S,
    TrackHistory,
)
from track_id_printer.library.pdb import TrackInfo
from track_id_printer.prodj.packets import PlayerStatus, PlayState, TrackSlot, TrackType
from track_id_printer.prodj.state import DeckState
from track_id_printer.sources import EnrichedDeck, SourceSnapshot


def info(track_id: int) -> TrackInfo:
    return TrackInfo(track_id, f"Title {track_id}", f"Artist {track_id}", None, 128.0, 300)


def deck(
    number: int,
    track_id: int,
    *,
    playing: bool = True,
    on_air: bool = True,
    with_metadata: bool = True,
) -> EnrichedDeck:
    status = PlayerStatus(
        device_number=number,
        track_source_player=1,
        track_slot=TrackSlot.USB,
        track_type=TrackType.REKORDBOX,
        rekordbox_id=track_id,
        play_state=PlayState.PLAYING if playing else PlayState.PAUSED,
        on_air=on_air,
        tempo_master=False,
        play_flag=playing,
        pitch=1.0,
        bpm=None,
        beat_number=None,
        packet_length=212,
    )
    state = DeckState(number, status, playing_time_s=0.0, position_estimate_s=None)
    return EnrichedDeck(state, info(track_id) if with_metadata else None)


def snap(*decks: EnrichedDeck, mixer: bool = False) -> SourceSnapshot:
    return SourceSnapshot(decks=decks, mixer_present=mixer)


def run(history: TrackHistory, snapshot: SourceSnapshot, start: float, seconds: float) -> float:
    """Feed the same snapshot once per second; return the time after the last update."""
    t = start
    while t <= start + seconds:
        history.update(snapshot, t)
        t += 1.0
    return t - 1.0


def titles(history: TrackHistory, n: int = 50) -> list[str]:
    return [entry.track.title for entry in history.recent(n)]


def test_with_mixer_ten_seconds_on_air_count() -> None:
    history = TrackHistory()
    end = run(history, snap(deck(1, 1), mixer=True), 0.0, ON_AIR_THRESHOLD_S - 1.0)
    assert len(history) == 0
    history.update(snap(deck(1, 1), mixer=True), end + 1.0)
    assert titles(history) == ["Title 1"]
    assert history.recent(1)[0].first_played == 0.0


def test_with_mixer_playing_off_air_never_counts() -> None:
    history = TrackHistory()
    run(history, snap(deck(1, 1, on_air=False), mixer=True), 0.0, 300.0)
    assert len(history) == 0


def test_with_mixer_on_air_time_adds_up_across_fades() -> None:
    history = TrackHistory()
    t = run(history, snap(deck(1, 1), mixer=True), 0.0, 5.0)
    t = run(history, snap(deck(1, 1, on_air=False), mixer=True), t + 1.0, 30.0)
    assert len(history) == 0
    run(history, snap(deck(1, 1), mixer=True), t + 1.0, 6.0)
    assert titles(history) == ["Title 1"]


def test_without_mixer_sixty_seconds_of_playing_time_count() -> None:
    history = TrackHistory()
    # The on-air flag means nothing without a mixer.
    end = run(history, snap(deck(1, 1, on_air=False)), 0.0, PLAYING_THRESHOLD_S - 1.0)
    assert len(history) == 0
    history.update(snap(deck(1, 1, on_air=False)), end + 1.0)
    assert titles(history) == ["Title 1"]


def test_paused_time_is_not_counted() -> None:
    history = TrackHistory()
    t = run(history, snap(deck(1, 1)), 0.0, 40.0)
    t = run(history, snap(deck(1, 1, playing=False)), t + 1.0, 600.0)
    assert len(history) == 0
    t = run(history, snap(deck(1, 1)), t + 1.0, 18.0)
    assert len(history) == 0
    run(history, snap(deck(1, 1)), t + 1.0, 5.0)
    assert titles(history) == ["Title 1"]


def test_gap_between_updates_adds_no_time() -> None:
    history = TrackHistory()
    history.update(snap(deck(1, 1)), 0.0)
    history.update(snap(deck(1, 1)), 500.0)
    assert len(history) == 0


def test_stale_deck_resets_progress() -> None:
    history = TrackHistory()
    t = run(history, snap(deck(1, 1)), 0.0, 40.0)
    history.update(snap(), t + 1.0)
    run(history, snap(deck(1, 1)), t + 2.0, 30.0)
    assert len(history) == 0


def test_track_without_metadata_is_recorded_once_known() -> None:
    history = TrackHistory()
    t = run(history, snap(deck(1, 1, with_metadata=False)), 0.0, 70.0)
    assert len(history) == 0
    history.update(snap(deck(1, 1)), t + 1.0)
    assert titles(history) == ["Title 1"]


def test_track_is_recorded_once_per_load() -> None:
    history = TrackHistory()
    run(history, snap(deck(1, 1)), 0.0, 300.0)
    assert titles(history) == ["Title 1"]


def test_consecutive_duplicates_are_merged() -> None:
    history = TrackHistory()
    t = run(history, snap(deck(1, 1)), 0.0, 70.0)
    # Reloaded after another track was never played long enough: still one entry.
    t = run(history, snap(deck(1, 2)), t + 1.0, 5.0)
    t = run(history, snap(deck(1, 1)), t + 1.0, 70.0)
    assert titles(history) == ["Title 1"]
    assert history.recent(1)[0].first_played == 0.0


def test_merge_applies_across_decks() -> None:
    history = TrackHistory()
    both = snap(deck(1, 1), deck(2, 1), mixer=True)
    run(history, both, 0.0, 30.0)
    assert titles(history) == ["Title 1"]


def test_same_track_again_after_another_is_a_new_entry() -> None:
    history = TrackHistory()
    t = run(history, snap(deck(1, 1)), 0.0, 70.0)
    t = run(history, snap(deck(1, 2)), t + 1.0, 70.0)
    run(history, snap(deck(1, 1)), t + 1.0, 70.0)
    assert titles(history) == ["Title 1", "Title 2", "Title 1"][::-1]


def test_two_decks_order_by_first_audible() -> None:
    history = TrackHistory()
    history.update(snap(deck(2, 2), mixer=True), 0.0)
    both = snap(deck(1, 1), deck(2, 2), mixer=True)
    t = 1.0
    while t < 15.0:
        history.update(both, t)
        t += 1.0
    # Deck 2 was audible first although deck 1 has the lower device number.
    assert titles(history) == ["Title 1", "Title 2"]


def test_history_is_capped_and_recent_is_newest_first() -> None:
    history = TrackHistory()
    t = 0.0
    for track_id in range(1, MAX_ENTRIES + 6):
        t = run(history, snap(deck(1, track_id), mixer=True), t, ON_AIR_THRESHOLD_S) + 1.0
    assert len(history) == MAX_ENTRIES
    recent = titles(history)
    assert recent[0] == f"Title {MAX_ENTRIES + 5}"
    assert recent[-1] == "Title 6"
    assert titles(history, 3) == [f"Title {MAX_ENTRIES + 5 - i}" for i in range(3)]
    assert history.recent(0) == ()


def test_time_going_backwards_adds_nothing() -> None:
    history = TrackHistory()
    history.update(snap(deck(1, 1), mixer=True), 10.0)
    history.update(snap(deck(1, 1), mixer=True), 11.0)
    history.update(snap(deck(1, 1), mixer=True), 5.0)
    history.update(snap(deck(1, 1), mixer=True), 6.0)
    assert len(history) == 0


def _late_metadata_history() -> TrackHistory:
    """A starts at 0 s without metadata, B at 5 s with metadata; A is resolved at 30 s."""
    history = TrackHistory()
    for second in range(0, 30):
        decks = [deck(1, 1, with_metadata=False)]
        if second >= 5:
            decks.append(deck(2, 2))
        history.update(snap(*decks, mixer=True), float(second))
    assert titles(history) == ["Title 2"]  # B was resolved first; A is still unknown.
    history.update(snap(deck(1, 1), deck(2, 2), mixer=True), 30.0)
    return history


def test_late_metadata_keeps_the_order_by_start_time() -> None:
    history = _late_metadata_history()
    # Newest first: B started after A, although A was resolved after B.
    assert titles(history) == ["Title 2", "Title 1"]
    assert [entry.first_played for entry in history.recent(2)] == [5.0, 0.0]


def test_late_metadata_with_limit_one_returns_the_newest_track() -> None:
    assert titles(_late_metadata_history(), 1) == ["Title 2"]


def test_cap_drops_the_oldest_by_start_time_not_by_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("track_id_printer.history.MAX_ENTRIES", 1)
    # B (started at 5 s) is resolved first; A (started at 0 s) arrives later and is the oldest.
    assert titles(_late_metadata_history()) == ["Title 2"]


def test_late_entry_that_repeats_its_neighbour_is_merged_into_the_earlier_start() -> None:
    history = TrackHistory()
    # The same track on two decks: deck 2 is resolved first, deck 1 (started earlier) later.
    for second in range(0, 30):
        decks = [deck(1, 1, with_metadata=False)]
        if second >= 5:
            decks.append(deck(2, 1))
        history.update(snap(*decks, mixer=True), float(second))
    assert [entry.first_played for entry in history.recent(5)] == [5.0]
    history.update(snap(deck(1, 1), deck(2, 1), mixer=True), 30.0)
    assert titles(history) == ["Title 1"]
    assert history.recent(1)[0].first_played == 0.0
