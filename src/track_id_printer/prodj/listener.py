# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Receive-only UDP listener for the Pro DJ Link ports.

:class:`ProDjListener` binds the keep-alive port (50000) and the status port
(50002), parses every datagram with :mod:`track_id_printer.prodj.packets` and
hands the packet together with a monotonic timestamp to a callback.

The listener never sends (invariant 3; the only sender on the Pro DJ Link
ports is :mod:`track_id_printer.prodj.announcer`). This is enforced by
construction: the raw sockets are wrapped in :class:`ReceiveOnlySocket`, which
has no way to send, and nothing in the public API returns a raw socket. The
listener thread is the only code that reads from them.

Binding: with an interface name and root privileges the sockets are bound to
that interface with ``SO_BINDTODEVICE`` so that nothing from Wi-Fi or other
interfaces is received. Without root the sockets bind to all addresses. In
both cases ``SO_REUSEADDR`` is set, so other listeners on the same host (for
example a development tool) can coexist.
"""

from __future__ import annotations

import ipaddress
import logging
import selectors
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Final

from track_id_printer.prodj.packets import (
    KEEP_ALIVE_PORT,
    MAX_DATAGRAM_SIZE,
    STATUS_PORT,
    KeepAlive,
    Packet,
    parse_packet,
)

_LOGGER = logging.getLogger(__name__)

_POLL_INTERVAL_S: Final = 0.2
"""How often the listener thread checks whether it has to stop."""

_RECEIVE_BUFFER_SIZE: Final = MAX_DATAGRAM_SIZE + 1
"""One byte more than the largest packet, so oversize datagrams are recognisable."""

PacketCallback = Callable[[Packet, float], None]
"""Receives a parsed packet and the monotonic time of its arrival in seconds."""


@dataclass(frozen=True, slots=True)
class ListenerPorts:
    """UDP ports to bind; ``0`` lets the system choose (tests)."""

    keep_alive: int = KEEP_ALIVE_PORT
    status: int = STATUS_PORT


class ReceiveOnlySocket:
    """A bound UDP socket that can only receive.

    There is deliberately no send method and no access to the wrapped socket.
    """

    def __init__(self, sock: socket.socket) -> None:
        """Wrap ``sock``; the wrapper takes over closing it."""
        self._sock = sock
        self._sock.setblocking(False)

    @property
    def port(self) -> int:
        """The local port the socket is bound to."""
        return int(self._sock.getsockname()[1])

    def register(self, selector: selectors.BaseSelector, data: object) -> None:
        """Register the socket for read readiness with ``selector``."""
        selector.register(self._sock, selectors.EVENT_READ, data)

    def unregister(self, selector: selectors.BaseSelector) -> None:
        """Remove the socket from ``selector``."""
        selector.unregister(self._sock)

    def receive(self) -> tuple[bytes, ipaddress.IPv4Address | None] | None:
        """Return the next datagram with its sender, or ``None`` if none is waiting."""
        try:
            data, address = self._sock.recvfrom(_RECEIVE_BUFFER_SIZE)
        except (BlockingIOError, InterruptedError):
            return None
        try:
            sender: ipaddress.IPv4Address | None = ipaddress.IPv4Address(address[0])
        except ValueError:
            sender = None
        return data, sender

    def close(self) -> None:
        """Close the socket."""
        self._sock.close()


def open_receive_only(
    port: int,
    *,
    interface: str | None = None,
    bind_address: str = "0.0.0.0",  # noqa: S104  # receive only; Ethernet is selected by interface
) -> ReceiveOnlySocket:
    """Open a UDP socket on ``port`` that can only receive.

    With ``interface``, the socket is bound to that device (``SO_BINDTODEVICE``,
    which needs ``CAP_NET_RAW``; the service unit grants only that capability).
    Without the capability the socket listens on all interfaces and a warning is
    logged.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if interface is not None:
            _bind_to_interface(sock, interface)
        sock.bind((bind_address, port))
    except BaseException:
        sock.close()
        raise
    return ReceiveOnlySocket(sock)


def _bind_to_interface(sock: socket.socket, interface: str) -> None:
    option = getattr(socket, "SO_BINDTODEVICE", None)
    if option is None:
        _LOGGER.warning("cannot bind to interface %s on this platform; listening on all", interface)
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, option, interface.encode())
    except OSError as error:
        _LOGGER.warning("cannot bind to interface %s (%s); listening on all", interface, error)


class ProDjListener:
    """Receives Pro DJ Link packets on a background thread; never sends."""

    def __init__(
        self,
        on_packet: PacketCallback,
        *,
        ports: ListenerPorts = ListenerPorts(),
        interface: str | None = None,
        bind_address: str = "0.0.0.0",  # noqa: S104  # see open_receive_only
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a listener; nothing is bound until :meth:`start`.

        ``clock`` supplies the timestamps (monotonic seconds). A callback that
        raises is logged and does not stop the listener.
        """
        self._on_packet = on_packet
        self._ports = ports
        self._interface = interface
        self._bind_address = bind_address
        self._clock = clock
        self._sockets: dict[int, ReceiveOnlySocket] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        """Whether the listener thread is running."""
        return self._thread is not None and self._thread.is_alive()

    @property
    def bound_ports(self) -> ListenerPorts:
        """The ports actually bound (differs from the request when ``0`` was given)."""
        if not self._sockets:
            raise RuntimeError("the listener is not started")
        return ListenerPorts(
            keep_alive=self._sockets[KEEP_ALIVE_PORT].port,
            status=self._sockets[STATUS_PORT].port,
        )

    def start(self) -> None:
        """Bind both sockets and start the thread; raises :class:`OSError` if binding fails."""
        if self._thread is not None:
            raise RuntimeError("the listener is already started")
        try:
            for logical, port in (
                (KEEP_ALIVE_PORT, self._ports.keep_alive),
                (STATUS_PORT, self._ports.status),
            ):
                self._sockets[logical] = open_receive_only(
                    port,
                    interface=self._interface,
                    bind_address=self._bind_address,
                )
        except BaseException:
            self._close_sockets()
            raise
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="prodj-listener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and close the sockets; safe to call more than once."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5.0)
        self._close_sockets()

    def _close_sockets(self) -> None:
        for sock in self._sockets.values():
            sock.close()
        self._sockets = {}

    def _run(self) -> None:
        sockets = dict(self._sockets)
        with selectors.DefaultSelector() as selector:
            for logical, sock in sockets.items():
                sock.register(selector, logical)
            while not self._stop.is_set():
                for key, _ in selector.select(timeout=_POLL_INTERVAL_S):
                    self._drain(sockets[key.data], key.data)

    def _drain(self, sock: ReceiveOnlySocket, logical_port: int) -> None:
        """Read everything that is waiting on one socket."""
        while True:
            try:
                data = sock.receive()
            except OSError as error:
                _LOGGER.warning("receive failed on port %d: %s", logical_port, error)
                return
            if data is None:
                return
            payload, sender = data
            packet = parse_packet(logical_port, payload)
            if packet is None:
                continue
            if isinstance(packet, KeepAlive):
                packet = replace(packet, sender=sender)
            try:
                self._on_packet(packet, self._clock())
            except Exception:
                _LOGGER.exception("packet handler failed")
