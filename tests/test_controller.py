# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the print controller: button, cooldown and LED state."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from PIL import Image

from pdb_builder import SynthArtist, SynthNamed, SynthTrack, build_export
from track_id_printer.controller import PressOutcome, PrintController
from track_id_printer.library.pdb import TrackInfo, parse_export
from track_id_printer.prodj.packets import PlayerStatus, PlayState, TrackSlot, TrackType
from track_id_printer.prodj.state import DeckState
from track_id_printer.selection import Reason, SelectionSettings
from track_id_printer.sources import EnrichedDeck, SourceSnapshot
from track_id_printer.ticket import QrMode, ReceiptLayout, build_qr_url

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


def test_a_deferred_cooldown_starts_only_when_the_caller_says_so(
    controller: PrintController, source: FakeSource
) -> None:
    play(source, deck(1, info(1)))
    assert controller.press(0.0, defer_cooldown=True).printed
    assert not controller.cooldown_running(0.1)
    controller.start_cooldown(3.0)
    assert controller.cooldown_running(12.9)
    assert not controller.cooldown_running(13.0)


def test_the_cooldown_can_be_started_with_a_shorter_guard(
    controller: PrintController, source: FakeSource
) -> None:
    play(source, deck(1, info(1)))
    controller.press(0.0, defer_cooldown=True)
    controller.start_cooldown(1.0, 2.5)
    assert controller.press(3.4).outcome is PressOutcome.COOLDOWN
    assert controller.press(3.5).printed


def test_a_deferred_tracklist_does_not_start_the_cooldown_either(
    source: FakeSource, printer: RecordingPrinter
) -> None:
    controller = tracklist_controller(source, printer)
    end = play_for(controller, source, 1, 0.0)
    assert controller.press_tracklist(end, defer_cooldown=True).printed
    assert not controller.cooldown_running(end + 0.1)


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


def test_export_metadata_reaches_the_receipt_and_the_qr_target(
    source: FakeSource, printer: RecordingPrinter
) -> None:
    """A synthetic export with known values, parsed and printed, end to end."""
    built = build_export(
        [
            SynthTrack(
                7,
                "Night Drive",
                artist_id=1,
                album_id=1,
                label_id=2,
                genre_id=3,
                key_id=4,
                year=2022,
                bpm_x100=13200,
                duration_s=300,
            )
        ],
        [SynthArtist(1, "Nova")],
        genres=[SynthNamed(3, "Techno")],
        labels=[SynthNamed(2, "Example Records")],
        keys=[SynthNamed(4, "8A")],
    )
    track = parse_export(built.data).track(7)
    assert track is not None
    layout = ReceiptLayout(
        qr_mode=QrMode.TEMPLATE, qr_url="https://example.invalid/?l={label}&t={title}"
    )
    controller = PrintController(
        source, printer, layout, SelectionSettings(), cooldown_s=10.0, wall_clock=lambda: PRINTED_AT
    )
    play(source, deck(1, track))
    result = controller.press(0.0)
    assert result.content is not None
    (printed,) = result.content.tracks
    assert (printed.label, printed.genre, printed.key, printed.year) == (
        "Example Records",
        "Techno",
        "8A",
        2022,
    )
    assert build_qr_url(layout, result.content.tracks) == (
        "https://example.invalid/?l=Example%20Records&t=Night%20Drive"
    )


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


# --- Tracklist receipt ---------------------------------------------------------------------


def tracklist_controller(
    source: FakeSource,
    printer: RecordingPrinter,
    *,
    enabled: bool = True,
    length: int = 10,
) -> PrintController:
    return PrintController(
        source,
        printer,
        ReceiptLayout(),
        SelectionSettings(),
        cooldown_s=10.0,
        wall_clock=lambda: PRINTED_AT,
        tracklist_enabled=enabled,
        tracklist_length=length,
    )


def play_for(controller: PrintController, source: FakeSource, track_id: int, start: float) -> float:
    """Play a track without mixer for 70 s, observed once per second; return the end time."""
    play(source, deck(1, info(track_id)))
    for second in range(71):
        controller.observe(start + second)
    return start + 70.0


def test_tracklist_prints_played_tracks_newest_first(
    source: FakeSource, printer: RecordingPrinter
) -> None:
    controller = tracklist_controller(source, printer)
    end = play_for(controller, source, 1, 0.0)
    end = play_for(controller, source, 2, end + 1.0)
    result = controller.press_tracklist(end + 5.0)
    assert result.printed
    assert [entry.title for entry in result.entries] == ["Title 2", "Title 1"]
    assert result.printer_result == "job-1"
    assert len(printer.images) == 1
    assert printer.images[0].mode == "1"
    # The first track began audible 76 s before the press.
    assert result.entries[1].played_at == PRINTED_AT - timedelta(seconds=end + 5.0)


