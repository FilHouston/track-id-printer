# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only status of the running device, for the web interface.

Plain immutable data: :meth:`track_id_printer.service.DeviceService.status`
builds it, the web interface (a later change) only formats it.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime

from track_id_printer.selection import Reason


class MediaReadState(enum.Enum):
    """Progress of reading the ``export.pdb`` of one medium."""

    READING = "reading"
    READY = "ready"
    FAILED = "failed"
    """The last attempt failed; the source retries with a growing delay."""


@dataclass(frozen=True, slots=True)
class MediaStatus:
    """The database of one medium."""

    source_player: int
    slot: int
    state: MediaReadState
    error: str | None = None


@dataclass(frozen=True, slots=True)
class DeckStatus:
    """One fresh deck with the reason the selection rule gave for it."""

    device_number: int
    reason: Reason
    selected: bool
    playing: bool
    on_air: bool
    tempo_master: bool
    title: str | None
    artist: str | None


@dataclass(frozen=True, slots=True)
class PrintStatus:
    """The outcome of the last print job."""

    ok: bool
    at: datetime
    """Wall-clock time the job ended."""
    detail: str
    """What the back end returned, or the error text."""


@dataclass(frozen=True, slots=True)
class PrinterStatus:
    """The printer back end."""

    backend: str
    """``serial`` or ``png``."""
    busy: bool
    last: PrintStatus | None


@dataclass(frozen=True, slots=True)
class WifiStatus:
    """Wi-Fi as the state machine sees it."""

    enabled: bool
    state: str
    """A :class:`~track_id_printer.network.wifi.WifiState` value, or ``disabled``."""
    access_point_ssid: str | None = None
    access_point_remaining_s: float | None = None


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    """Everything the status page shows."""

    version: str
    uptime_s: float
    decks: tuple[DeckStatus, ...]
    mixer_present: bool
    printable: bool
    """Whether a press would print now (this is what the LED ring shows)."""
    cooldown_running: bool
    rate_limited: bool
    media: tuple[MediaStatus, ...]
    media_paused: bool
    """Media reading is paused because a deck is loading a track."""
    printer: PrinterStatus
    wifi: WifiStatus
    healthy_reported: bool
