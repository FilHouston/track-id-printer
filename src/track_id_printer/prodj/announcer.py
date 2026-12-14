# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Announce the device on the Pro DJ Link network with a virtual device number.

Players send their status packets only to devices that have joined the
network; a device that merely listens sees keep-alives but no deck state.
:class:`Announcer` is the only code that sends on the Pro DJ Link ports, and it
sends nothing but the join sequence and keep-alives of
:mod:`track_id_printer.prodj.packets`, as broadcasts to UDP port 50000
(invariants 2 and 3 in docs/architecture.md).

Behaviour:

1. Wait until the Ethernet interface has an address in the network of at least
   one device heard within the last 10 seconds, and its MAC address is known.
2. Watch the network for 5 seconds and collect the device numbers in use.
3. Take the preferred number (7) if it is free, otherwise the lowest free one in
   7-15; after a collision a random free one, so that two such devices that
   started together do not keep picking the same number. If all are taken,
   stay silent and check again every 1.5 seconds.
4. Send the twelve packets of the join sequence, 300 ms apart.
5. Send one keep-alive every 1.5 seconds.

A keep-alive of another device with our number makes the announcer go silent
at once and start over at step 2. Our own keep-alives, which come back to the
listener, are recognised by the MAC address and dropped. The address is
checked every 10 seconds; only a second failed check in a row changes it
(hysteresis), and a change also starts over. A failed send or socket closes the
socket and waits 5 seconds before anything is tried again. Whatever the state,
two datagrams are never sent less than 250 ms apart.

The state machine runs in :meth:`Announcer.step`, which tests call directly
with an injected clock, socket factory and interface readers; :meth:`start`
runs it on the ``prodj-announcer`` thread.
"""

from __future__ import annotations

import contextlib
import enum
import ipaddress
import logging
import random
import re
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from track_id_printer.prodj.packets import (
    KEEP_ALIVE_PORT,
    VIRTUAL_DEVICE_NUMBERS,
    KeepAlive,
    Packet,
    build_join_sequence,
    build_keep_alive,
)

_LOGGER = logging.getLogger(__name__)

DEVICE_NAME: Final = "TrackID Printer"
"""The name in every packet the device sends (at most 20 ASCII characters)."""

PREFERRED_DEVICE_NUMBER: Final = 7

BROADCAST_ADDRESS: Final = "255.255.255.255"

OBSERVE_S: Final = 5.0
"""Watch the network this long before claiming a number."""

CLAIM_INTERVAL_S: Final = 0.3
"""Spacing of the packets of the join sequence."""

KEEP_ALIVE_INTERVAL_S: Final = 1.5

SILENT_RECHECK_S: Final = 1.5
"""With every number in use, check this often whether one became free."""

DEVICE_FRESH_S: Final = 10.0
"""A device counts as present (its number as taken) this long after its last keep-alive."""

ADDRESS_RECHECK_S: Final = 10.0
"""How often a held address is checked."""

ADDRESS_WAIT_S: Final = 2.0
"""How often the interface is checked while there is no usable address."""

ERROR_RETRY_S: Final = 5.0
"""Pause after a failed send or socket before anything is tried again."""

MIN_SEND_SPACING_S: Final = 0.25
"""Hard floor between two datagrams, independent of the state machine."""

_MIN_WAIT_S: Final = 0.05
_MAX_WAIT_S: Final = 0.2
"""The thread wakes at least this often (cheap; keeps it responsive to the clock)."""

_INTERFACE_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,14}")
_INET: Final = re.compile(r"\binet (\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})\b")
_MAC: Final = re.compile(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}")


class AnnounceState(enum.Enum):
    """What the announcer is doing."""

    WAITING = "waiting"
    """No usable address on the interface yet (or no device heard in its network)."""
    OBSERVING = "observing"
    """Watching which device numbers are in use before claiming one."""
    CLAIMING = "claiming"
    """Sending the join sequence for a number."""
    ANNOUNCING = "announcing"
    """Holding a number and sending keep-alives."""
    SILENT = "silent"
    """Every number in the virtual range is in use; nothing is sent."""
    ERROR = "error"
    """A send or the socket failed; waiting before the next attempt."""


@dataclass(frozen=True, slots=True)
class AnnouncerSnapshot:
    """The announcer's state for the status page."""

    state: AnnounceState
    device_number: int | None
    """The number being claimed or held, otherwise ``None``."""
    address: ipaddress.IPv4Address | None
    """The address the device announces, once one is chosen."""
    collisions: int
    """How often another device used our number since the start."""
    last_collision_number: int | None
    last_error: str | None


