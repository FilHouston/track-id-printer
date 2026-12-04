# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Button, cooldown and LED logic of the device.

:class:`PrintController` ties the pieces together: it asks a
:class:`~track_id_printer.sources.TrackSource` what is playing, applies the
selection rule (ADR 0013), renders the receipt and sends it to a printer. It
has no clock of its own: the caller passes ``now`` (seconds, same origin as the
source) and a wall-clock function supplies the time printed on the receipt. The
simulation and the real device use the same controller.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from track_id_printer.printer import ReceiptPrinter
from track_id_printer.selection import (
    SelectionInput,
    SelectionResult,
    SelectionSettings,
    select_tracks,
)
from track_id_printer.sources import EnrichedDeck, SourceSnapshot, TrackSource, to_selection_inputs
from track_id_printer.ticket import ReceiptContent, ReceiptLayout, ReceiptTrack, render_receipt

DEFAULT_COOLDOWN_S = 10.0
"""Seconds after a print during which the button is ignored (ADR 0013)."""


class PressOutcome(enum.Enum):
    """What a button press led to."""

    PRINTED = "printed"
    COOLDOWN = "cooldown"
    NOTHING_TO_PRINT = "nothing_to_print"


@dataclass(frozen=True, slots=True)
class PressResult:
    """The result of one button press."""

    outcome: PressOutcome
    selection: SelectionResult
    """What the selection rule yielded at the time of the press, also if nothing was printed."""
    content: ReceiptContent | None = None
    """The printed receipt content; ``None`` if nothing was printed."""
    printer_result: object | None = None
    """Whatever the printer returned; ``None`` if nothing was printed."""

    @property
    def printed(self) -> bool:
        """Whether a receipt was sent to the printer."""
        return self.outcome is PressOutcome.PRINTED


def _local_now() -> datetime:
    return datetime.now()


class PrintController:
    """Decides what a button press prints and whether the LED ring breathes."""

    def __init__(
        self,
        source: TrackSource,
        printer: ReceiptPrinter,
        layout: ReceiptLayout,
        selection_settings: SelectionSettings,
        cooldown_s: float = DEFAULT_COOLDOWN_S,
        *,
        event_name: str = "",
        wall_clock: Callable[[], datetime] = _local_now,
    ) -> None:
        """Create a controller; ``wall_clock`` supplies the time printed on receipts."""
        if cooldown_s < 0:
            raise ValueError("cooldown must not be negative")
        self._source = source
        self._printer = printer
        self._layout = layout
        self._selection_settings = selection_settings
        self._cooldown_s = cooldown_s
        self._event_name = event_name
        self._wall_clock = wall_clock
        self._cooldown_until: float | None = None

    def cooldown_running(self, now: float) -> bool:
        """Whether the last print is still within the cooldown."""
        return self._cooldown_until is not None and now < self._cooldown_until

    def selection(self, now: float) -> SelectionResult:
        """Return what would be printed at time ``now``."""
        return self._evaluate(now)[1]

    def led_should_breathe(self, now: float) -> bool:
        """Whether the LED ring breathes: a press would print and no cooldown runs."""
        return bool(self.selection(now).tracks) and not self.cooldown_running(now)

    def press(self, now: float) -> PressResult:
        """Handle a button press at time ``now``; print if there is something to print."""
        snapshot, selection = self._evaluate(now)
        if self.cooldown_running(now):
            return PressResult(PressOutcome.COOLDOWN, selection)
        if not selection.tracks:
            return PressResult(PressOutcome.NOTHING_TO_PRINT, selection)
        content = ReceiptContent(
            tracks=tuple(_receipt_track(snapshot, track) for track in selection.tracks),
            printed_at=self._wall_clock(),
            event_name=self._event_name,
        )
        printer_result = self._printer.print_receipt(render_receipt(content, self._layout))
        self._cooldown_until = now + self._cooldown_s
        return PressResult(PressOutcome.PRINTED, selection, content, printer_result)

    def _evaluate(self, now: float) -> tuple[SourceSnapshot, SelectionResult]:
        snapshot = self._source.snapshot(now)
        selection = select_tracks(
            to_selection_inputs(snapshot),
            mixer_present=snapshot.mixer_present,
            settings=self._selection_settings,
        )
        return snapshot, selection


def _receipt_track(snapshot: SourceSnapshot, selected: SelectionInput) -> ReceiptTrack:
    """Build the receipt entry of a selected deck from its resolved metadata."""
    enriched = _enriched_deck(snapshot, selected.device_number)
    info = enriched.track
    if info is None:  # The selection rule never picks a deck without metadata.
        raise LookupError(f"selected deck {selected.device_number} has no metadata")
    return ReceiptTrack(
        title=info.title,
        artist=info.artist or "",
        album=info.album or "",
        bpm=info.bpm,
        is_master=enriched.deck.status.tempo_master,
    )


def _enriched_deck(snapshot: SourceSnapshot, device_number: int) -> EnrichedDeck:
    for enriched in snapshot.decks:
        if enriched.deck.device_number == device_number:
            return enriched
    raise LookupError(f"deck {device_number} is not in the snapshot")
