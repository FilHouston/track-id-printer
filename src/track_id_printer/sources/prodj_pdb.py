# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Track source built from Pro DJ Link status packets and ``export.pdb`` files.

:class:`ProDjLinkPdbSource` is a state machine like
:class:`track_id_printer.prodj.state.DeckTracker`: the caller passes every
packet and every snapshot request together with a timestamp. It decides when a
medium's database must be fetched and hands the work to a
:class:`MetadataFetcher`. Only :class:`ExportPdbFetcher` touches threads and
the network (through :mod:`track_id_printer.library.nfs`, which is read-only).

Media are keyed by ``(source player, slot)``: with a link load a deck plays a
track from another player's medium, so the database of that medium is used.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Final, Protocol

from track_id_printer.library.nfs import PORTMAPPER_PORT, RatePacer, ResumeState, fetch_export_pdb
from track_id_printer.library.onc_rpc import RpcOptions
from track_id_printer.library.pdb import ExportDatabase, TrackInfo, parse_export
from track_id_printer.prodj.packets import KeepAlive, Packet, PlayerStatus
from track_id_printer.prodj.state import DeckSnapshot, DeckState, DeckTracker
from track_id_printer.sources.base import EnrichedDeck, SourceSnapshot

_LOGGER = logging.getLogger(__name__)

PROGRESS_LOG_STEP: Final = 25
"""A running download is logged at every this many percent."""

MAX_RESUME_STATES: Final = 2
"""Partial downloads kept for continuing; the oldest is dropped beyond this (memory bound)."""

FETCH_RETRY_INITIAL_S: Final = 30.0
"""Wait before the first retry of a failed fetch; doubles with every failure."""

FETCH_RETRY_MAX_S: Final = 600.0
"""The retry wait never grows beyond this."""

MISS_REFETCH_INTERVAL_S: Final = 60.0
"""A medium is refetched after a lookup miss at most this often."""

PLAYER_GONE_S: Final = 60.0
"""A player without keep-alive and status for this long is gone; its media are dropped."""

MediumKey = tuple[int, int]
"""A medium as (source player, slot)."""

FetchResult = ExportDatabase | Exception

DeliverFunction = Callable[[MediumKey, FetchResult, float], None]


class MetadataFetcher(Protocol):
    """Fetches databases in the background, one at a time."""

    def bind(self, deliver: DeliverFunction) -> None:
        """Set the function that receives every result, possibly from another thread."""

    def request(self, host: str, slot: int, key: MediumKey) -> None:
        """Start fetching the database of a medium; must not block."""

    def set_loading(self, loading: bool) -> None:
        """Tell whether a deck is loading a track; media access must pause meanwhile."""


@dataclass(slots=True)
class _Medium:
    """Mutable bookkeeping for one medium; never leaves this module."""

    database: ExportDatabase | None = None
    fetching: bool = False
    last_request_at: float | None = None
    next_fetch_at: float = 0.0
    failures: int = 0


def retry_delay_s(failures: int) -> float:
    """Return the wait after ``failures`` consecutive failed fetches (at least one)."""
    exponent = max(failures - 1, 0)
    return min(FETCH_RETRY_INITIAL_S * 2.0**exponent, FETCH_RETRY_MAX_S)


