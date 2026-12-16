# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Minimal ONC RPC version 2 over UDP with XDR encoding helpers.

Only what the read-only NFS client needs is implemented: building CALL
messages with AUTH_NULL or AUTH_UNIX credentials, parsing REPLY messages and
a blocking client that retries over a connected UDP socket. Replies come from
the network and are untrusted: parsing is bounds-checked and raises
:class:`XdrError` or :class:`RpcProtocolError` instead of misbehaving.

All values are big-endian and padded to multiples of four bytes (XDR).
"""

from __future__ import annotations

import secrets
import socket
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final, Protocol

RPC_VERSION: Final = 2
MSG_CALL: Final = 0
MSG_REPLY: Final = 1

AUTH_NULL: Final = 0
AUTH_UNIX: Final = 1

_REPLY_ACCEPTED: Final = 0
_REPLY_DENIED: Final = 1

ACCEPT_SUCCESS: Final = 0
_REJECT_RPC_MISMATCH: Final = 0

MAX_AUTH_BODY: Final = 400
"""Maximum size of a credential or verifier body (RFC 5531)."""

RECEIVE_BUFFER_SIZE: Final = 16384
"""Larger datagrams are truncated; NFS replies to 8 KiB reads are smaller."""

DEFAULT_TIMEOUT: Final = 2.0
DEFAULT_ATTEMPTS: Final = 3


# --- XDR ----------------------------------------------------------------------


class XdrError(ValueError):
    """Raised when XDR data is truncated, oversized or cannot be encoded."""


def _padding(length: int) -> int:
    return -length % 4


def pack_u32(value: int) -> bytes:
    """Encode an unsigned 32-bit integer."""
    if not 0 <= value <= 0xFFFFFFFF:
        raise XdrError(f"value {value} does not fit into an unsigned 32-bit integer")
    return struct.pack(">I", value)


def pack_fixed_opaque(data: bytes, size: int) -> bytes:
    """Encode opaque data of a fixed, known size (no length prefix)."""
    if len(data) != size:
        raise XdrError(f"expected {size} bytes, got {len(data)}")
    return data + bytes(_padding(size))


def pack_opaque(data: bytes) -> bytes:
    """Encode variable-length opaque data (also used for XDR strings)."""
    return pack_u32(len(data)) + data + bytes(_padding(len(data)))


class XdrReader:
    """Bounds-checked sequential reader over XDR data."""

    def __init__(self, data: bytes) -> None:
        """Start reading at the beginning of ``data``."""
        self._data = data
        self._position = 0

    @property
    def remaining(self) -> int:
        """Number of bytes not consumed yet."""
        return len(self._data) - self._position

    def _take(self, size: int) -> bytes:
        if size < 0 or size > self.remaining:
            raise XdrError(f"need {size} bytes, only {self.remaining} left")
        chunk = self._data[self._position : self._position + size]
        self._position += size
        return chunk

    def u32(self) -> int:
        """Read an unsigned 32-bit integer."""
        result: int = struct.unpack(">I", self._take(4))[0]
        return result

    def fixed_opaque(self, size: int) -> bytes:
        """Read opaque data of a fixed size and skip its padding."""
        data = self._take(size)
        self._take(_padding(size))
        return data

    def opaque(self, max_length: int) -> bytes:
        """Read variable-length opaque data of at most ``max_length`` bytes."""
        length = self.u32()
        if length > max_length:
            raise XdrError(f"opaque length {length} exceeds limit {max_length}")
        return self.fixed_opaque(length)


# --- Errors -------------------------------------------------------------------


class RpcError(Exception):
    """Base class for all RPC failures."""


class RpcTimeoutError(RpcError):
    """No matching reply arrived within all attempts."""


class RpcTransportError(RpcError):
    """The socket failed (for example the port is closed on the peer)."""


class RpcProtocolError(RpcError):
    """A reply with the expected XID is malformed."""


class RpcDeniedError(RpcError):
    """The server rejected the call (RPC version mismatch or authentication)."""


class RpcAcceptError(RpcError):
    """The server accepted the call but did not execute it successfully."""

    def __init__(self, status: int) -> None:
        """Remember the accept status reported by the server."""
        super().__init__(f"RPC call not executed, accept status {status}")
        self.status = status


# --- Credentials --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Credentials:
    """An RPC credential: flavor and opaque body."""

    flavor: int
    body: bytes = b""


AUTH_NULL_CREDENTIALS: Final = Credentials(AUTH_NULL)

AUTH_UNIX_MACHINE_NAME: Final = b"track-id-printer"
"""Machine name in the AUTH_UNIX credentials; players were seen to work with a non-empty one."""

AUTH_UNIX_CREDENTIALS: Final = Credentials(
    AUTH_UNIX,
    # Stamp 0, machine name (padded to a multiple of four bytes by XDR), uid 0,
    # gid 0, no supplementary groups.
    pack_u32(0) + pack_opaque(AUTH_UNIX_MACHINE_NAME) + pack_u32(0) + pack_u32(0) + pack_u32(0),
)
"""Credentials players accept for NFS and MOUNT."""


# --- Messages -----------------------------------------------------------------


def build_call(
    xid: int,
    program: int,
    version: int,
    procedure: int,
    args: bytes = b"",
    credentials: Credentials = AUTH_NULL_CREDENTIALS,
) -> bytes:
    """Build one CALL message; ``args`` must already be XDR encoded."""
    if len(credentials.body) > MAX_AUTH_BODY:
        raise XdrError("credential body too large")
    return (
        pack_u32(xid)
        + pack_u32(MSG_CALL)
        + pack_u32(RPC_VERSION)
        + pack_u32(program)
        + pack_u32(version)
        + pack_u32(procedure)
        + pack_u32(credentials.flavor)
        + pack_opaque(credentials.body)
        + pack_u32(AUTH_NULL)  # verifier
        + pack_opaque(b"")
        + args
    )


def reply_xid(data: bytes) -> int | None:
    """Return the XID of a REPLY message, or ``None`` if ``data`` is none."""
    if len(data) < 8:
        return None
    xid, message_type = struct.unpack_from(">II", data)
    if message_type != MSG_REPLY:
        return None
    return int(xid)


@dataclass(frozen=True, slots=True)
class RpcReply:
    """A successfully accepted reply."""

    xid: int
    results: bytes
    """Procedure results, still XDR encoded."""


def parse_reply(data: bytes) -> RpcReply:
    """Parse a REPLY message.

    Raises :class:`RpcDeniedError`, :class:`RpcAcceptError` or
    :class:`RpcProtocolError` if the call was not executed or the message is
    malformed.
    """
    reader = XdrReader(data)
    try:
        xid = reader.u32()
        if reader.u32() != MSG_REPLY:
            raise RpcProtocolError("message is not a reply")
        reply_status = reader.u32()
        if reply_status == _REPLY_DENIED:
            reject_status = reader.u32()
            if reject_status == _REJECT_RPC_MISMATCH:
                raise RpcDeniedError("RPC version mismatch")
            raise RpcDeniedError(f"authentication error {reader.u32()}")
        if reply_status != _REPLY_ACCEPTED:
            raise RpcProtocolError(f"unknown reply status {reply_status}")
        reader.u32()  # verifier flavor
        reader.opaque(MAX_AUTH_BODY)
        accept_status = reader.u32()
        if accept_status != ACCEPT_SUCCESS:
            raise RpcAcceptError(accept_status)
        return RpcReply(xid, data[len(data) - reader.remaining :])
    except XdrError as error:
        raise RpcProtocolError(f"malformed reply: {error}") from error


# --- Transport ----------------------------------------------------------------


class Connection(Protocol):
    """A datagram channel to one peer; injectable for tests."""

    def send(self, data: bytes) -> None:
        """Send one datagram."""

    def receive(self, timeout: float) -> bytes | None:
        """Wait up to ``timeout`` seconds for a datagram; ``None`` on timeout."""

    def close(self) -> None:
        """Release the channel."""


TransportFactory = Callable[[str, int], Connection]


class UdpConnection:
    """Connected UDP socket: the kernel drops datagrams from other peers."""

    def __init__(self, host: str, port: int) -> None:
        """Open a socket connected to ``host:port``."""
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.connect((host, port))
        except OSError as error:
            self._socket.close()
            raise RpcTransportError(f"cannot reach {host}:{port}: {error}") from error

    def send(self, data: bytes) -> None:
        """Send one datagram."""
        try:
            self._socket.send(data)
        except OSError as error:
            raise RpcTransportError(f"send failed: {error}") from error

    def receive(self, timeout: float) -> bytes | None:
        """Wait up to ``timeout`` seconds for a datagram; ``None`` on timeout."""
        self._socket.settimeout(max(timeout, 0.001))
        try:
            return self._socket.recv(RECEIVE_BUFFER_SIZE)
        except TimeoutError:
            return None
        except OSError as error:
            raise RpcTransportError(f"receive failed: {error}") from error

    def close(self) -> None:
        """Close the socket."""
        self._socket.close()


def _random_xid() -> int:
    return secrets.randbits(32)


@dataclass(frozen=True, slots=True)
class RpcOptions:
    """Timing and injection points of :class:`RpcClient`."""

    timeout: float = DEFAULT_TIMEOUT
    """Seconds to wait for a reply per attempt."""
    attempts: int = DEFAULT_ATTEMPTS
    transport: TransportFactory = UdpConnection
    xid_source: Callable[[], int] = field(default=_random_xid)
    clock: Callable[[], float] = field(default=time.monotonic)

    def __post_init__(self) -> None:
        """Reject values that would make the client hang or never send."""
        if self.timeout <= 0:
            raise ValueError("timeout must be positive")
        if self.attempts < 1:
            raise ValueError("attempts must be at least 1")


class RpcClient:
    """Blocking RPC client for one server address."""

    def __init__(self, host: str, port: int, options: RpcOptions | None = None) -> None:
        """Create a client; no socket is opened before the first call."""
        self._host = host
        self._port = port
        self._options = options or RpcOptions()

    def call(
        self,
        program: int,
        version: int,
        procedure: int,
        args: bytes = b"",
        *,
        credentials: Credentials = AUTH_NULL_CREDENTIALS,
        options: RpcOptions | None = None,
        before_send: Callable[[], None] | None = None,
    ) -> bytes:
        """Call a remote procedure and return its XDR-encoded results.

        Every attempt uses a fresh XID. Datagrams with another XID, or that
        are no replies at all, are ignored. Raises :class:`RpcTimeoutError`
        if no reply arrives in any attempt.

        ``before_send`` is called right before every attempt is sent,
        retries included. It may block (to rate limit or pause) or raise to
        stop the call; nothing is sent then.
        """
        opts = options or self._options
        connection = opts.transport(self._host, self._port)
        try:
            previous_xid: int | None = None
            for _ in range(opts.attempts):
                xid = opts.xid_source()
                while xid == previous_xid:
                    xid = opts.xid_source()
                previous_xid = xid
                if before_send is not None:
                    before_send()
                connection.send(build_call(xid, program, version, procedure, args, credentials))
                deadline = opts.clock() + opts.timeout
                while (remaining := deadline - opts.clock()) > 0:
                    datagram = connection.receive(remaining)
                    if datagram is None:
                        break
                    if reply_xid(datagram) != xid:
                        continue
                    return parse_reply(datagram).results
            raise RpcTimeoutError(
                f"no reply from {self._host}:{self._port} after {opts.attempts} attempts"
            )
        finally:
            connection.close()
