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

A database belongs to one *version* of a medium: what was in the slot while
the player kept announcing itself from the same address. The version ends,
and with it its database, a running read and every result still on its way,
when

* the player announces itself with another IP or MAC address,
* the player's own status packets report the slot empty after they had
  reported it mounted (the medium was ejected; a deck without a track is not a
  medium change), or
* no valid keep-alive of the player arrived for :data:`HOST_EXPIRY_S`.

No request goes to a player whose address is not confirmed by a recent valid
keep-alive. The wait after failed reads belongs to the slot, not to a version:
it survives all of the above and only a successful read clears it.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Final, Protocol

from track_id_printer.library.nfs import (
    PORTMAPPER_PORT,
    Pacer,
    RatePacer,
    ResumeState,
    fetch_export_pdb,
)
from track_id_printer.library.onc_rpc import RpcOptions
from track_id_printer.library.pdb import ExportDatabase, TrackInfo, parse_export
from track_id_printer.prodj.packets import MEDIA_SLOTS, KeepAlive, Packet, PlayerStatus
from track_id_printer.prodj.state import DeckSnapshot, DeckState, DeckTracker
from track_id_printer.sources.base import EnrichedDeck, SourceSnapshot
from track_id_printer.status import MediaReadState, MediaStatus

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

HOST_EXPIRY_S: Final = 10.0
"""A player without a valid keep-alive for this long has gone (players send one every 1.5 s).

Its address is no longer used, its media are dropped and running reads stop.
"""

MediumKey = tuple[int, int]
"""A medium as (source player, slot)."""

HostIdentity = tuple[str, str]
"""IP and MAC address a player announced itself with."""

FetchResult = ExportDatabase | Exception


class FetchCancelledError(Exception):
    """The medium version of a job ended before its read was complete."""


@dataclass(eq=False, slots=True)
class FetchJob:
    """One request to read the database of one version of a medium.

    The source creates it and the fetcher hands it back with the result; a
    result for a job that is no longer the current one of its medium is
    dropped. ``cancelled`` is set when the version ends: the fetcher then
    sends nothing more for this job. The fetcher updates ``bytes_read`` and
    ``total_bytes`` while it reads.
    """

    key: MediumKey
    host: str
    generation: int
    cancelled: threading.Event = field(default_factory=threading.Event)
    bytes_read: int = 0
    total_bytes: int | None = None

    @property
    def slot(self) -> int:
        """The slot of the medium on its player."""
        return self.key[1]


DeliverFunction = Callable[[FetchJob, FetchResult, float], None]


class MetadataFetcher(Protocol):
    """Fetches databases in the background, one at a time."""

    def bind(self, deliver: DeliverFunction) -> None:
        """Set the function that receives every result, possibly from another thread."""

    def request(self, job: FetchJob) -> None:
        """Start fetching the database for ``job``; must not block."""

    def set_loading(self, loading: bool) -> None:
        """Tell whether a deck is loading a track; media access must pause meanwhile."""


@dataclass(slots=True)
class _Medium:
    """Mutable bookkeeping for one version of a medium; never leaves this module."""

    source: HostIdentity
    generation: int
    database: ExportDatabase | None = None
    job: FetchJob | None = None
    last_request_at: float | None = None
    error: str | None = None