class BroadcastSocket(Protocol):
    """The part of a UDP socket the announcer uses."""

    def sendto(self, data: bytes, address: tuple[str, int], /) -> int:
        """Send one datagram."""
        ...

    def close(self) -> None:
        """Release the socket."""
        ...


SocketFactory = Callable[[str, ipaddress.IPv4Address], BroadcastSocket]
"""Opens a broadcast socket bound to the interface and the local address."""

AddressReader = Callable[[str], Sequence[ipaddress.IPv4Interface]]
"""Returns the IPv4 addresses (with prefix) of an interface; empty if unknown."""

MacReader = Callable[[str], bytes]
"""Returns the six bytes of an interface's MAC address; raises OSError or ValueError."""


def check_interface_name(name: str) -> str:
    """Return ``name`` if it is a plain interface name, otherwise raise :class:`ValueError`."""
    if not _INTERFACE_NAME.fullmatch(name):
        raise ValueError(f"invalid interface name: {name!r}")
    return name


def parse_ip_addresses(text: str) -> tuple[ipaddress.IPv4Interface, ...]:
    """Return the IPv4 addresses in the output of ``ip -4 -o addr show``."""
    found: list[ipaddress.IPv4Interface] = []
    for match in _INET.finditer(text):
        try:
            found.append(ipaddress.IPv4Interface(match.group(1)))
        except ValueError:
            continue
    return tuple(found)


