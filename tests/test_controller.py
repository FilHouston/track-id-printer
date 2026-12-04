# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the print controller: button, cooldown and LED state."""

from __future__ import annotations

from datetime import datetime

import pytest
from PIL import Image

from track_id_printer.controller import PressOutcome, PrintController
from track_id_printer.library.pdb import TrackInfo
from track_id_printer.prodj.packets import PlayerStatus, PlayState, TrackSlot, TrackType
from track_id_printer.prodj.state import DeckState
from track_id_printer.selection import Reason, SelectionSettings
from track_id_printer.sources import EnrichedDeck, SourceSnapshot
from track_id_printer.ticket import ReceiptLayout

PRINTED_AT = datetime(2026, 12, 4, 23, 42)


class FakeSource:
    """Returns the snapshot the test has set."""

    def __init__(self) -> None:
        self.snapshot_value = SourceSnapshot(decks=(), mixer_present=False)

    def snapshot(self, now: float) -> SourceSnapshot:
        return self.snapshot_value


class RecordingPrinter:
    def __init__(self) -> None:
        self.images: list[Image.Image] = []

    def print_receipt(self, image: Image.Image) -> str:
        self.images.append(image)
        return f"job-{len(self.images)}"


def info(
    track_id: int,
    *,
    title: str | None = None,
    artist: str | None = "",
    album: str | None = None,
    bpm: float | None = None,
) -> TrackInfo:
    return TrackInfo(
        rekordbox_id=track_id,
        title=title or f"Title {track_id}",
        artist=f"Artist {track_id}" if artist == "" else artist,
        album=album,
        bpm=bpm,
        duration_s=300,
    )


def deck(
    number: int,
    track: TrackInfo | None,
    *,
    master: bool = False,
    playing: bool = True,
    on_air: bool = True,
    position_s: float = 100.0,
) -> EnrichedDeck:
    status = PlayerStatus(
        device_number=number,
        track_source_player=number,
        track_slot=TrackSlot.USB,
        track_type=TrackType.REKORDBOX,
        rekordbox_id=track.rekordbox_id if track else 999,
        play_state=PlayState.PLAYING if playing else PlayState.PAUSED,
        on_air=on_air,
        tempo_master=master,
        play_flag=playing,
        pitch=1.0,
        bpm=None,
        beat_number=None,
        packet_length=212,
    )
    state = DeckState(
        device_number=number,
        status=status,
        playing_time_s=position_s,
        position_estimate_s=position_s,
    )
    return EnrichedDeck(state, track)


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def printer() -> RecordingPrinter:
    return RecordingPrinter()


@pytest.fixture
def controller(source: FakeSource, printer: RecordingPrinter) -> PrintController:
    return PrintController(
        source,
        printer,
        ReceiptLayout(),
        SelectionSettings(),
        cooldown_s=10.0,
        event_name="Example Night",
        wall_clock=lambda: PRINTED_AT,
    )


def play(source: FakeSource, *decks: EnrichedDeck, mixer: bool = False) -> None:
    source.snapshot_value = SourceSnapshot(decks=decks, mixer_present=mixer)


def test_press_prints_and_returns_printer_result(
    controller: PrintController, source: FakeSource, printer: RecordingPrinter
) -> None:
    play(source, deck(1, info(1)))
    result = controller.press(0.0)
    assert result.printed
    assert result.outcome is PressOutcome.PRINTED
    assert result.printer_result == "job-1"
    assert len(printer.images) == 1
    assert printer.images[0].mode == "1"


def test_nothing_playing_prints_nothing(
    controller: PrintController, printer: RecordingPrinter
) -> None:
    result = controller.press(0.0)
    assert not result.printed
    assert result.outcome is PressOutcome.NOTHING_TO_PRINT
    assert result.content is None
    assert result.printer_result is None
    assert printer.images == []


def test_unknown_track_prints_nothing(
    controller: PrintController, source: FakeSource, printer: RecordingPrinter
) -> None:
    play(source, deck(1, None))
    result = controller.press(0.0)
    assert result.outcome is PressOutcome.NOTHING_TO_PRINT
    assert result.selection.reasons[1] is Reason.METADATA_MISSING
    assert printer.images == []


def test_nothing_to_print_does_not_start_cooldown(
    controller: PrintController, source: FakeSource
) -> None:
    controller.press(0.0)
    play(source, deck(1, info(1)))
    assert controller.press(1.0).printed


@pytest.mark.parametrize(
    ("second_press_at", "outcome"),
    [
        (0.1, PressOutcome.COOLDOWN),
        (9.9, PressOutcome.COOLDOWN),
        (10.0, PressOutcome.PRINTED),
        (30.0, PressOutcome.PRINTED),
    ],
)
def test_cooldown(
    controller: PrintController,
    source: FakeSource,
    printer: RecordingPrinter,
    second_press_at: float,
    outcome: PressOutcome,
) -> None:
    play(source, deck(1, info(1)))
    assert controller.press(0.0).printed
    second = controller.press(second_press_at)
    assert second.outcome is outcome
    assert len(printer.images) == (2 if outcome is PressOutcome.PRINTED else 1)


