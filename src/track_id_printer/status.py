# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only status of the running device, for the web interface.

Plain immutable data: :meth:`track_id_printer.service.DeviceService.status`
builds it, the web interface only formats it. :func:`to_dict` converts it to
the JSON-safe dictionary that ``SetupHooks.status`` returns and that the
status page and ``/status.json`` consume.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from typing import Any

from track_id_printer.selection import Reason


class MediaReadState(enum.Enum):
    """Progress of reading the ``export.pdb`` of one medium."""

    READING = "reading"
    READY = "ready"
    FAILED = "failed"
    """The last attempt failed; the source retries with a growing delay."""


@dataclass(frozen=True, slots=True)
class PlayerStatus:
    """A device that announced itself on the Pro DJ Link network."""

    device_number: int
    name: str
    """Model name as the device announces it."""
    kind: str
    """``player`` or ``mixer``."""
    address: str
    """IPv4 address."""


@dataclass(frozen=True, slots=True)
class AnnouncerStatus:
    """How the device itself takes part in the Pro DJ Link network."""

    state: str
    """A :class:`~track_id_printer.prodj.announcer.AnnounceState` value."""
    device_number: int | None
    """The virtual device number being claimed or held."""
    address: str | None
    """The IPv4 address the device announces."""
    collisions: int = 0
    """How often another device used the device's number since the start."""
    last_collision_number: int | None = None
    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class MediaStatus:
    """The database of one medium."""

    source_player: int
    slot: int
    state: MediaReadState
    error: str | None = None
    bytes_read: int | None = None
    """Bytes of ``export.pdb`` read so far while reading; ``None`` otherwise."""
    total_bytes: int | None = None
    """Size of ``export.pdb`` while reading, once known; ``None`` otherwise."""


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
    interrupted: bool = False
    """The link broke while sending: part of the receipt may be on paper."""


@dataclass(frozen=True, slots=True)
class PrinterStatus:
    """The printer back end."""

    backend: str
    """``bluetooth``, ``serial`` or ``png``."""
    busy: bool
    last: PrintStatus | None
    target: str = ""
    """Address and channel, port, or empty (PNG)."""
    checked: bool = False
    """Whether reachability is checked at all (not for PNG files)."""
    reachable: bool | None = None
    """Outcome of the last connection (a probe or a print); ``None`` before the first one."""
    reachability_at: datetime | None = None
    """Wall-clock time of that connection."""
    reachability_detail: str = ""
    """Why the last connection failed; empty after a success."""
    ready: bool = True
    """Whether the printer counts as reachable (or is not checked); a hint, not a gate."""
    trust: str = ""
    """Renewal of the Bluetooth trust: ``pending``, ``waiting``, ``trusted``, ``failed`` or
    empty (no Bluetooth printer address)."""
    trust_detail: str = ""
    """Why the controller is waited for or the renewal failed."""


@dataclass(frozen=True, slots=True)
class WifiStatus:
    """Wi-Fi as the state machine sees it."""

    enabled: bool
    state: str
    """A :class:`~track_id_printer.network.wifi.WifiState` value, or ``disabled``."""
    access_point_ssid: str | None = None
    access_point_remaining_s: float | None = None
    web_url: str | None = None
    """Where the web interface is reachable right now, or ``None`` if it is not served."""


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    """Everything the status page shows."""

    version: str
    uptime_s: float
    """Seconds since the device booted (since the service started where that is unknown)."""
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
    players: tuple[PlayerStatus, ...] = ()
    """Detected players and mixers, by device number."""
    recent_prints: tuple[PrintStatus, ...] = ()
    """The last receipts, newest first."""
    announcer: AnnouncerStatus | None = None
    """The device on the DJ network; ``None`` if it does not take part (no interface)."""
    clock_set: bool = True
    """``False`` if the time could not be loaded from the real-time clock at start and has not
    been set since; receipts show a wrong date and time."""


def to_dict(value: object) -> Any:
    """Convert status data to JSON-safe values.

    Dataclasses become dictionaries (field name to value), enums their value,
    times ISO 8601 strings and tuples lists. The result of
    ``to_dict(service_status)`` has the keys of :class:`ServiceStatus`; its
    ``decks``, ``media``, ``players`` and ``recent_prints`` are lists of
    objects, ``printer.last``, ``announcer`` and the ``error``,
    ``bytes_read`` and ``total_bytes`` of a medium may be ``None``.
    """
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_dict(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (tuple, list)):
        return [to_dict(item) for item in value]
    return value