def read_interface_addresses(interface: str) -> tuple[ipaddress.IPv4Interface, ...]:
    """Return the IPv4 addresses of ``interface`` (all of them, not only the primary one).

    Uses ``ip -4 -o addr show dev``; any failure gives an empty tuple.
    """
    try:
        completed = subprocess.run(  # noqa: S603  # list arguments, no shell
            ["ip", "-4", "-o", "addr", "show", "dev", check_interface_name(interface)],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=2.0,
            check=True,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return ()
    return parse_ip_addresses(completed.stdout)


def parse_mac(text: str) -> bytes:
    """Return the six bytes of a MAC address written as ``aa:bb:cc:dd:ee:ff``."""
    text = text.strip()
    if not _MAC.fullmatch(text):
        raise ValueError(f"not a MAC address: {text!r}")
    return bytes(int(part, 16) for part in text.split(":"))


def read_interface_mac(interface: str) -> bytes:
    """Return the MAC address of ``interface`` from sysfs."""
    path = Path("/sys/class/net") / check_interface_name(interface) / "address"
    return parse_mac(path.read_text(encoding="ascii"))


def open_broadcast_socket(interface: str, address: ipaddress.IPv4Address) -> socket.socket:
    """Open a non-blocking UDP socket for broadcasts that leave through ``interface``.

    The socket is bound to ``address`` (an address of the interface): without
    that the kernel sends a broadcast to 255.255.255.255 along the default
    route, which on the device can be Wi-Fi, and the players never see the
    device. It is also bound to the interface (``SO_BINDTODEVICE``, needs
    ``CAP_NET_RAW``) where possible. Raises :class:`OSError` if the address
    cannot be bound; the announcer then sends nothing rather than unbound.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        option = getattr(socket, "SO_BINDTODEVICE", None)
        if option is not None:
            try:
                sock.setsockopt(socket.SOL_SOCKET, option, interface.encode())
            except OSError as error:
                _LOGGER.debug("cannot bind the announcer to %s (%s)", interface, error)
        sock.bind((str(address), 0))
        sock.setblocking(False)
    except BaseException:
        sock.close()
        raise
    return sock


def _format_mac(mac: bytes) -> str:
    return ":".join(f"{byte:02x}" for byte in mac)


@dataclass(frozen=True, slots=True)
class _Seen:
    """The last keep-alive of another device."""

    ip: ipaddress.IPv4Address
    at: float


class Announcer:
    """Joins the Pro DJ Link network with a virtual device number; see the module docstring.

    :meth:`observe` is called from the listener thread for every packet,
    :meth:`step` from the announcer thread, :meth:`snapshot` from anywhere.
    """

    def __init__(
        self,
        interface: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        socket_factory: SocketFactory = open_broadcast_socket,
        read_addresses: AddressReader = read_interface_addresses,
        read_mac: MacReader = read_interface_mac,
        rng: random.Random | None = None,
        preferred_number: int = PREFERRED_DEVICE_NUMBER,
        name: str = DEVICE_NAME,
    ) -> None:
        """Create an announcer for ``interface``; nothing is sent before :meth:`step`."""
        if preferred_number not in VIRTUAL_DEVICE_NUMBERS:
            raise ValueError(f"preferred device number {preferred_number} is not virtual")
        self._interface = check_interface_name(interface)
        self._clock = clock
        self._socket_factory = socket_factory
        self._read_addresses = read_addresses
        self._read_mac = read_mac
        self._rng = rng or random.Random()  # noqa: S311  # only spreads number choices
        self._preferred = preferred_number
        self._name = name
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._state = AnnounceState.WAITING
        self._seen: dict[int, _Seen] = {}
        self._mac: bytes | None = None
        self._mac_text: str | None = None
        self._address: ipaddress.IPv4Address | None = None
        self._invalid_checks = 0
        self._next_address_check = float("-inf")
        self._socket: BroadcastSocket | None = None
        self._number: int | None = None
        self._pending: tuple[bytes, ...] = ()
        self._due = 0.0
        """When the current state wants to act next."""
        self._last_send: float | None = None
        self._randomise = False
        self._collisions = 0
        self._last_collision_number: int | None = None
        self._last_error: str | None = None
        self._waiting_logged = False
        self._no_address_logged = False

    # --- input -------------------------------------------------------------------------

    def observe(self, packet: Packet, now: float) -> bool:
        """Feed a received packet; return ``True`` if it is our own keep-alive (drop it).

        A keep-alive of another device with the number we claim or hold makes
        the announcer silent at once.
        """
        if not isinstance(packet, KeepAlive):
            return False
        with self._lock:
            if self._mac_text is not None and packet.mac == self._mac_text:
                return True
            self._seen[packet.device_number] = _Seen(packet.ip, now)
            if (
                self._state in (AnnounceState.CLAIMING, AnnounceState.ANNOUNCING)
                and packet.device_number == self._number
            ):
                self._collide(packet, now)
            return False

    # --- the state machine -------------------------------------------------------------

    def step(self) -> float:
        """Do what is due now; return the seconds until the next step is needed."""
        now = self._clock()
        with self._lock:
            check_due = now >= self._next_address_check and self._state is not AnnounceState.ERROR
        if check_due:
            # Reading the interface may take a moment (a subprocess); never under the lock.
            addresses = self._read_addresses(self._interface)
            try:
                mac: bytes | None = self._read_mac(self._interface)
            except (OSError, ValueError) as error:
                _LOGGER.debug("cannot read the MAC address of %s: %s", self._interface, error)
                mac = None
            with self._lock:
                self._apply_interface(tuple(addresses), mac, now)
        with self._lock:
            wait = self._advance(now)
            if self._state is not AnnounceState.ERROR:
                wait = min(wait, self._next_address_check - now)
            return max(0.0, wait)

    def _advance(self, now: float) -> float:
        if self._state is AnnounceState.ERROR:
            if now < self._due:
                return self._due - now
            self._state = AnnounceState.WAITING
            self._next_address_check = now  # look at the interface again first
            return 0.0
        if self._address is None or self._mac is None:
            self._state = AnnounceState.WAITING
            return self._next_address_check - now
        if self._state is AnnounceState.WAITING:
            self._state = AnnounceState.OBSERVING
            self._due = now + OBSERVE_S
            _LOGGER.info("watching the DJ network from %s before taking a number", self._address)
        if self._state in (AnnounceState.OBSERVING, AnnounceState.SILENT):
            if now < self._due:
                return self._due - now
            if not self._begin_claim(now):
                return max(0.0, self._due - now)
        if self._state is AnnounceState.CLAIMING:
            return self._continue_claim(now)
        return self._keep_alive(now)

    def _begin_claim(self, now: float) -> bool:
        """Pick a number and prepare the join sequence; ``False`` if nothing is to be sent."""
        assert self._address is not None and self._mac is not None  # noqa: S101
        number = self._choose_number(now)
        if number is None:
            if self._state is not AnnounceState.SILENT:
                _LOGGER.warning(
                    "every device number from %d to %d is in use; staying silent",
                    VIRTUAL_DEVICE_NUMBERS.start,
                    VIRTUAL_DEVICE_NUMBERS.stop - 1,
                )
            self._state = AnnounceState.SILENT
            self._due = now + SILENT_RECHECK_S
            return False
        if self._socket is None:
            try:
                self._socket = self._socket_factory(self._interface, self._address)
            except OSError as error:
                self._fail(f"cannot open the socket: {error}", now)
                return False
        self._number = number
        self._pending = build_join_sequence(number, self._name, self._mac, self._address)
        self._state = AnnounceState.CLAIMING
        self._due = now
        return True

    def _continue_claim(self, now: float) -> float:
        if now < self._due:
            return self._due - now
        if self._pending:
            if not self._send(self._pending[0], now):
                return max(0.0, self._due - now)
            self._pending = self._pending[1:]
            self._due = now + CLAIM_INTERVAL_S
            return CLAIM_INTERVAL_S
        self._state = AnnounceState.ANNOUNCING
        self._due = now
        _LOGGER.info(
            "taking part in the DJ network as device %d from %s on %s",
            self._number,
            self._address,
            self._interface,
        )
        return self._keep_alive(now)

    def _keep_alive(self, now: float) -> float:
        if now < self._due:
            return self._due - now
        assert self._number is not None and self._mac is not None  # noqa: S101
        assert self._address is not None  # noqa: S101
        packet = build_keep_alive(self._number, self._name, self._mac, self._address)
        if not self._send(packet, now):
            return max(0.0, self._due - now)
        self._due = now + KEEP_ALIVE_INTERVAL_S
        return KEEP_ALIVE_INTERVAL_S

    def _send(self, packet: bytes, now: float) -> bool:
        """Send one datagram (the only place that sends); return whether it went out."""
        if self._last_send is not None and now - self._last_send < MIN_SEND_SPACING_S:
            self._due = self._last_send + MIN_SEND_SPACING_S
            return False
        assert self._socket is not None  # noqa: S101
        try:
            self._socket.sendto(packet, (BROADCAST_ADDRESS, KEEP_ALIVE_PORT))
        except OSError as error:
            self._fail(f"sending failed: {error}", now)
            return False
        self._last_send = now
        if self._last_error is not None:
            _LOGGER.info("sending works again")
            self._last_error = None
        return True

    def _choose_number(self, now: float) -> int | None:
        taken = {number for number, seen in self._seen.items() if now - seen.at <= DEVICE_FRESH_S}
        free = [number for number in VIRTUAL_DEVICE_NUMBERS if number not in taken]
        if not free:
            return None
        if self._randomise:
            return self._rng.choice(free)
        return self._preferred if self._preferred in free else free[0]

    def _collide(self, packet: KeepAlive, now: float) -> None:
        _LOGGER.warning(
            "device %s (%s) uses our number %d; going silent and choosing again",
            packet.name or "unnamed",
            packet.ip,
            packet.device_number,
        )
        self._collisions += 1
        self._last_collision_number = packet.device_number
        self._randomise = True
        self._number = None
        self._pending = ()
        self._state = AnnounceState.OBSERVING
        self._due = now + OBSERVE_S

    def _fail(self, message: str, now: float) -> None:
        if self._last_error is None:
            _LOGGER.warning("announcer: %s; trying again in %.0f s", message, ERROR_RETRY_S)
        self._last_error = message
        self._close_socket()
        self._number = None
        self._pending = ()
        self._address = None
        self._invalid_checks = 0
        self._state = AnnounceState.ERROR
        self._due = now + ERROR_RETRY_S

    def _apply_interface(
        self,
        addresses: tuple[ipaddress.IPv4Interface, ...],
        mac: bytes | None,
        now: float,
    ) -> None:
        """Keep, change or drop the announced address (with hysteresis)."""
        if mac is not None and mac != self._mac:
            if self._mac is not None:
                self._forget(now)
            self._mac, self._mac_text = mac, _format_mac(mac)
        if not addresses:
            if not self._no_address_logged:
                _LOGGER.warning(
                    "%s has no IPv4 address; not announcing until it has one", self._interface
                )
                self._no_address_logged = True
        elif self._no_address_logged:
            _LOGGER.info(
                "%s has IPv4 address %s", self._interface, ", ".join(str(a) for a in addresses)
            )
            self._no_address_logged = False
        fresh = [seen.ip for seen in self._seen.values() if now - seen.at <= DEVICE_FRESH_S]
        counts: dict[ipaddress.IPv4Address, int] = {}
        for entry in addresses:
            count = sum(1 for ip in fresh if ip in entry.network)
            if count:
                counts[entry.ip] = count
        current = self._address
        if mac is None:
            counts = {}
        if current is not None:
            self._next_address_check = now + ADDRESS_RECHECK_S
            if current in counts:
                self._invalid_checks = 0
                return
            self._invalid_checks += 1
            if self._invalid_checks < 2:
                return
            self._invalid_checks = 0
        best = max(counts, key=lambda ip: (counts[ip], ip.is_link_local, int(ip)), default=None)
        self._next_address_check = now + (ADDRESS_RECHECK_S if best else ADDRESS_WAIT_S)
        if best is None and fresh and mac is not None and not self._waiting_logged:
            _LOGGER.warning(
                "devices are heard on the DJ network, but %s has no address in their network; "
                "not announcing",
                self._interface,
            )
        self._waiting_logged = best is None and bool(fresh)
        if best == current:
            return
        if current is not None:
            _LOGGER.info("the DJ network address changed from %s to %s", current, best)
            self._forget(now)
        self._address = best

    def _forget(self, now: float) -> None:
        """Stop sending and start over (a new address or MAC)."""
        self._close_socket()
        self._address = None
        self._number = None
        self._pending = ()
        if self._state is not AnnounceState.ERROR:
            self._state = AnnounceState.WAITING
        self._due = now

    def _close_socket(self) -> None:
        sock, self._socket = self._socket, None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()

    # --- output ------------------------------------------------------------------------

    def snapshot(self) -> AnnouncerSnapshot:
        """Return the current state (any thread)."""
        with self._lock:
            holds = self._state in (AnnounceState.CLAIMING, AnnounceState.ANNOUNCING)
            return AnnouncerSnapshot(
                state=self._state,
                device_number=self._number if holds else None,
                address=self._address,
                collisions=self._collisions,
                last_collision_number=self._last_collision_number,
                last_error=self._last_error,
            )

    # --- thread ------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        """Whether the announcer thread is running."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Run :meth:`step` on the ``prodj-announcer`` thread until :meth:`stop`."""
        if self._thread is not None:
            raise RuntimeError("the announcer is already started")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="prodj-announcer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and close the socket; safe to call more than once."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5.0)
        with self._lock:
            self._close_socket()

    def _run(self) -> None:
        last_failure: str | None = None
        while not self._stop.is_set():
            try:
                wait = self.step()
            except Exception as error:  # A bug must not end announcing for good.
                failure = f"{type(error).__name__}: {error}"
                if failure != last_failure:  # each distinct error once, no journal flood
                    _LOGGER.exception("announcer step failed")
                last_failure = failure
                self._stop.wait(ERROR_RETRY_S)
                continue
            last_failure = None
            self._stop.wait(min(max(wait, _MIN_WAIT_S), _MAX_WAIT_S))
