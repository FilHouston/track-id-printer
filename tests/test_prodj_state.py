# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for deck state tracking."""

from __future__ import annotations

import pytest

from packet_builders import build_keep_alive, build_mixer_status, build_player_status
from track_id_printer.prodj.packets import (
    KEEP_ALIVE_PORT,
    STATUS_PORT,
    Packet,
    PlayerStatus,
    PlayState,
    parse_packet,
)
from track_id_printer.prodj.state import (
    DECK_STALE_S,
    MIXER_STALE_S,
    DeckTracker,
    estimate_position_s,
)


def parsed(data: bytes, port: int) -> Packet:
    packet = parse_packet(port, data)
    assert packet is not None
    return packet


def status(**kwargs: int | bool) -> PlayerStatus:
    packet = parsed(build_player_status(**kwargs), STATUS_PORT)  # type: ignore[arg-type]
    assert isinstance(packet, PlayerStatus)
    return packet


def paused(**kwargs: int | bool) -> PlayerStatus:
    return status(play_state=PlayState.PAUSED, play_flag=False, **kwargs)


def test_empty_tracker() -> None:
    snap = DeckTracker().snapshot(0.0)
    assert snap.decks == ()
    assert not snap.mixer_present
    assert not snap.any_loading


def test_latest_status_per_device_and_ordering() -> None:
    tracker = DeckTracker()
    tracker.update(status(device_number=2, rekordbox_id=1), 0.0)
    tracker.update(status(device_number=1, rekordbox_id=5), 0.1)
    tracker.update(status(device_number=2, rekordbox_id=1, on_air=True), 0.2)
    snap = tracker.snapshot(0.3)
    assert [d.device_number for d in snap.decks] == [1, 2]
    assert snap.decks[1].status.on_air


@pytest.mark.parametrize(
    ("age", "fresh"),
    [(0.0, True), (DECK_STALE_S, True), (DECK_STALE_S + 0.01, False)],
)
def test_deck_staleness(age: float, fresh: bool) -> None:
    tracker = DeckTracker()
    tracker.update(status(), 10.0)
    assert bool(tracker.snapshot(10.0 + age).decks) is fresh


@pytest.mark.parametrize(
    ("packet", "age", "present"),
    [
        (parsed(build_mixer_status(device_number=33), STATUS_PORT), 5.0, True),
        (parsed(build_mixer_status(device_number=33), STATUS_PORT), MIXER_STALE_S + 0.1, False),
        (parsed(build_keep_alive(device_number=33), KEEP_ALIVE_PORT), 9.0, True),
        (parsed(build_keep_alive(device_number=33), KEEP_ALIVE_PORT), MIXER_STALE_S + 0.1, False),
        (parsed(build_keep_alive(device_number=2), KEEP_ALIVE_PORT), 1.0, False),
        (status(), 1.0, False),
    ],
)
def test_mixer_presence(packet: Packet, age: float, present: bool) -> None:
    tracker = DeckTracker()
    tracker.update(packet, 100.0)
    assert tracker.snapshot(100.0 + age).mixer_present is present


def test_mixer_presence_is_refreshed() -> None:
    tracker = DeckTracker()
    tracker.update(parsed(build_mixer_status(), STATUS_PORT), 0.0)
    tracker.update(parsed(build_mixer_status(), STATUS_PORT), 8.0)
    assert tracker.snapshot(15.0).mixer_present


def test_any_loading() -> None:
    tracker = DeckTracker()
    tracker.update(status(device_number=1), 0.0)
    tracker.update(status(device_number=2, play_state=PlayState.LOADING, play_flag=False), 0.0)
    assert tracker.snapshot(0.5).any_loading
    # A stale loading deck no longer blocks media access.
    tracker.update(status(device_number=1), 5.0)
    assert not tracker.snapshot(5.0).any_loading


def test_playing_time_accumulates_only_while_playing() -> None:
    tracker = DeckTracker()
    tracker.update(status(), 0.0)
    tracker.update(status(), 1.0)
    tracker.update(status(), 2.0)
    tracker.update(paused(), 3.0)
    tracker.update(paused(), 4.0)
    tracker.update(status(), 5.0)
    tracker.update(status(), 6.0)
    # 0..3 playing (3 s), 3..5 paused, 5..6 playing (1 s).
    assert tracker.snapshot(6.0).decks[0].playing_time_s == pytest.approx(4.0)


def test_playing_time_resets_when_track_changes() -> None:
    tracker = DeckTracker()
    tracker.update(status(rekordbox_id=1), 0.0)
    tracker.update(status(rekordbox_id=1), 1.5)
    tracker.update(status(rekordbox_id=2), 2.5)
    assert tracker.snapshot(2.5).decks[0].playing_time_s == 0.0
    tracker.update(status(rekordbox_id=2), 3.5)
    assert tracker.snapshot(3.5).decks[0].playing_time_s == pytest.approx(1.0)


@pytest.mark.parametrize(
    "changes",
    [{"source_player": 3}, {"slot": 2}, {"rekordbox_id": 99}],
)
def test_each_identity_part_resets_playing_time(changes: dict[str, int]) -> None:
    tracker = DeckTracker()
    tracker.update(status(), 0.0)
    tracker.update(status(), 1.0)
    tracker.update(status(**changes), 1.5)
    assert tracker.snapshot(1.5).decks[0].playing_time_s == 0.0


def test_gap_longer_than_stale_timeout_is_not_counted() -> None:
    tracker = DeckTracker()
    tracker.update(status(), 0.0)
    tracker.update(status(), 1.0)
    tracker.update(status(), 20.0)
    assert tracker.snapshot(20.0).decks[0].playing_time_s == pytest.approx(1.0)


def test_decks_are_independent() -> None:
    tracker = DeckTracker()
    for t in (0.0, 1.0):
        tracker.update(status(device_number=1), t)
        tracker.update(paused(device_number=2), t)
    times = {d.device_number: d.playing_time_s for d in tracker.snapshot(1.0).decks}
    assert times == {1: pytest.approx(1.0), 2: 0.0}


@pytest.mark.parametrize(
    ("beat", "bpm_raw", "expected"),
    [
        (1, 12000, 0.0),
        (121, 12000, 60.0),
        (33, 12800, 15.0),
        (0, 12000, None),
        (0xFFFFFFFF, 12000, None),
        (10, 0xFFFF, None),
        (10, 0, None),
    ],
)
def test_position_estimate(beat: int, bpm_raw: int, expected: float | None) -> None:
    result = estimate_position_s(status(beat_number_raw=beat, bpm_raw=bpm_raw))
    assert result == (pytest.approx(expected) if expected is not None else None)


def test_position_estimate_ignores_pitch() -> None:
    fast = status(beat_number_raw=121, bpm_raw=12000, pitch_raw=0x110000)
    assert estimate_position_s(fast) == pytest.approx(60.0)


def test_snapshot_contains_position_estimate() -> None:
    tracker = DeckTracker()
    tracker.update(status(beat_number_raw=61, bpm_raw=12000), 0.0)
    assert tracker.snapshot(0.0).decks[0].position_estimate_s == pytest.approx(30.0)