class ProDjLinkPdbSource:
    """Decks from status packets, metadata from the players' ``export.pdb``."""

    def __init__(
        self,
        fetcher: MetadataFetcher,
        host_check: Callable[[KeepAlive], bool] | None = None,
    ) -> None:
        """Create a source that uses ``fetcher`` for database downloads.

        ``host_check`` decides whether the address in a keep-alive may be used
        as the player's host (see :mod:`track_id_printer.prodj.host_check`);
        without it every address is accepted (simulation and tests).
        """
        self._host_check = host_check
        self._fetcher = fetcher
        self._tracker = DeckTracker()
        self._hosts: dict[int, str] = {}
        self._player_seen_at: dict[int, float] = {}
        self._media: dict[MediumKey, _Medium] = {}
        self._any_loading = False
        # Results arrive from the worker thread; a fetcher may also answer
        # synchronously from request(), hence the re-entrant lock.
        self._lock = threading.RLock()
        fetcher.bind(self.deliver)

    @property
    def any_loading(self) -> bool:
        """Whether a fresh deck was loading a track at the last update."""
        with self._lock:
            return self._any_loading

    def handle_packet(self, packet: Packet, now: float) -> None:
        """Feed one parsed packet received at time ``now``."""
        with self._lock:
            if isinstance(packet, KeepAlive):
                if self._host_check is None or self._host_check(packet):
                    self._hosts[packet.device_number] = str(packet.ip)
                else:
                    self._hosts.pop(packet.device_number, None)
                self._player_seen_at[packet.device_number] = now
            elif isinstance(packet, PlayerStatus):
                self._player_seen_at[packet.device_number] = now
            self._tracker.update(packet, now)
            self._maintain(now)

    def deliver(self, key: MediumKey, result: FetchResult, now: float) -> None:
        """Receive the result of a fetch; results for dropped media are ignored.

        A failed refetch keeps the database that is already loaded.
        """
        with self._lock:
            medium = self._media.get(key)
            if medium is None:
                return
            medium.fetching = False
            if isinstance(result, Exception):
                medium.failures += 1
                delay = retry_delay_s(medium.failures)
                medium.next_fetch_at = now + delay
                _LOGGER.warning(
                    "track data of player %d slot %d not read (failure %d), next try in %.0f s",
                    key[0],
                    key[1],
                    medium.failures,
                    delay,
                )
            else:
                medium.database = result
                medium.failures = 0
                medium.next_fetch_at = 0.0

    def snapshot(self, now: float) -> SourceSnapshot:
        """Return the fresh decks with their tracks at time ``now``."""
        with self._lock:
            decks = self._maintain(now)
            return SourceSnapshot(
                decks=tuple(EnrichedDeck(deck, self._lookup(deck)) for deck in decks.decks),
                mixer_present=decks.mixer_present,
            )

    # -- internals; all called with the lock held

    def _maintain(self, now: float) -> DeckSnapshot:
        """Evict gone media, request needed fetches and tell the fetcher about loading."""
        decks = self._tracker.snapshot(now)
        self._evict(now)
        for deck in decks.decks:
            self._request_if_needed(deck, now)
        if decks.any_loading != self._any_loading:
            self._any_loading = decks.any_loading
            self._fetcher.set_loading(decks.any_loading)
        return decks

    def _evict(self, now: float) -> None:
        for key, medium in list(self._media.items()):
            seen_at = self._player_seen_at.get(key[0])
            gone = seen_at is None or now - seen_at > PLAYER_GONE_S
            if gone and not medium.fetching:
                del self._media[key]

    def _request_if_needed(self, deck: DeckState, now: float) -> None:
        status = deck.status
        if not status.has_rekordbox_track:
            return
        host = self._hosts.get(status.track_source_player)
        if host is None:
            return
        key = (status.track_source_player, status.track_slot)
        medium = self._media.setdefault(key, _Medium())
        if medium.fetching or now < medium.next_fetch_at:
            return
        if medium.database is not None:
            # Already loaded: only a lookup miss (for example a swapped stick)
            # justifies another fetch, and not too often.
            if medium.database.track(status.rekordbox_id) is not None:
                return
            last = medium.last_request_at
            if last is not None and now - last < MISS_REFETCH_INTERVAL_S:
                return
        medium.fetching = True
        medium.last_request_at = now
        _LOGGER.info(
            "reading track data of player %d slot %d from %s (requested by deck %d)",
            key[0],
            key[1],
            host,
            deck.device_number,
        )
        self._fetcher.request(host, status.track_slot, key)

    def _lookup(self, deck: DeckState) -> TrackInfo | None:
        status = deck.status
        if not status.has_rekordbox_track:
            return None
        medium = self._media.get((status.track_source_player, status.track_slot))
        if medium is None or medium.database is None:
            return None
        return medium.database.track(status.rekordbox_id)