def test_tracklist_is_fed_by_presses_too(source: FakeSource, printer: RecordingPrinter) -> None:
    controller = tracklist_controller(source, printer)
    play(source, deck(1, info(1)))
    for second in range(70):
        controller.selection(float(second))  # LED polling evaluates a snapshot as well
    assert [entry.track.title for entry in controller.history.recent(5)] == ["Title 1"]


def test_tracklist_with_empty_history_prints_nothing(
    source: FakeSource, printer: RecordingPrinter
) -> None:
    controller = tracklist_controller(source, printer)
    play(source, deck(1, info(1)))
    result = controller.press_tracklist(1.0)
    assert result.outcome is PressOutcome.NOTHING_TO_PRINT
    assert not result.printed
    assert printer.images == []
    assert not controller.cooldown_running(1.0)


def test_tracklist_disabled_prints_nothing(source: FakeSource, printer: RecordingPrinter) -> None:
    controller = tracklist_controller(source, printer, enabled=False)
    end = play_for(controller, source, 1, 0.0)
    result = controller.press_tracklist(end)
    assert result.outcome is PressOutcome.NOTHING_TO_PRINT
    assert printer.images == []
    # The normal press is unaffected.
    assert controller.press(end + 1.0).printed


def test_tracklist_respects_and_starts_the_cooldown(
    source: FakeSource, printer: RecordingPrinter
) -> None:
    controller = tracklist_controller(source, printer)
    end = play_for(controller, source, 1, 0.0)
    assert controller.press_tracklist(end).printed
    assert controller.press_tracklist(end + 5.0).outcome is PressOutcome.COOLDOWN
    assert controller.press(end + 5.0).outcome is PressOutcome.COOLDOWN
    assert controller.press_tracklist(end + 10.0).printed
    assert len(printer.images) == 2


def test_normal_print_starts_the_cooldown_for_the_tracklist(
    source: FakeSource, printer: RecordingPrinter
) -> None:
    controller = tracklist_controller(source, printer)
    end = play_for(controller, source, 1, 0.0)
    assert controller.press(end).printed
    assert controller.press_tracklist(end + 1.0).outcome is PressOutcome.COOLDOWN


def test_tracklist_length_limits_the_entries(source: FakeSource, printer: RecordingPrinter) -> None:
    controller = tracklist_controller(source, printer, length=3)
    end = 0.0
    for track_id in range(1, 6):
        end = play_for(controller, source, track_id, end + 1.0)
    result = controller.press_tracklist(end)
    assert [entry.title for entry in result.entries] == ["Title 5", "Title 4", "Title 3"]


@pytest.mark.parametrize("length", [2, 21])
def test_tracklist_length_is_validated(
    source: FakeSource, printer: RecordingPrinter, length: int
) -> None:
    with pytest.raises(ValueError, match="length"):
        tracklist_controller(source, printer, length=length)


def test_reconfigure_changes_what_the_next_press_does(
    controller: PrintController, source: FakeSource, printer: RecordingPrinter
) -> None:
    play(source, deck(1, info(1)))
    assert controller.press(0.0).printed
    # The cooldown that is running stays; the new one counts from the next print.
    controller.reconfigure(
        layout=ReceiptLayout(),
        selection_settings=SelectionSettings(),
        cooldown_s=0.0,
        event_name="New Night",
        tracklist_enabled=False,
        tracklist_length=5,
    )
    assert controller.press(5.0).outcome is PressOutcome.COOLDOWN
    result = controller.press(10.0)
    assert result.printed
    assert result.content is not None
    assert result.content.event_name == "New Night"
    assert controller.press(10.0).printed  # a cooldown of 0 now
    assert len(printer.images) == 3


def test_reconfigure_keeps_the_history_and_validates(
    controller: PrintController, source: FakeSource
) -> None:
    play(source, deck(1, info(1)))
    controller.observe(0.0)
    controller.observe(100.0)
    before = controller.history.recent(10)
    with pytest.raises(ValueError, match="cooldown"):
        controller.reconfigure(
            layout=ReceiptLayout(),
            selection_settings=SelectionSettings(),
            cooldown_s=-1,
            event_name="",
            tracklist_enabled=True,
            tracklist_length=5,
        )
    with pytest.raises(ValueError, match="tracklist length"):
        controller.reconfigure(
            layout=ReceiptLayout(),
            selection_settings=SelectionSettings(),
            cooldown_s=1,
            event_name="",
            tracklist_enabled=True,
            tracklist_length=1,
        )
    assert controller.history.recent(10) == before