@dataclass(slots=True)
class _Backoff:
    """Failed reads of one slot; outlives the versions of its media."""

    failures: int = 0
    next_fetch_at: float = 0.0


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
        self._hosts: dict[int, HostIdentity] = {}
        self._confirmed_at: dict[int, float] = {}
        self._media: dict[MediumKey, _Medium] = {}
        self._backoff: dict[MediumKey, _Backoff] = {}
        # Last certain state of each player's own slots, and the slots that
        # were ever reported mounted: only for those an empty report counts,
        # so a player that never reports a mounted medium changes nothing.
        self._mounted: dict[MediumKey, bool] = {}
        self._seen_mounted: set[MediumKey] = set()
        self._generations = itertools.count(1)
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
                self._handle_keep_alive(packet, now)
            elif isinstance(packet, PlayerStatus):
                self._handle_own_media(packet)
            self._tracker.update(packet, now)
            self._maintain(now)

    def deliver(self, job: FetchJob, result: FetchResult, now: float) -> None:
        """Receive the result of a fetch.

        Results of a medium version that has ended, or of a job that is not
        the current one of its medium, are ignored. A failed refetch keeps the
        database that is already loaded.
        """
        with self._lock:
            key = job.key
            medium = self._media.get(key)
            if medium is None or medium.job is not job:
                _LOGGER.debug("player %d slot %d: result of an ended read ignored", *key)
                return
            medium.job = None
            if isinstance(result, FetchCancelledError):
                return
            if isinstance(result, Exception):
                backoff = self._backoff.setdefault(key, _Backoff())
                backoff.failures += 1
                delay = retry_delay_s(backoff.failures)
                backoff.next_fetch_at = now + delay
                medium.error = f"{type(result).__name__}: {result}"
                _LOGGER.warning(
                    "track data of player %d slot %d not read (failure %d), next try in %.0f s",
                    key[0],
                    key[1],
                    backoff.failures,
                    delay,
                )
            else:
                medium.database = result
                medium.error = None
                self._backoff.pop(key, None)

    def snapshot(self, now: float) -> SourceSnapshot:
        """Return the fresh decks with their tracks at time ``now``."""
        with self._lock:
            decks = self._maintain(now)
            return SourceSnapshot(
                decks=tuple(EnrichedDeck(deck, self._lookup(deck)) for deck in decks.decks),
                mixer_present=decks.mixer_present,
            )

    def media(self) -> tuple[MediaStatus, ...]:
        """Return the read state of every current medium version, as of the last update."""
        with self._lock:
            return tuple(_media_status(key, medium) for key, medium in sorted(self._media.items()))

    # -- internals; all called with the lock held

    def _handle_keep_alive(self, packet: KeepAlive, now: float) -> None:
        number = packet.device_number
        if self._host_check is not None and not self._host_check(packet):
            # Not usable as an address, and no sign that the player is still there.
            self._hosts.pop(number, None)
            return
        identity = (str(packet.ip), packet.mac)
        self._hosts[number] = identity
        self._confirmed_at[number] = now
        for key, medium in list(self._media.items()):
            if key[0] == number and medium.source != identity:
                self._drop(key, f"player now announces {identity[0]}, was {medium.source[0]}")

    def _handle_own_media(self, status: PlayerStatus) -> None:
        for slot in MEDIA_SLOTS:
            mounted = status.medium_mounted(slot)
            if mounted is None:
                continue
            key = (status.device_number, int(slot))
            before = self._mounted.get(key)
            self._mounted[key] = mounted
            if mounted:
                self._seen_mounted.add(key)
            if before is not None and before != mounted:
                self._drop(key, "medium inserted" if mounted else "medium ejected")

    def _maintain(self, now: float) -> DeckSnapshot:
        """Expire silent players, tell the fetcher about loading, then request fetches.

        The loading state reaches the fetcher first, so a request made in the
        same update already waits for the load to end.
        """
        decks = self._tracker.snapshot(now)
        self._expire(now)
        if decks.any_loading != self._any_loading:
            self._any_loading = decks.any_loading
            self._fetcher.set_loading(decks.any_loading)
        for deck in decks.decks:
            self._request_if_needed(deck, now)
        return decks

    def _expire(self, now: float) -> None:
        for number, confirmed_at in list(self._confirmed_at.items()):
            if now - confirmed_at <= HOST_EXPIRY_S:
                continue
            del self._confirmed_at[number]
            self._hosts.pop(number, None)
            for key in [key for key in self._mounted if key[0] == number]:
                del self._mounted[key]
                self._seen_mounted.discard(key)
            for key in [key for key in self._media if key[0] == number]:
                self._drop(key, f"no keep-alive for {now - confirmed_at:.0f} s")

    def _drop(self, key: MediumKey, reason: str) -> None:
        """End the current version of a medium: database, running read and pending result."""
        medium = self._media.pop(key, None)
        if medium is None:
            return
        if medium.job is not None:
            medium.job.cancelled.set()
        _LOGGER.info("player %d slot %d: track data dropped (%s)", key[0], key[1], reason)

    def _request_if_needed(self, deck: DeckState, now: float) -> None:
        status = deck.status
        if not status.has_rekordbox_track:
            return
        key = (status.track_source_player, status.track_slot)
        host = self._hosts.get(key[0])
        if host is None:
            return
        if key in self._seen_mounted and self._mounted.get(key) is False:
            return  # The source player reports the slot empty.
        medium = self._media.get(key)
        if medium is not None and medium.source != host:
            self._drop(key, "player address changed")
            medium = None
        if medium is not None and medium.job is not None:
            return
        backoff = self._backoff.get(key)
        if backoff is not None and now < backoff.next_fetch_at:
            return
        if medium is not None and medium.database is not None:
            # Already loaded: only a lookup miss (for example a re-export)
            # justifies another fetch, and not too often.
            if medium.database.track(status.rekordbox_id) is not None:
                return
            last = medium.last_request_at
            if last is not None and now - last < MISS_REFETCH_INTERVAL_S:
                return
        if medium is None:
            medium = _Medium(source=host, generation=next(self._generations))
            self._media[key] = medium
        job = FetchJob(key, host[0], medium.generation)
        medium.job = job
        medium.last_request_at = now
        _LOGGER.info(
            "reading track data of player %d slot %d from %s (requested by deck %d)",
            key[0],
            key[1],
            host[0],
            deck.device_number,
        )
        self._fetcher.request(job)

    def _lookup(self, deck: DeckState) -> TrackInfo | None:
        status = deck.status
        if not status.has_rekordbox_track:
            return None
        medium = self._media.get((status.track_source_player, status.track_slot))
        if medium is None or medium.database is None:
            return None
        return medium.database.track(status.rekordbox_id)


