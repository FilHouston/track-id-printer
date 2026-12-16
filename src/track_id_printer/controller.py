# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Button, cooldown and LED logic of the device.

:class:`PrintController` ties the pieces together: it asks a
:class:`~track_id_printer.sources.TrackSource` what is playing, applies the
selection rule (ADR 0013), renders the receipt and sends it to a printer. It
has no clock of its own: the caller passes ``now`` (seconds, same origin as the
source) and a wall-clock function supplies the time printed on the receipt. The
simulation and the real device use the same controller.

The played-track history for the tracklist receipt is fed from the snapshots
the controller reads anyway: every press evaluates one, and the service calls
:meth:`PrintController.observe` once per tick, so that playing time is counted
between presses. :meth:`PrintController.press_tracklist` is the action of the
double press.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from track_id_printer.history import HistoryEntry, TrackHistory
from track_id_printer.printer import ReceiptPrinter
from track_id_printer.selection import (
    SelectionInput,
    SelectionResult,
    SelectionSettings,
    select_tracks,
)
from track_id_printer.sources import EnrichedDeck, SourceSnapshot, TrackSource, to_selection_inputs
from track_id_printer.ticket import (
    MAX_TRACKLIST_LENGTH,
    MIN_TRACKLIST_LENGTH,
    ReceiptContent,
    ReceiptLayout,
    ReceiptTrack,
    TracklistEntry,
    render_receipt,
    render_tracklist,
)

DEFAULT_COOLDOWN_S = 10.0
"""Seconds after a print during which the button is ignored (ADR 0013)."""

RETRY_GUARD_S = 2.5
"""Short guard after a print that never reached the printer (against a double press).

The regular cooldown starts only once a receipt was transferred (ADR 0013).
"""

DEFAULT_TRACKLIST_LENGTH = 10
"""Tracks on the tracklist receipt unless configured otherwise."""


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