def test_press_during_cooldown_keeps_the_selection(
    controller: PrintController, source: FakeSource
) -> None:
    play(source, deck(1, info(1)))
    controller.press(0.0)
    result = controller.press(1.0)
    assert [track.title for track in result.selection.tracks] == ["Title 1"]
    assert result.content is None


def test_zero_cooldown_allows_every_press(source: FakeSource, printer: RecordingPrinter) -> None:
    controller = PrintController(
        source, printer, ReceiptLayout(), SelectionSettings(), cooldown_s=0.0
    )
    play(source, deck(1, info(1)))
    assert controller.press(0.0).printed
    assert controller.press(0.0).printed


def test_negative_cooldown_is_rejected(source: FakeSource, printer: RecordingPrinter) -> None:
    with pytest.raises(ValueError, match="cooldown"):
        PrintController(source, printer, ReceiptLayout(), SelectionSettings(), cooldown_s=-1.0)


# --- LED ----------------------------------------------------------------------------


def test_led_breathes_only_with_something_to_print(
    controller: PrintController, source: FakeSource
) -> None:
    assert not controller.led_should_breathe(0.0)
    play(source, deck(1, info(1)))
    assert controller.led_should_breathe(1.0)
    play(source, deck(1, info(1), playing=False))
    assert not controller.led_should_breathe(2.0)


def test_led_is_off_during_cooldown_and_returns_after(
    controller: PrintController, source: FakeSource
) -> None:
    play(source, deck(1, info(1)))
    assert controller.led_should_breathe(0.0)
    controller.press(0.0)
    assert not controller.led_should_breathe(0.5)
    assert not controller.led_should_breathe(9.9)
    assert controller.led_should_breathe(10.0)


def test_led_matches_what_the_button_does(controller: PrintController, source: FakeSource) -> None:
    # A deck without metadata: neither LED nor print.
    play(source, deck(1, None))
    assert not controller.led_should_breathe(0.0)
    assert not controller.press(0.0).printed


def test_selection_equals_press_selection(controller: PrintController, source: FakeSource) -> None:
    play(source, deck(1, info(1)), deck(2, info(2), master=True))
    expected = [track.device_number for track in controller.selection(0.0).tracks]
    result = controller.press(0.0)
    assert [track.device_number for track in result.selection.tracks] == expected


# --- Receipt content ------------------------------------------------------------------


def test_receipt_content_mapping(controller: PrintController, source: FakeSource) -> None:
    play(
        source,
        deck(
            1,
            info(1, title="Night Drive", artist="Example Artist", album="Synthetic", bpm=132.0),
            master=True,
        ),
        deck(2, info(2)),
    )
    result = controller.press(0.0)
    assert result.content is not None
    assert result.content.printed_at == PRINTED_AT
    assert result.content.event_name == "Example Night"
    first, second = result.content.tracks
    assert (first.title, first.artist, first.album, first.bpm) == (
        "Night Drive",
        "Example Artist",
        "Synthetic",
        132.0,
    )
    assert first.is_master
    assert (second.title, second.artist, second.album, second.bpm) == (
        "Title 2",
        "Artist 2",
        "",
        None,
    )
    assert not second.is_master


def test_master_flag_follows_the_deck(controller: PrintController, source: FakeSource) -> None:
    play(source, deck(1, info(1)), deck(2, info(2), master=True))
    result = controller.press(0.0)
    assert result.content is not None
    assert [(t.title, t.is_master) for t in result.content.tracks] == [
        ("Title 2", True),
        ("Title 1", False),
    ]


def test_max_tracks_limits_the_receipt(source: FakeSource, printer: RecordingPrinter) -> None:
    controller = PrintController(
        source, printer, ReceiptLayout(), SelectionSettings(max_tracks=1), cooldown_s=0.0
    )
    play(source, deck(1, info(1)), deck(2, info(2), master=True))
    result = controller.press(0.0)
    assert result.content is not None
    assert [t.title for t in result.content.tracks] == ["Title 2"]
    assert result.selection.reasons[1] is Reason.OVER_LIMIT


def test_mixer_excludes_a_deck_that_is_not_on_air(
    controller: PrintController, source: FakeSource
) -> None:
    play(source, deck(1, info(1), master=True, on_air=False), deck(2, info(2)), mixer=True)
    result = controller.press(0.0)
    assert result.content is not None
    assert [t.title for t in result.content.tracks] == ["Title 2"]
    assert result.selection.reasons[1] is Reason.NOT_ON_AIR
