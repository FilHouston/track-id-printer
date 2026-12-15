# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decide whether the address in a keep-alive may be used as a player's host.

The device reads ``export.pdb`` from the players over NFS. The address comes
from the payload of a keep-alive packet, which any host on the DJ network can
forge. :class:`PlayerHostCheck` accepts it only if it is plausible: it equals
the datagram's source, it is a unicast IPv4 address on the network of the DJ
interface and it is not one of the device's own addresses. Otherwise the
device would send RPC requests to a Wi-Fi client, to itself or to the internet.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from collections.abc import Callable
from typing import Final

from track_id_printer.prodj.announcer import AddressReader, read_interface_addresses
from track_id_printer.prodj.packets import KeepAlive

_LOGGER = logging.getLogger(__name__)

ADDRESS_CACHE_S: Final = 5.0
"""How long the addresses of the interface are reused (reading them starts a program)."""

WARNING_INTERVAL_S: Final = 60.0
"""Minimum time between two warnings about the same device."""

_BROADCAST: Final = ipaddress.IPv4Address("255.255.255.255")


class PlayerHostCheck:
    """Callable that tells whether a keep-alive's address is a valid NFS target."""

    def __init__(
        self,
        interface: str,
        *,
        read_addresses: AddressReader = read_interface_addresses,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Check against the addresses of ``interface`` as read by ``read_addresses``."""
        self._interface = interface
        self._read_addresses = read_addresses
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[ipaddress.IPv4Interface, ...] = ()
        self._cached_at: float | None = None
        self._warned_at: dict[int, float] = {}

    def __call__(self, packet: KeepAlive) -> bool:
        """Return ``True`` if ``packet.ip`` may be used as the host of the device."""
        reason = self._reject_reason(packet)
        if reason is None:
            return True
        self._warn(packet, reason)
        return False

    def _addresses(self) -> tuple[ipaddress.IPv4Interface, ...]:
        now = self._clock()
        with self._lock:
            fresh = self._cached_at is not None and now - self._cached_at < ADDRESS_CACHE_S
            if fresh and self._cached:
                return self._cached
        addresses = tuple(self._read_addresses(self._interface))
        with self._lock:
            self._cached, self._cached_at = addresses, now
        return addresses

    def _reject_reason(self, packet: KeepAlive) -> str | None:
        ip = packet.ip
        if packet.sender is None:
            return "the sender of the datagram is unknown"
        if ip != packet.sender:
            return f"the address in the packet differs from its sender {packet.sender}"
        if ip.is_multicast or ip.is_loopback or ip.is_unspecified or ip == _BROADCAST:
            return "the address is not a unicast address"
        addresses = self._addresses()
        if not addresses:
            return f"{self._interface} has no address"
        if any(ip == own.ip for own in addresses):
            return "the address is one of the device's own"
        for own in addresses:
            network = own.network
            if ip in network:
                if ip in (network.network_address, network.broadcast_address):
                    return "the address is the network or broadcast address"
                return None
        return f"the address is outside the network of {self._interface}"

    def _warn(self, packet: KeepAlive, reason: str) -> None:
        now = self._clock()
        with self._lock:
            last = self._warned_at.get(packet.device_number)
            if last is not None and now - last < WARNING_INTERVAL_S:
                return
            self._warned_at[packet.device_number] = now
        _LOGGER.warning(
            "ignoring the address %s of device %d for track data: %s",
            packet.ip,
            packet.device_number,
            reason,
        )
