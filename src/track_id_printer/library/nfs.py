# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only NFSv2 client that fetches ``export.pdb`` from a player's medium.

The client is read-only by construction: the only procedures it can send are
the ones listed in :class:`PortmapProc`, :class:`MountProc` and
:class:`NfsProc` (portmapper ``GETPORT``, MOUNT ``MNT``/``UMNT``, NFS
``GETATTR``/``LOOKUP``/``READ``). Nothing that could modify a medium exists
in this module.

It is also a quiet client: a :class:`Pacer` is consulted right before every
datagram sent to the player except ``UMNT``, RPC retries included, so the
caller can rate limit and pause while a player loads a track.

Players expect export paths and file names as UTF-16LE byte strings inside the
XDR string fields. ASCII names make them answer with the error "stale" (70)
instead of "not found".
"""

from __future__ import annotations

import enum
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final, Protocol

from track_id_printer.library.onc_rpc import (
    AUTH_NULL_CREDENTIALS,
    AUTH_UNIX_CREDENTIALS,
    RpcClient,
    RpcError,
    RpcOptions,
    XdrError,
    XdrReader,
    pack_fixed_opaque,
    pack_opaque,
    pack_u32,
)
from track_id_printer.prodj.packets import MEDIA_SLOTS, TrackSlot

PORTMAPPER_PORT: Final = 111
PORTMAP_PROGRAM: Final = 100000
PORTMAP_VERSION: Final = 2
MOUNT_PROGRAM: Final = 100005
MOUNT_VERSION: Final = 1
NFS_PROGRAM: Final = 100003
NFS_VERSION: Final = 2

PROTOCOL_UDP: Final = 17


class PortmapProc(enum.IntEnum):
    """Portmapper procedures the client may send."""

    GETPORT = 3


class MountProc(enum.IntEnum):
    """MOUNT procedures the client may send."""

    MNT = 1
    UMNT = 3


class NfsProc(enum.IntEnum):
    """NFS procedures the client may send. All of them only read."""

    GETATTR = 1
    LOOKUP = 4
    READ = 6


NFS_OK: Final = 0
NFSERR_NOENT: Final = 2
NFSERR_STALE: Final = 70

FILE_HANDLE_SIZE: Final = 32
FATTR_SIZE: Final = 68
_FATTR_FILE_SIZE_OFFSET: Final = 20
_FATTR_MTIME_OFFSET: Final = 52

READ_CHUNK_SIZE: Final = 8192
MAX_FILE_SIZE: Final = 64 * 1024 * 1024
"""Larger files are refused."""

MAX_STALE_RECOVERIES: Final = 5
"""How often a transfer re-mounts after a stale handle before giving up."""

_MAX_NAME_BYTES: Final = 1024
_UMOUNT_TIMEOUT: Final = 1.0

EXPORT_PATHS: Final = {TrackSlot.USB: "/C/", TrackSlot.SD: "/B/"}
"""Export path of each medium slot."""

EXPORT_PDB_PATH: Final = ("PIONEER", "rekordbox", "export.pdb")


# --- Errors -------------------------------------------------------------------


class NfsError(Exception):
    """Base class for failures while reading from a player."""


class NfsProtocolError(NfsError):
    """The server sent something that is not valid MOUNT or NFS."""


class MountRefusedError(NfsError):
    """The player refused to mount the export."""

    def __init__(self, path: str, status: int) -> None:
        """Remember path and MOUNT status."""
        super().__init__(f"mount of {path!r} refused, status {status}")
        self.status = status


class NfsStatusError(NfsError):
    """The server answered an NFS call with an error status."""

    def __init__(self, status: int, what: str) -> None:
        """Remember the NFS status and what was being done."""
        super().__init__(f"NFS error {status} during {what}")
        self.status = status


class NfsFileNotFoundError(NfsStatusError):
    """A path component does not exist."""


class StaleHandleError(NfsStatusError):
    """The file handle is no longer valid (NFS error 70)."""


class FileTooLargeError(NfsError):
    """The file exceeds :data:`MAX_FILE_SIZE`."""


class UnsupportedSlotError(NfsError):
    """The slot has no readable rekordbox export."""


# --- Encoding -----------------------------------------------------------------


def encode_name(name: str) -> bytes:
    """Encode an export path or file name as an XDR string holding UTF-16LE."""
    raw = name.encode("utf-16-le")
    if len(raw) > _MAX_NAME_BYTES:
        raise XdrError("name too long")
    return pack_opaque(raw)


def parse_file_size(attributes: bytes) -> int:
    """Return the file size from a 68-byte fattr structure."""
    if len(attributes) != FATTR_SIZE:
        raise XdrError(f"fattr must be {FATTR_SIZE} bytes, got {len(attributes)}")
    return int.from_bytes(attributes[_FATTR_FILE_SIZE_OFFSET : _FATTR_FILE_SIZE_OFFSET + 4], "big")


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """Size and modification time of a file: what makes a partial download reusable."""

    size: int
    mtime_seconds: int
    mtime_microseconds: int


def parse_file_identity(attributes: bytes) -> FileIdentity:
    """Return size and modification time from a 68-byte fattr structure."""
    size = parse_file_size(attributes)
    seconds = int.from_bytes(attributes[_FATTR_MTIME_OFFSET : _FATTR_MTIME_OFFSET + 4], "big")
    micros = int.from_bytes(attributes[_FATTR_MTIME_OFFSET + 4 : _FATTR_MTIME_OFFSET + 8], "big")
    return FileIdentity(size, seconds, micros)


class ResumeState:
    """The bytes of one file read so far, for continuing after a failed attempt.

    Kept in memory only; its size is bounded by :data:`MAX_FILE_SIZE`. The
    bytes are used again only while the file on the player still has the same
    :class:`FileIdentity`, otherwise the download starts over.
    """

    def __init__(self) -> None:
        """Create an empty state."""
        self.identity: FileIdentity | None = None
        self.data = bytearray()

    def reset(self) -> None:
        """Forget everything."""
        self.identity = None
        self.data = bytearray()

    def __len__(self) -> int:
        """Return the number of bytes already read."""
        return len(self.data)


# --- Pacing -------------------------------------------------------------------


class Pacer(Protocol):
    """Called right before every datagram sent to the player except ``UMNT``.

    That includes portmapper lookups and every retry of an RPC call. May
    block to rate limit, or to pause while a player is loading a track
    (invariant 5), and may raise to stop the transfer. ``UMNT`` is exempt
    because it must always follow a mount, except while the pacer is paused.
    """

    @property
    def paused(self) -> bool:
        """Whether requests are currently held back (then not even ``UMNT`` is sent)."""

    def before_request(self) -> None:
        """Return when the next request may be sent."""


class RatePacer:
    """Limit the request rate and allow pausing from another thread."""

    def __init__(
        self,
        max_requests_per_second: float = 4.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        poll_interval: float = 0.1,
    ) -> None:
        """Create a pacer; ``clock`` and ``sleep`` can be replaced in tests."""
        if max_requests_per_second <= 0:
            raise ValueError("max_requests_per_second must be positive")
        self._interval = 1.0 / max_requests_per_second
        self._clock = clock
        self._sleep = sleep
        self._poll_interval = poll_interval
        self._paused = threading.Event()
        self._next_allowed: float | None = None

    @property
    def paused(self) -> bool:
        """Whether requests are currently held back."""
        return self._paused.is_set()

    def pause(self) -> None:
        """Hold back requests, for example while a player loads a track."""
        self._paused.set()

    def resume(self) -> None:
        """Allow requests again."""
        self._paused.clear()

    def before_request(self) -> None:
        """Block while paused and until the minimum interval has passed.

        A pause that starts during the interval wait holds the request back as
        well: the pause is checked again after every wait, and the request is
        only released when the interval is over and no pause is set.
        """
        while True:
            while self._paused.is_set():
                self._sleep(self._poll_interval)
            now = self._clock()
            if self._next_allowed is None or now >= self._next_allowed:
                break
            self._sleep(self._next_allowed - now)
        self._next_allowed = now + self._interval


# --- Client -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Ports:
    mount: int
    nfs: int


class NfsClient:
    """Read-only NFSv2 client for one player."""

    def __init__(
        self,
        host: str,
        *,
        pacer: Pacer | None = None,
        rpc_options: RpcOptions | None = None,
        portmapper_port: int = PORTMAPPER_PORT,
    ) -> None:
        """Create a client; nothing is sent before the first operation."""
        self._host = host
        self._pacer: Pacer = pacer or RatePacer()
        self._rpc_options = rpc_options or RpcOptions()
        self._portmapper_port = portmapper_port
        self._ports: _Ports | None = None

    # -- portmapper

    def _get_port(self, program: int, version: int) -> int:
        client = RpcClient(self._host, self._portmapper_port, self._rpc_options)
        args = pack_u32(program) + pack_u32(version) + pack_u32(PROTOCOL_UDP) + pack_u32(0)
        results = client.call(
            PORTMAP_PROGRAM,
            PORTMAP_VERSION,
            PortmapProc.GETPORT,
            args,
            credentials=AUTH_NULL_CREDENTIALS,
            before_send=self._pacer.before_request,
        )
        try:
            port = XdrReader(results).u32()
        except XdrError as error:
            raise NfsProtocolError(f"malformed GETPORT reply: {error}") from error
        if not 0 < port <= 0xFFFF:
            raise NfsError(f"program {program} version {version} is not registered")
        return port

    def _resolve_ports(self) -> _Ports:
        if self._ports is None:
            self._ports = _Ports(
                mount=self._get_port(MOUNT_PROGRAM, MOUNT_VERSION),
                nfs=self._get_port(NFS_PROGRAM, NFS_VERSION),
            )
        return self._ports

    # -- MOUNT

    def mount(self, export_path: str) -> bytes:
        """Mount an export and return the root file handle."""
        return self._mount(export_path, self._pacer.before_request)

    def _mount(self, export_path: str, before_send: Callable[[], None]) -> bytes:
        ports = self._resolve_ports()
        results = RpcClient(self._host, ports.mount, self._rpc_options).call(
            MOUNT_PROGRAM,
            MOUNT_VERSION,
            MountProc.MNT,
            encode_name(export_path),
            credentials=AUTH_UNIX_CREDENTIALS,
            before_send=before_send,
        )
        try:
            reader = XdrReader(results)
            status = reader.u32()
            if status != 0:
                raise MountRefusedError(export_path, status)
            return reader.fixed_opaque(FILE_HANDLE_SIZE)
        except XdrError as error:
            raise NfsProtocolError(f"malformed MNT reply: {error}") from error

    def unmount(self, export_path: str) -> None:
        """Tell the player we are done; failures are ignored."""
        options = RpcOptions(
            timeout=min(self._rpc_options.timeout, _UMOUNT_TIMEOUT),
            attempts=1,
            transport=self._rpc_options.transport,
            xid_source=self._rpc_options.xid_source,
            clock=self._rpc_options.clock,
        )
        try:
            ports = self._resolve_ports()
            RpcClient(self._host, ports.mount, options).call(
                MOUNT_PROGRAM,
                MOUNT_VERSION,
                MountProc.UMNT,
                encode_name(export_path),
                credentials=AUTH_UNIX_CREDENTIALS,
            )
        except (RpcError, NfsError, XdrError, OSError):
            return

    # -- NFS

    def _nfs_call(self, procedure: NfsProc, args: bytes, what: str) -> XdrReader:
        ports = self._resolve_ports()
        results = RpcClient(self._host, ports.nfs, self._rpc_options).call(
            NFS_PROGRAM,
            NFS_VERSION,
            procedure,
            args,
            credentials=AUTH_UNIX_CREDENTIALS,
            before_send=self._pacer.before_request,
        )
        reader = XdrReader(results)
        try:
            status = reader.u32()
        except XdrError as error:
            raise NfsProtocolError(f"malformed {what} reply: {error}") from error
        if status == NFSERR_STALE:
            raise StaleHandleError(status, what)
        if status == NFSERR_NOENT:
            raise NfsFileNotFoundError(status, what)
        if status != NFS_OK:
            raise NfsStatusError(status, what)
        return reader

    def lookup_identity(self, directory: bytes, name: str) -> tuple[bytes, FileIdentity]:
        """Look up ``name`` in a directory; return file handle, size and modification time."""
        what = f"lookup of {name!r}"
        args = pack_fixed_opaque(directory, FILE_HANDLE_SIZE) + encode_name(name)
        reader = self._nfs_call(NfsProc.LOOKUP, args, what)
        try:
            handle = reader.fixed_opaque(FILE_HANDLE_SIZE)
            return handle, parse_file_identity(reader.fixed_opaque(FATTR_SIZE))
        except XdrError as error:
            raise NfsProtocolError(f"malformed {what} reply: {error}") from error

    def lookup(self, directory: bytes, name: str) -> tuple[bytes, int]:
        """Look up ``name`` in a directory; return file handle and size."""
        handle, identity = self.lookup_identity(directory, name)
        return handle, identity.size

    def getattr_size(self, handle: bytes) -> int:
        """Return the size of the file behind ``handle``."""
        reader = self._nfs_call(
            NfsProc.GETATTR, pack_fixed_opaque(handle, FILE_HANDLE_SIZE), "getattr"
        )
        try:
            return parse_file_size(reader.fixed_opaque(FATTR_SIZE))
        except XdrError as error:
            raise NfsProtocolError(f"malformed getattr reply: {error}") from error

    def read(self, handle: bytes, offset: int, count: int) -> bytes:
        """Read up to ``count`` bytes at ``offset``."""
        args = (
            pack_fixed_opaque(handle, FILE_HANDLE_SIZE)
            + pack_u32(offset)
            + pack_u32(count)
            + pack_u32(0)  # totalcount, unused by the protocol
        )
        reader = self._nfs_call(NfsProc.READ, args, f"read at offset {offset}")
        try:
            reader.fixed_opaque(FATTR_SIZE)
            data = reader.opaque(count)
        except XdrError as error:
            raise NfsProtocolError(f"malformed read reply: {error}") from error
        return data

    # -- Whole files

    @contextmanager
    def _mounted(self, export_path: str) -> Iterator[bytes]:
        sent = False

        def before_send() -> None:
            nonlocal sent
            self._pacer.before_request()
            sent = True

        try:
            yield self._mount(export_path, before_send)
        finally:
            # Follows an MNT that was sent, also if it failed or was refused;
            # not if the pacer stopped the transfer before, and not while a deck
            # loads: nothing may reach the player during the pause, and the
            # player keeps no state that a missing UMNT would leave behind.
            if sent and not self._pacer.paused:
                self.unmount(export_path)

    def _resolve(self, root: bytes, names: tuple[str, ...]) -> tuple[bytes, FileIdentity]:
        handle, identity = root, FileIdentity(0, 0, 0)
        for name in names:
            handle, identity = self.lookup_identity(handle, name)
        return handle, identity

    def read_file(
        self,
        export_path: str,
        names: tuple[str, ...],
        *,
        resume: ResumeState | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> bytes:
        """Download the file at ``names`` below an export.

        On a stale handle the export is unmounted and mounted again and
        reading continues at the same offset. Players invalidate handles
        regularly during long downloads, so only consecutive stale handles
        without progress are limited, to :data:`MAX_STALE_RECOVERIES`.

        With ``resume`` the bytes read so far stay in that state, also if the
        download fails. A later call with the same state continues at that
        offset as long as size and modification time of the file are
        unchanged; otherwise it starts over. ``progress(done, total)`` is
        called after every read.
        """
        if not names:
            raise ValueError("names must not be empty")
        state = resume if resume is not None else ResumeState()
        buffer = state.data
        first_attempt = True
        recoveries = 0
        progress_at_last_stale = -1
        while True:
            try:
                with self._mounted(export_path) as root:
                    handle, identity = self._resolve(root, names)
                    if first_attempt and state.identity is not None and identity != state.identity:
                        state.reset()  # The file changed since the last attempt: start over.
                        buffer = state.data
                    if state.identity is None:
                        if identity.size > MAX_FILE_SIZE:
                            raise FileTooLargeError(
                                f"file is {identity.size} bytes, limit is {MAX_FILE_SIZE}"
                            )
                        state.identity = identity
                    elif identity != state.identity:
                        state.reset()
                        raise NfsError("file changed during download")
                    first_attempt = False
                    expected_size = identity.size
                    while len(buffer) < expected_size:
                        count = min(READ_CHUNK_SIZE, expected_size - len(buffer))
                        data = self.read(handle, len(buffer), count)
                        if not data:
                            raise NfsProtocolError("server returned no data before end of file")
                        buffer += data
                        if progress is not None:
                            progress(len(buffer), expected_size)
                    return bytes(buffer)
            except StaleHandleError:
                if len(buffer) > progress_at_last_stale:
                    recoveries = 0
                progress_at_last_stale = len(buffer)
                recoveries += 1
                first_attempt = False
                if recoveries > MAX_STALE_RECOVERIES:
                    raise


def fetch_export_pdb(
    host: str,
    slot: int,
    *,
    pacer: Pacer | None = None,
    rpc_options: RpcOptions | None = None,
    portmapper_port: int = PORTMAPPER_PORT,
    resume: ResumeState | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> bytes:
    """Download ``PIONEER/rekordbox/export.pdb`` from a player's USB or SD slot.

    Blocks; run it in a worker thread. ``resume`` and ``progress`` are
    described at :meth:`NfsClient.read_file`. Raises :class:`NfsError` or
    :class:`track_id_printer.library.onc_rpc.RpcError` on failure.
    """
    try:
        export_path = EXPORT_PATHS[TrackSlot(slot)]
    except (ValueError, KeyError):
        raise UnsupportedSlotError(
            f"slot {slot} has no export; expected one of {sorted(MEDIA_SLOTS)}"
        ) from None
    client = NfsClient(host, pacer=pacer, rpc_options=rpc_options, portmapper_port=portmapper_port)
    return client.read_file(export_path, EXPORT_PDB_PATH, resume=resume, progress=progress)