def _media_status(key: MediumKey, medium: _Medium) -> MediaStatus:
    if medium.database is not None:
        return MediaStatus(key[0], key[1], MediaReadState.READY)
    job = medium.job
    if job is not None:
        return MediaStatus(
            key[0],
            key[1],
            MediaReadState.READING,
            bytes_read=job.bytes_read,
            total_bytes=job.total_bytes,
        )
    if medium.error is not None:
        return MediaStatus(key[0], key[1], MediaReadState.FAILED, medium.error)
    return MediaStatus(key[0], key[1], MediaReadState.READING)


class _JobPacer:
    """The shared pacer, plus a stop as soon as the job's medium version has ended."""

    def __init__(self, pacer: Pacer, cancelled: threading.Event) -> None:
        self._pacer = pacer
        self._cancelled = cancelled

    @property
    def paused(self) -> bool:
        return self._pacer.paused

    def before_request(self) -> None:
        self._check()
        self._pacer.before_request()  # May wait for a pause to end: check again afterwards.
        self._check()

    def _check(self) -> None:
        if self._cancelled.is_set():
            raise FetchCancelledError("the medium changed or its player has gone")


class ExportPdbFetcher:
    """Downloads and parses ``export.pdb`` files, one at a time, on a worker thread.

    Fetches of all players share one thread and one pacer, so the players are
    read strictly one after the other. :meth:`set_loading` pauses the pacer
    while a deck loads a track (invariant 5). A job whose medium version has
    ended is skipped if it has not started yet, and stops before its next
    request to the player otherwise.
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
        # Partial downloads of failed fetches, by medium, with the host and the
        # medium version they belong to; only the worker thread uses it.
        self._resume: OrderedDict[MediumKey, tuple[tuple[str, int], ResumeState]] = OrderedDict()

    @property
    def pacer(self) -> RatePacer:
        """The pacer shared by all fetches."""
        return self._pacer

    def bind(self, deliver: DeliverFunction) -> None:
        """Set the function that receives every result."""
        self._deliver = deliver

    def request(self, job: FetchJob) -> None:
        """Queue a fetch; returns immediately."""
        self._executor.submit(self._run, job)

    def set_loading(self, loading: bool) -> None:
        """Pause the media reader while a deck loads a track, resume afterwards."""
        if loading:
            self._pacer.pause()
        else:
            self._pacer.resume()

    def close(self) -> None:
        """Drop queued fetches; one that is already running ends on its own."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _resume_state(self, job: FetchJob) -> ResumeState:
        """Return the partial download of the same medium version, or a fresh state."""
        owner = (job.host, job.generation)
        entry = self._resume.pop(job.key, None)
        state = entry[1] if entry is not None and entry[0] == owner else ResumeState()
        self._resume[job.key] = (owner, state)
        while len(self._resume) > MAX_RESUME_STATES:
            self._resume.popitem(last=False)
        return state

    def _run(self, job: FetchJob) -> None:
        result: FetchResult
        key = job.key
        if job.cancelled.is_set():
            # Queued for a medium version that has ended: nothing is sent.
            _LOGGER.info("player %d slot %d: track data read skipped, medium gone", *key)
            self._finish(job, FetchCancelledError("the medium changed before the read started"))
            return
        started = self._clock()
        state = self._resume_state(job)
        resumed_at = len(state)
        job.bytes_read = resumed_at
        job.total_bytes = state.identity.size if state.identity is not None else None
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
            job.bytes_read, job.total_bytes = done, total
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
                job.host,
                job.slot,
                pacer=_JobPacer(self._pacer, job.cancelled),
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
        except FetchCancelledError as error:
            result = error
            _LOGGER.info(
                "player %d slot %d: track data read stopped after %.0f s, medium gone",
                key[0],
                key[1],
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
        self._finish(job, result)

    def _finish(self, job: FetchJob, result: FetchResult) -> None:
        if self._deliver is not None:
            self._deliver(job, result, self._clock())