@dataclass(frozen=True, slots=True)
class TracklistResult:
    """The result of one tracklist press (double press)."""

    outcome: PressOutcome
    entries: tuple[TracklistEntry, ...] = ()
    """The printed entries, newest first; empty if nothing was printed."""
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
        tracklist_enabled: bool = False,
        tracklist_length: int = DEFAULT_TRACKLIST_LENGTH,
    ) -> None:
        """Create a controller; ``wall_clock`` supplies the time printed on receipts."""
        if cooldown_s < 0:
            raise ValueError("cooldown must not be negative")
        if not MIN_TRACKLIST_LENGTH <= tracklist_length <= MAX_TRACKLIST_LENGTH:
            raise ValueError(
                f"tracklist length must be {MIN_TRACKLIST_LENGTH} to {MAX_TRACKLIST_LENGTH}"
            )
        self._source = source
        self._printer = printer
        self._layout = layout
        self._selection_settings = selection_settings
        self._cooldown_s = cooldown_s
        self._event_name = event_name
        self._wall_clock = wall_clock
        self._cooldown_until: float | None = None
        self._tracklist_enabled = tracklist_enabled
        self._tracklist_length = tracklist_length
        self._history = TrackHistory()

    def reconfigure(
        self,
        *,
        layout: ReceiptLayout,
        selection_settings: SelectionSettings,
        cooldown_s: float,
        event_name: str,
        tracklist_enabled: bool,
        tracklist_length: int,
    ) -> None:
        """Apply new settings from the next press on; a running cooldown and the history stay."""
        if cooldown_s < 0:
            raise ValueError("cooldown must not be negative")
        if not MIN_TRACKLIST_LENGTH <= tracklist_length <= MAX_TRACKLIST_LENGTH:
            raise ValueError(
                f"tracklist length must be {MIN_TRACKLIST_LENGTH} to {MAX_TRACKLIST_LENGTH}"
            )
        self._layout = layout
        self._selection_settings = selection_settings
        self._cooldown_s = cooldown_s
        self._event_name = event_name
        self._tracklist_enabled = tracklist_enabled
        self._tracklist_length = tracklist_length

    @property
    def history(self) -> TrackHistory:
        """The played-track history behind the tracklist receipt."""
        return self._history

    def cooldown_running(self, now: float) -> bool:
        """Whether the last print is still within the cooldown."""
        return self._cooldown_until is not None and now < self._cooldown_until

    def start_cooldown(self, now: float, duration_s: float | None = None) -> None:
        """Start the cooldown at ``now``; ``duration_s`` replaces the configured one.

        The caller does this once a receipt was transferred (or, with the short
        :data:`RETRY_GUARD_S`, once it failed to reach the printer) if it asked
        :meth:`press` or :meth:`press_tracklist` to leave the cooldown to it.
        """
        self._cooldown_until = now + (self._cooldown_s if duration_s is None else duration_s)

    def selection(self, now: float) -> SelectionResult:
        """Return what would be printed at time ``now``."""
        return self._evaluate(now)[1]

    def led_should_breathe(self, now: float) -> bool:
        """Whether the LED ring breathes: a press would print and no cooldown runs."""
        return bool(self.selection(now).tracks) and not self.cooldown_running(now)

    def press(self, now: float, *, defer_cooldown: bool = False) -> PressResult:
        """Handle a button press at time ``now``; print if there is something to print.

        The cooldown starts with the print unless ``defer_cooldown`` is set: a
        printer that only queues the receipt (the service's print worker) has
        not printed yet, so the caller calls :meth:`start_cooldown` when it knows.
        """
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
        if not defer_cooldown:
            self.start_cooldown(now)
        return PressResult(PressOutcome.PRINTED, selection, content, printer_result)

    def observe(self, now: float) -> None:
        """Feed the played-track history; the service calls this once per tick."""
        self._history.update(self._source.snapshot(now), now)

    def press_tracklist(self, now: float, *, defer_cooldown: bool = False) -> TracklistResult:
        """Handle a double press at time ``now``; print the tracklist if there is one.

        Nothing is printed while the feature is off or the history is empty;
        the cooldown of the normal press applies and a print starts it (see
        :meth:`press` for ``defer_cooldown``).
        """
        self.observe(now)
        if self.cooldown_running(now):
            return TracklistResult(PressOutcome.COOLDOWN)
        recent = self._history.recent(self._tracklist_length)
        if not self._tracklist_enabled or not recent:
            return TracklistResult(PressOutcome.NOTHING_TO_PRINT)
        printed_at = self._wall_clock()
        entries = tuple(_tracklist_entry(entry, printed_at, now) for entry in recent)
        image = render_tracklist(
            entries,
            self._layout,
            self._tracklist_length,
            printed_at=printed_at,
            event_name=self._event_name,
        )
        printer_result = self._printer.print_receipt(image)
        if not defer_cooldown:
            self.start_cooldown(now)
        return TracklistResult(PressOutcome.PRINTED, entries, printer_result)

    def _evaluate(self, now: float) -> tuple[SourceSnapshot, SelectionResult]:
        snapshot = self._source.snapshot(now)
        self._history.update(snapshot, now)
        selection = select_tracks(
            to_selection_inputs(snapshot),
            mixer_present=snapshot.mixer_present,
            settings=self._selection_settings,
        )
        return snapshot, selection


def _tracklist_entry(entry: HistoryEntry, printed_at: datetime, now: float) -> TracklistEntry:
    """Convert a history entry; its wall-clock time is derived from the age at ``now``."""
    return TracklistEntry(
        played_at=printed_at - timedelta(seconds=now - entry.first_played),
        title=entry.track.title,
        artist=entry.track.artist or "",
    )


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
        label=info.label or "",
        genre=info.genre or "",
        bpm=info.bpm,
        key=info.key or "",
        year=info.year,
        is_master=enriched.deck.status.tempo_master,
    )


def _enriched_deck(snapshot: SourceSnapshot, device_number: int) -> EnrichedDeck:
    for enriched in snapshot.decks:
        if enriched.deck.device_number == device_number:
            return enriched
    raise LookupError(f"deck {device_number} is not in the snapshot")
