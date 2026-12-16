# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run a scenario through the whole pipeline without network or hardware.

The simulator builds the parsed packet objects directly (no bytes, no sockets),
feeds them to a :class:`~track_id_printer.sources.ProDjLinkPdbSource` and
presses the button of a :class:`~track_id_printer.controller.PrintController`
that writes receipts through a :class:`~track_id_printer.printer.PngPrinter`.
Simulated time advances in fixed steps without real waiting; only
:meth:`Simulator.run_interactive` paces itself in real time.
"""

from __future__ import annotations

import ipaddress
import queue
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

from track_id_printer.controller import PressResult, PrintController, TracklistResult
from track_id_printer.library.pdb import ExportDatabase, TrackInfo
from track_id_printer.network.credentials import (
    WIFI_QR_CAPTION,
    credentials_receipt_lines,
    wifi_qr_payload,
)
from track_id_printer.printer import PngPrinter
from track_id_printer.prodj.packets import KeepAlive, PlayerStatus, PlayState, TrackSlot, TrackType
from track_id_printer.simulation.scenario import (
    DoublePressEvent,
    EndEvent,
    Event,
    LoadEvent,
    MasterEvent,
    OnAirEvent,
    PauseEvent,
    PlayerSpec,
    PlayEvent,
    PressEvent,
    Scenario,
)
from track_id_printer.sources import ProDjLinkPdbSource
from track_id_printer.sources.prodj_pdb import DeliverFunction, FetchJob, MediumKey
from track_id_printer.ticket import render_text_receipt

STEP_S: Final = 0.2
"""Interval of the player status packets."""

KEEP_ALIVE_INTERVAL_S: Final = 1.5

MIXER_DEVICE_NUMBER: Final = 33
_MIXER_IP: Final = ipaddress.IPv4Address("169.254.255.33")
_STATUS_PACKET_LENGTH: Final = 212
_TIME_TOLERANCE_S: Final = 1e-9
_TAIL_S: Final = 1.0
"""Simulated time that runs after the last event of a scenario without an ``end`` event."""

FAKE_WIFI_SSID: Final = "track-id-printer-SIM1"
FAKE_WIFI_PASSWORD: Final = "abcd-efgh-jkmn-pqrs"  # noqa: S105  # not a secret: a simulation
"""Credentials of the pretend access point on the receipt of the long press."""

LogFunction = Callable[[str], None]


class SimulatedFetchError(Exception):
    """The database of a medium is not part of the scenario."""


class MemoryFetcher:
    """A :class:`~track_id_printer.sources.MetadataFetcher` that answers at once from memory."""

    def __init__(
        self, databases: dict[MediumKey, ExportDatabase], clock: Callable[[], float]
    ) -> None:
        """Serve ``databases``; ``clock`` supplies the simulated time of the answers."""
        self._databases = databases
        self._clock = clock
        self._deliver: DeliverFunction | None = None

    def bind(self, deliver: DeliverFunction) -> None:
        """Set the function that receives every result."""
        self._deliver = deliver

    def request(self, job: FetchJob) -> None:
        """Deliver the database of the medium immediately (the source accepts that)."""
        if self._deliver is None:
            return
        database = self._databases.get(job.key)
        if database is None:
            error = SimulatedFetchError(f"no database for medium {job.key}")
            self._deliver(job, error, self._clock())
        else:
            self._deliver(job, database, self._clock())

    def set_loading(self, loading: bool) -> None:
        """Nothing to pause: there is no media access."""


@dataclass(slots=True)
class _SimDeck:
    """Mutable state of one simulated player."""

    spec: PlayerSpec
    source_player: int = 0
    slot: int = TrackSlot.EMPTY
    track_id: int = 0
    track: TrackInfo | None = None
    playing: bool = False
    on_air: bool = False
    master: bool = False
    position_s: float = 0.0

    @property
    def loaded(self) -> bool:
        return self.track_id != 0


@dataclass(frozen=True, slots=True)
class PressRecord:
    """One button press of a simulation run."""

    at: float
    result: PressResult
    line: str
    """The log line of the press."""

    @property
    def printed_titles(self) -> tuple[str, ...]:
        """Titles on the receipt in print order; empty if nothing was printed."""
        if self.result.content is None:
            return ()
        return tuple(track.title for track in self.result.content.tracks)


@dataclass(frozen=True, slots=True)
class TracklistRecord:
    """One double press (tracklist receipt) of a simulation run."""

    at: float
    result: TracklistResult
    line: str
    """The log line of the press."""

    @property
    def printed_titles(self) -> tuple[str, ...]:
        """Titles on the receipt in print order (newest first); empty if nothing was printed."""
        return tuple(entry.title for entry in self.result.entries)


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """What a run produced."""

    presses: tuple[PressRecord, ...]
    files: tuple[Path, ...]
    """The receipts that were written, in print order (normal and tracklist receipts)."""
    duration_s: float
    tracklists: tuple[TracklistRecord, ...] = ()


def format_press_line(at: float, result: PressResult) -> str:
    """Describe a press in one line: time, outcome, selected titles, reason per deck."""
    selected = "; ".join(f"{t.title} - {t.artist}" for t in result.selection.tracks) or "-"
    reasons = ", ".join(
        f"deck {number}: {reason.value}"
        for number, reason in sorted(result.selection.reasons.items())
    )
    outcome = result.outcome.value.replace("_", " ")
    line = f"t={at:7.1f}s  press: {outcome:<16} selected: {selected}  [{reasons or 'no decks'}]"
    if isinstance(result.printer_result, Path):
        line += f"  -> {result.printer_result.name}"
    return line


def format_tracklist_line(at: float, result: TracklistResult) -> str:
    """Describe a double press in one line: time, outcome, printed titles newest first."""
    outcome = result.outcome.value.replace("_", " ")
    titles = "; ".join(entry.title for entry in result.entries) or "-"
    line = f"t={at:7.1f}s  tracklist: {outcome:<16} tracks: {titles}"
    if isinstance(result.printer_result, Path):
        line += f"  -> {result.printer_result.name}"
    return line


class Simulator:
    """Replays a scenario step by step."""

    def __init__(
        self,
        scenario: Scenario,
        out_dir: Path,
        *,
        log: LogFunction = print,
        start: datetime | None = None,
    ) -> None:
        """Prepare a run that writes receipts into ``out_dir`` (created on the first print)."""
        self._scenario = scenario
        self._log = log
        self._start = start or datetime.now()
        self._now = 0.0
        self._databases: dict[MediumKey, ExportDatabase] = {
            (medium.player, medium.slot): medium.database for medium in scenario.media
        }
        self._decks = {p.device_number: _SimDeck(p) for p in scenario.players}
        self._source = ProDjLinkPdbSource(MemoryFetcher(self._databases, lambda: self._now))
        self._last_time = 0.0
        self._printer = PngPrinter(out_dir, clock=self._wall_clock)
        settings = scenario.settings
        self._controller = PrintController(
            self._source,
            self._printer,
            settings.layout,
            settings.selection,
            settings.cooldown_s,
            event_name=settings.event_name,
            wall_clock=self._wall_clock,
            tracklist_enabled=settings.tracklist,
            tracklist_length=settings.tracklist_length,
        )
        self._next_keep_alive_at = 0.0
        self._credentials_files: list[Path] = []
        self._presses: list[PressRecord] = []
        self._tracklists: list[TracklistRecord] = []
        self._pending = list(scenario.events)

    @property
    def controller(self) -> PrintController:
        """The controller under test."""
        return self._controller

    def run(self) -> SimulationResult:
        """Run the scenario with the ``press`` events of its timeline, without waiting."""
        end = self._end_time()
        step = 0
        while True:
            now = step * STEP_S
            if now > end + _TIME_TOLERANCE_S:
                break
            self.advance(now, presses=True)
            step += 1
        return self._result(end)

    def run_interactive(
        self,
        keys: queue.Queue[str | None],
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> SimulationResult:
        """Run in real time; every item of ``keys`` is a button gesture, ``q`` or ``None`` quits.

        An empty line is a press, ``d`` a double press (the tracklist receipt, if
        the scenario enables it) and ``l`` a long press (the credentials receipt
        with a pretend access point); other input is ignored.

        ``press``, ``press_double`` and ``end`` events of the scenario are ignored.
        """
        origin = clock()
        step = 0
        while True:
            now = step * STEP_S
            delay = origin + now - clock()
            if delay > 0:
                sleep(delay)
            self.advance(now, presses=False)
            if self._drain_keys(keys):
                return self._result(now)
            step += 1

    def advance(self, now: float, *, presses: bool) -> None:
        """Apply the events due at ``now`` and emit the packets of this step."""
        self._now = now
        self._move_decks(now)
        for event in self._due_events(now):
            self._apply(event, presses)
        self._emit_packets(now)
        self._controller.observe(now)
        self._last_time = now

    # -- internals

    def _wall_clock(self) -> datetime:
        return self._start + timedelta(seconds=self._now)

    def _end_time(self) -> float:
        events = self._scenario.events
        for event in events:
            if isinstance(event, EndEvent):
                return event.at
        return (events[-1].at if events else 0.0) + _TAIL_S

    def _due_events(self, now: float) -> list[Event]:
        due: list[Event] = []
        while self._pending and self._pending[0].at <= now + _TIME_TOLERANCE_S:
            due.append(self._pending.pop(0))
        return due

    def _apply(self, event: Event, presses: bool) -> None:
        if isinstance(event, PressEvent):
            if presses:
                self._press()
        elif isinstance(event, DoublePressEvent):
            if presses:
                self._press_tracklist()
        elif isinstance(event, LoadEvent):
            self._load(event)
        elif isinstance(event, PlayEvent):
            self._decks[event.deck].playing = True
        elif isinstance(event, PauseEvent):
            self._decks[event.deck].playing = False
        elif isinstance(event, OnAirEvent):
            self._decks[event.deck].on_air = event.value
        elif isinstance(event, MasterEvent):
            for deck in self._decks.values():
                deck.master = deck.spec.device_number == event.deck

    def _load(self, event: LoadEvent) -> None:
        deck = self._decks[event.deck]
        database = self._databases.get((event.source_player, event.slot))
        deck.source_player = event.source_player
        deck.slot = event.slot
        deck.track_id = event.track_id
        deck.track = database.track(event.track_id) if database is not None else None
        deck.playing = False
        deck.position_s = 0.0

    def _move_decks(self, now: float) -> None:
        """Advance playing decks to ``now``; a track that ends stops the deck."""
        elapsed = now - self._last_time
        for deck in self._decks.values():
            if not deck.playing:
                continue
            deck.position_s += elapsed
            if deck.track is not None and deck.position_s >= deck.track.duration_s:
                deck.position_s = float(deck.track.duration_s)
                deck.playing = False

    def _emit_packets(self, now: float) -> None:
        if now + _TIME_TOLERANCE_S >= self._next_keep_alive_at:
            self._next_keep_alive_at += KEEP_ALIVE_INTERVAL_S
            for deck in self._decks.values():
                spec = deck.spec
                self._source.handle_packet(_keep_alive(spec.device_number, "CDJ-SIM", spec.ip), now)
            if self._scenario.mixer_present:
                self._source.handle_packet(
                    _keep_alive(MIXER_DEVICE_NUMBER, "DJM-SIM", _MIXER_IP), now
                )
        for deck in self._decks.values():
            self._source.handle_packet(_status(deck), now)

    def _press(self) -> None:
        result = self._controller.press(self._now)
        line = format_press_line(self._now, result)
        self._presses.append(PressRecord(self._now, result, line))
        self._log(line)

    def _press_tracklist(self) -> None:
        result = self._controller.press_tracklist(self._now)
        line = format_tracklist_line(self._now, result)
        self._tracklists.append(TracklistRecord(self._now, result, line))
        self._log(line)

    def _press_long(self) -> None:
        """Print the credentials receipt as the device does after a long press."""
        lines = credentials_receipt_lines(FAKE_WIFI_SSID, FAKE_WIFI_PASSWORD)
        result = self._printer.print_receipt(
            render_text_receipt(
                lines,
                self._scenario.settings.layout,
                qr_data=wifi_qr_payload(FAKE_WIFI_SSID, FAKE_WIFI_PASSWORD),
                qr_caption=WIFI_QR_CAPTION,
            )
        )
        if isinstance(result, Path):
            self._credentials_files.append(result)
        self._log(f"t={self._now:7.1f}s  long press: credentials receipt for {FAKE_WIFI_SSID}")

    def _drain_keys(self, keys: queue.Queue[str | None]) -> bool:
        """Handle queued key presses; return whether the user wants to quit."""
        while True:
            try:
                key = keys.get_nowait()
            except queue.Empty:
                return False
            command = None if key is None else key.strip().lower()
            if command is None or command == "q":
                return True
            if command == "":
                self._press()
            elif command == "d":
                self._press_tracklist()
            elif command == "l":
                self._press_long()

    def _result(self, duration_s: float) -> SimulationResult:
        records: list[PressRecord | TracklistRecord] = [*self._presses, *self._tracklists]
        records.sort(key=lambda record: record.at)
        files = tuple(
            record.result.printer_result
            for record in records
            if isinstance(record.result.printer_result, Path)
        )
        if self._credentials_files:
            files = tuple(sorted({*files, *self._credentials_files}))
        return SimulationResult(tuple(self._presses), files, duration_s, tuple(self._tracklists))


def _keep_alive(number: int, name: str, ip: ipaddress.IPv4Address) -> KeepAlive:
    return KeepAlive(device_number=number, name=name, mac=f"02:00:00:00:00:{number:02x}", ip=ip)


def _status(deck: _SimDeck) -> PlayerStatus:
    """Build the status packet a player would send now."""
    track = deck.track
    bpm = track.bpm if track is not None else None
    beat_number: int | None = None
    if deck.loaded and bpm is not None and deck.spec.reports_beat_number:
        beat_number = 1 + int(deck.position_s * bpm / 60)
    if not deck.loaded:
        state = PlayState.NO_TRACK
    elif deck.playing:
        state = PlayState.PLAYING
    elif deck.position_s == 0.0:
        state = PlayState.PAUSED_AT_CUE
    else:
        state = PlayState.PAUSED
    return PlayerStatus(
        device_number=deck.spec.device_number,
        track_source_player=deck.source_player,
        track_slot=deck.slot,
        track_type=TrackType.REKORDBOX if deck.loaded else TrackType.NONE,
        rekordbox_id=deck.track_id,
        play_state=state,
        on_air=deck.on_air,
        tempo_master=deck.master,
        play_flag=deck.playing,
        pitch=1.0,
        bpm=bpm,
        beat_number=beat_number,
        packet_length=_STATUS_PACKET_LENGTH,
    )