class ExportPdbFetcher:
    """Downloads and parses ``export.pdb`` files, one at a time, on a worker thread.

    Fetches of all players share one thread and one pacer, so the players are
    read strictly one after the other. :meth:`set_loading` pauses the pacer
    while a deck loads a track (invariant 5).
    """

    def __init__(
        self,
        *,
        pacer: RatePacer | None = None,
        rpc_options: RpcOptions | None = None,
        portmapper_port: int = PORTMAPPER_PORT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a fetcher; the worker thread starts with the first request."""
        self._pacer = pacer or RatePacer()
        self._rpc_options = rpc_options
        self._portmapper_port = portmapper_port
        self._clock = clock
        self._deliver: DeliverFunction | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="export-pdb")
        # Partial downloads of failed fetches, by medium; only the worker thread uses it.
        self._resume: OrderedDict[MediumKey, tuple[str, ResumeState]] = OrderedDict()

    @property
    def pacer(self) -> RatePacer:
        """The pacer shared by all fetches."""
        return self._pacer

    def bind(self, deliver: DeliverFunction) -> None:
        """Set the function that receives every result."""
        self._deliver = deliver

    def request(self, host: str, slot: int, key: MediumKey) -> None:
        """Queue a fetch; returns immediately."""
        self._executor.submit(self._run, host, slot, key)

    def set_loading(self, loading: bool) -> None:
        """Pause the media reader while a deck loads a track, resume afterwards."""
        if loading:
            self._pacer.pause()
        else:
            self._pacer.resume()

    def close(self) -> None:
        """Drop queued fetches; one that is already running ends on its own."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _resume_state(self, host: str, key: MediumKey) -> ResumeState:
        entry = self._resume.pop(key, None)
        state = entry[1] if entry is not None and entry[0] == host else ResumeState()
        self._resume[key] = (host, state)
        while len(self._resume) > MAX_RESUME_STATES:
            self._resume.popitem(last=False)
        return state

    def _run(self, host: str, slot: int, key: MediumKey) -> None:
        result: FetchResult
        started = self._clock()
        state = self._resume_state(host, key)
        resumed_at = len(state)
        if resumed_at:
            _LOGGER.info(
                "player %d slot %d: continuing track data download at byte %d",
                key[0],
                key[1],
                resumed_at,
            )
        else:
            _LOGGER.info("player %d slot %d: starting track data download", key[0], key[1])
        next_percent = PROGRESS_LOG_STEP

        def report(done: int, total: int) -> None:
            nonlocal next_percent
            percent = 100 * done // total if total else 100
            if percent >= next_percent and done < total:
                _LOGGER.info(
                    "player %d slot %d: %d of %d bytes read (%d %%)",
                    key[0],
                    key[1],
                    done,
                    total,
                    percent,
                )
                next_percent = percent // PROGRESS_LOG_STEP * PROGRESS_LOG_STEP + PROGRESS_LOG_STEP

        try:
            data = fetch_export_pdb(
                host,
                slot,
                pacer=self._pacer,
                rpc_options=self._rpc_options,
                portmapper_port=self._portmapper_port,
                resume=state,
                progress=report,
            )
            self._resume.pop(key, None)
            result = parse_export(data)
            _LOGGER.info(
                "player %d slot %d: track data read, %d bytes in %.0f s",
                key[0],
                key[1],
                len(data),
                self._clock() - started,
            )
        except Exception as error:  # Any failure must reach the source and be retried later.
            result = error
            _LOGGER.warning(
                "player %d slot %d: reading track data failed after %.0f s, %d bytes kept: %s: %s",
                key[0],
                key[1],
                self._clock() - started,
                len(state),
                type(error).__name__,
                error,
            )
        if self._deliver is not None:
            self._deliver(key, result, self._clock())
