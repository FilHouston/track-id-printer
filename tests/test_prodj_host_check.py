# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the plausibility check of player addresses used as NFS targets."""

from __future__ import annotations

import ipaddress
import logging

import pytest

from track_id_printer.prodj.host_check import WARNING_INTERVAL_S, PlayerHostCheck
from track_id_printer.prodj.packets import KeepAlive

OWN = ipaddress.IPv4Interface("169.254.10.1/16")


def keep_alive(ip: str, sender: str | None = None, number: int = 2) -> KeepAlive:
    return KeepAlive(
        device_number=number,
        name="TEST-PLAYER",
        mac="02:00:00:00:00:02",
        ip=ipaddress.IPv4Address(ip),
        sender=ipaddress.IPv4Address(sender or ip),
    )


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def make_check(
    addresses: tuple[ipaddress.IPv4Interface, ...] = (OWN,), clock: Clock | None = None
) -> PlayerHostCheck:
    return PlayerHostCheck("eth0", read_addresses=lambda _: addresses, clock=clock or Clock())


def test_player_on_the_network_is_accepted() -> None:
    assert make_check()(keep_alive("169.254.20.2"))


def test_second_address_network_is_accepted() -> None:
    check = make_check((OWN, ipaddress.IPv4Interface("192.168.50.1/24")))
    assert check(keep_alive("192.168.50.7"))


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",  # loopback
        "224.0.0.251",  # multicast
        "255.255.255.255",  # broadcast
        "0.0.0.0",  # unspecified  # noqa: S104
        "169.254.10.1",  # the device itself
        "169.254.255.255",  # broadcast of the network
        "169.254.0.0",  # network address
        "8.8.8.8",  # internet
        "192.168.4.20",  # another network (for example Wi-Fi)
    ],
)
def test_implausible_addresses_are_rejected(ip: str) -> None:
    assert not make_check()(keep_alive(ip))


def test_payload_address_must_equal_the_sender() -> None:
    assert not make_check()(keep_alive("169.254.20.2", sender="169.254.20.3"))


def test_unknown_sender_is_rejected() -> None:
    packet = KeepAlive(2, "X", "02:00:00:00:00:02", ipaddress.IPv4Address("169.254.20.2"))
    assert not make_check()(packet)


def test_no_address_on_the_interface_rejects() -> None:
    assert not make_check(())(keep_alive("169.254.20.2"))


def test_addresses_are_cached_and_refreshed() -> None:
    clock = Clock()
    reads: list[int] = []

    def read(_: str) -> tuple[ipaddress.IPv4Interface, ...]:
        reads.append(1)
        return (OWN,)

    check = PlayerHostCheck("eth0", read_addresses=read, clock=clock)
    check(keep_alive("169.254.20.2"))
    check(keep_alive("169.254.20.2"))
    assert len(reads) == 1
    clock.now += 60
    check(keep_alive("169.254.20.2"))
    assert len(reads) == 2


def test_warning_is_rate_limited(caplog: pytest.LogCaptureFixture) -> None:
    clock = Clock()
    check = make_check(clock=clock)
    with caplog.at_level(logging.WARNING):
        for _ in range(5):
            check(keep_alive("8.8.8.8"))
        assert len(caplog.records) == 1
        clock.now += WARNING_INTERVAL_S + 1
        check(keep_alive("8.8.8.8"))
        assert len(caplog.records) == 2
        check(keep_alive("8.8.4.4", number=3))  # another device warns on its own
        assert len(caplog.records) == 3
