# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the announcer: what it sends, when, and when it stays silent.

Everything runs on a fake clock with a recording socket and fake interface
readers; nothing touches the network except the one test of the real socket
factory, which binds to localhost and sends nothing.
"""

from __future__ import annotations

import ipaddress
import itertools
import logging
import random
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import pytest

from packet_builders import (
    build_keep_alive,
    expected_claim_stage_1,
    expected_claim_stage_2,
    expected_claim_stage_3,
    expected_hello,
    expected_own_keep_alive,
)
from track_id_printer.prodj import announcer as announcer_module
from track_id_printer.prodj.announcer import (
    DEVICE_NAME,
    Announcer,
    AnnounceState,
    open_broadcast_socket,
    parse_ip_addresses,
    parse_mac,
    read_interface_addresses,
    read_interface_mac,
)
from track_id_printer.prodj.packets import (
    ANNOUNCE_PACKET_LENGTHS,
    KEEP_ALIVE_PORT,
    VIRTUAL_DEVICE_NUMBERS,
    AnnouncePacketType,
    KeepAlive,
    parse_keep_alive,
)

OWN_MAC = "02:00:00:00:00:aa"
OWN_IP = "169.254.20.30"
BROADCAST = ("255.255.255.255", 50000)
T0 = 100.0

Sent = tuple[float, bytes, tuple[str, int]]


class FakeClock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


class RecordingSocket:
    def __init__(self, clock: FakeClock, log: list[Sent], fail: list[OSError | None]) -> None:
        self._clock = clock
        self._log = log
        self._fail = fail
        self.closed = False

    def sendto(self, data: bytes, address: tuple[str, int], /) -> int:
        assert not self.closed, "sent on a closed socket"
        error = self._fail[0]
        if error is not None:
            raise error
        self._log.append((self._clock(), bytes(data), address))
        return len(data)

    def close(self) -> None:
        self.closed = True


@dataclass
class Rig:
    """An announcer with fake clock, sockets and interface, plus players that keep talking."""

    clock: FakeClock = field(default_factory=FakeClock)
    addresses: list[ipaddress.IPv4Interface] = field(
        default_factory=lambda: [ipaddress.IPv4Interface(OWN_IP + "/16")]
    )
    mac: bytes | Exception = field(default_factory=lambda: bytes.fromhex(OWN_MAC.replace(":", "")))
    sent: list[Sent] = field(default_factory=list)
    send_error: list[OSError | None] = field(default_factory=lambda: [None])
    open_error: OSError | None = None
    opened: list[tuple[str, ipaddress.IPv4Address]] = field(default_factory=list)
    sockets: list[RecordingSocket] = field(default_factory=list)
    players: dict[int, tuple[str, str]] = field(default_factory=dict)
    """Device number to (IP, MAC) of devices that send keep-alives every 1.5 s."""
    seed: int = 1
    preferred: int = 7
    steps: int = 0
    next_feed: float = T0
    on_send: Callable[[Rig, bytes], None] | None = None
    announcer: Announcer = field(init=False)

    def __post_init__(self) -> None:
        self.announcer = Announcer(
            "eth0",
            clock=self.clock,
            socket_factory=self._open,
            read_addresses=self._read_addresses,
            read_mac=self._read_mac,
            rng=random.Random(self.seed),  # noqa: S311 - not used for security
            preferred_number=self.preferred,
        )

    def _open(self, interface: str, address: ipaddress.IPv4Address) -> RecordingSocket:
        if self.open_error is not None:
            raise self.open_error
        self.opened.append((interface, address))
        sock = RecordingSocket(self.clock, self.sent, self.send_error)
        self.sockets.append(sock)
        return sock

    def _read_addresses(self, interface: str) -> Sequence[ipaddress.IPv4Interface]:
        assert interface == "eth0"
        return list(self.addresses)

    def _read_mac(self, interface: str) -> bytes:
        if isinstance(self.mac, Exception):
            raise self.mac
        return self.mac

    def hear(self, number: int, ip: str, mac: str = "", name: str = "CDJ-TEST") -> bool:
        mac = mac or f"02:00:00:00:01:{number:02x}"
        packet = parse_keep_alive(build_keep_alive(device_number=number, name=name, mac=mac, ip=ip))
        assert packet is not None
        return self.announcer.observe(packet, self.clock.now)

    def step(self) -> float:
        self.steps += 1
        count = len(self.sent)
        wait = self.announcer.step()
        if self.on_send is not None:
            for _, data, _ in self.sent[count:]:
                self.on_send(self, data)
        return wait

    def drive(self, seconds: float) -> None:
        """Run like the thread would, feeding the players' keep-alives every 1.5 s."""
        end = self.clock.now + seconds
        while True:
            while self.clock.now >= self.next_feed:
                for number, (ip, mac) in list(self.players.items()):
                    self.hear(number, ip, mac)
                self.next_feed += 1.5
            wait = self.step()
            if self.clock.now >= end:
                return
            target = min(end, self.clock.now + max(wait, 0.01))
            if self.players:  # wake up for the next keep-alive of the players
                target = min(target, max(self.next_feed, self.clock.now + 0.001))
            self.clock.now = target

    def state(self) -> AnnounceState:
        return self.announcer.snapshot().state

    def packets(self) -> list[bytes]:
        return [data for _, data, _ in self.sent]

    def times(self) -> list[float]:
        return [at - T0 for at, _, _ in self.sent]


def player_rig(**kwargs: object) -> Rig:
    rig = Rig(**kwargs)  # type: ignore[arg-type]
    rig.players.setdefault(1, ("169.254.1.1", "02:00:00:00:01:01"))
    rig.players.setdefault(2, ("169.254.1.2", "02:00:00:00:01:02"))
    return rig


def types_of(packets: list[bytes]) -> list[int]:
    return [data[0x0A] for data in packets]


def number_of(data: bytes) -> int:
    """The device number carried by a sent packet (claim stages 2 and 3, keep-alive)."""
    if data[0x0A] == AnnouncePacketType.CLAIM_STAGE_2:
        return data[0x2E]
    return data[0x24]


# --- waiting -------------------------------------------------------------------------------


def test_nothing_is_sent_while_no_device_is_heard() -> None:
    rig = Rig()
    rig.drive(60.0)
    assert rig.sent == []
    assert rig.opened == []
    assert rig.state() is AnnounceState.WAITING
    # The interface is looked at every 2 s, never in a tight loop.
    assert rig.steps < 60


def test_nothing_is_sent_without_an_address_in_the_players_network(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig = player_rig(addresses=[ipaddress.IPv4Interface("192.168.5.10/24")])
    with caplog.at_level(logging.WARNING):
        rig.drive(60.0)
    assert rig.sent == []
    assert rig.state() is AnnounceState.WAITING
    warnings = [r for r in caplog.records if "no address in their network" in r.getMessage()]
    assert len(warnings) == 1


def test_an_interface_without_ipv4_address_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig = player_rig(addresses=[])
    with caplog.at_level(logging.INFO):
        rig.drive(60.0)
    assert rig.sent == []
    messages = [r.getMessage() for r in caplog.records if "no IPv4 address" in r.getMessage()]
    assert len(messages) == 1


def test_nothing_is_sent_without_a_mac_address() -> None:
    rig = player_rig(mac=OSError("no such device"))
    rig.drive(30.0)
    assert rig.sent == []
    assert rig.state() is AnnounceState.WAITING


# --- observation, claim and keep-alive -----------------------------------------------------


def test_observes_five_seconds_then_claims_then_one_keep_alive_every_1_5_s() -> None:
    rig = player_rig()
    rig.drive(120.0)
    packets, times = rig.packets(), rig.times()
    # 5 s watching, then the twelve packets of the join sequence 300 ms apart.
    assert times[0] == pytest.approx(5.0)
    assert times[:12] == pytest.approx([5.0 + 0.3 * i for i in range(12)])
    expected_join = (
        [expected_hello(DEVICE_NAME)] * 3
        + [expected_claim_stage_1(DEVICE_NAME, OWN_MAC, c) for c in (1, 2, 3)]
        + [expected_claim_stage_2(DEVICE_NAME, OWN_MAC, OWN_IP, 7, c) for c in (1, 2, 3)]
        + [expected_claim_stage_3(DEVICE_NAME, 7, c) for c in (1, 2, 3)]
    )
    assert packets[:12] == expected_join
    # Then exactly one keep-alive every 1.5 s, starting 300 ms after the last claim.
    keep_alive = expected_own_keep_alive(DEVICE_NAME, OWN_MAC, OWN_IP, 7)
    assert all(data == keep_alive for data in packets[12:])
    gaps = [b - a for a, b in itertools.pairwise(times[12:])]
    assert times[12] == pytest.approx(5.0 + 0.3 * 12)
    assert gaps == pytest.approx([1.5] * len(gaps))
    assert len(packets) == 12 + int((120.0 - 8.6) / 1.5) + 1
    # Every datagram is a broadcast to port 50000.
    assert {address for _, _, address in rig.sent} == {BROADCAST}
    assert rig.state() is AnnounceState.ANNOUNCING


def test_the_socket_is_bound_to_the_interface_and_the_chosen_address() -> None:
    rig = player_rig()
    rig.drive(10.0)
    assert rig.opened == [("eth0", ipaddress.IPv4Address(OWN_IP))]


def test_snapshot_reports_number_and_address() -> None:
    rig = player_rig()
    rig.drive(2.0)
    snapshot = rig.announcer.snapshot()
    assert snapshot.state is AnnounceState.OBSERVING
    assert snapshot.device_number is None
    rig.drive(5.0)
    assert rig.announcer.snapshot().state is AnnounceState.CLAIMING
    assert rig.announcer.snapshot().device_number == 7
    rig.drive(10.0)
    snapshot = rig.announcer.snapshot()
    assert snapshot.state is AnnounceState.ANNOUNCING
    assert snapshot.device_number == 7
    assert snapshot.address == ipaddress.IPv4Address(OWN_IP)
    assert snapshot.collisions == 0
    assert snapshot.last_error is None


def test_a_taken_preferred_number_gives_the_lowest_free_one() -> None:
    rig = player_rig()
    rig.players[7] = ("169.254.9.7", "02:00:00:00:09:07")
    rig.players[8] = ("169.254.9.8", "02:00:00:00:09:08")
    rig.drive(20.0)
    assert {number_of(data) for data in rig.packets()[6:]} == {9}


def test_another_preferred_number_is_used_when_free() -> None:
    rig = player_rig(preferred=12)
    rig.drive(20.0)
    assert {number_of(data) for data in rig.packets()[6:]} == {12}


def test_all_numbers_taken_means_silence_until_one_is_free() -> None:
    rig = player_rig()
    for number in VIRTUAL_DEVICE_NUMBERS:
        rig.players[number] = (f"169.254.9.{number}", f"02:00:00:00:09:{number:02x}")
    rig.drive(60.0)
    assert rig.sent == []
    assert rig.state() is AnnounceState.SILENT
    assert rig.steps < 60 / 1.5 * 2 + 10  # a calm re-check, no busy loop
    del rig.players[11]  # it leaves; its number is free 10 s after its last keep-alive
    rig.drive(15.0)
    assert rig.sent
    assert {number_of(data) for data in rig.packets()[6:]} == {11}


def test_numbers_of_devices_gone_for_more_than_10_s_are_free() -> None:
    rig = player_rig()
    rig.hear(7, "169.254.9.7")
    rig.clock.now += 10.5
    rig.drive(10.0)
    assert {number_of(data) for data in rig.packets()[6:]} == {7}


# --- collisions ----------------------------------------------------------------------------


def test_a_collision_while_announcing_silences_at_once_and_picks_another_number() -> None:
    rig = player_rig()
    rig.drive(15.0)
    assert rig.state() is AnnounceState.ANNOUNCING
    count = len(rig.sent)
    assert rig.hear(7, "169.254.9.99", "02:00:00:00:09:99", name="OTHER") is False
    assert rig.state() is AnnounceState.OBSERVING
    rig.players[7] = ("169.254.9.99", "02:00:00:00:09:99")
    rig.drive(4.9)
    assert len(rig.sent) == count, "nothing may be sent while watching again"
    rig.drive(10.0)
    numbers = {number_of(data) for data in rig.packets()[count + 6 :]}
    assert len(numbers) == 1
    (number,) = numbers
    assert number != 7 and number in VIRTUAL_DEVICE_NUMBERS
    snapshot = rig.announcer.snapshot()
    assert snapshot.state is AnnounceState.ANNOUNCING
    assert snapshot.collisions == 1
    assert snapshot.last_collision_number == 7


def test_a_collision_during_the_claim_stops_the_claim() -> None:
    rig = player_rig()
    rig.drive(5.0 + 0.3 * 4)  # in the middle of the join sequence
    assert rig.state() is AnnounceState.CLAIMING
    count = len(rig.sent)
    rig.hear(7, "169.254.9.99", "02:00:00:00:09:99")
    rig.drive(4.0)
    assert len(rig.sent) == count
    assert rig.announcer.snapshot().collisions == 1


def test_a_device_on_another_number_is_no_collision() -> None:
    rig = player_rig()
    rig.drive(15.0)
    rig.hear(8, "169.254.9.8")
    rig.drive(3.0)
    assert rig.state() is AnnounceState.ANNOUNCING
    assert rig.announcer.snapshot().collisions == 0


def test_own_keep_alives_are_recognised_and_dropped() -> None:
    rig = player_rig()
    rig.drive(15.0)
    own = parse_keep_alive(rig.packets()[-1])
    assert own is not None and own.device_number == 7
    assert rig.announcer.observe(own, rig.clock.now) is True
    rig.drive(3.0)
    assert rig.state() is AnnounceState.ANNOUNCING
    assert rig.announcer.snapshot().collisions == 0
    # Not counted as a device either: after a forced restart, 7 is still free.
    rig.addresses = [ipaddress.IPv4Interface("169.254.20.31/16")]
    rig.drive(40.0)
    assert number_of(rig.packets()[-1]) == 7


def test_other_packets_are_ignored_by_observe() -> None:
    rig = player_rig()
    assert rig.announcer.observe(object(), T0) is False  # type: ignore[arg-type]


def test_two_such_devices_started_together_settle_on_different_numbers() -> None:
    """Both prefer 7 and start at the same moment; random re-choices break the tie."""
    clock = FakeClock()
    first = player_rig(clock=clock, seed=1)
    second = player_rig(
        clock=clock,
        seed=2,
        addresses=[ipaddress.IPv4Interface("169.254.20.31/16")],
        mac=bytes.fromhex("0200000000bb"),
    )
    rigs = (first, second)

    def deliver(sender: Rig, data: bytes) -> None:
        packet = parse_keep_alive(data)
        if packet is not None:
            for rig in rigs:  # broadcasts reach everybody, the sender included
                own = rig.announcer.observe(packet, clock.now)
                assert own == (rig is sender)

    for rig in rigs:
        rig.on_send = deliver
    end = clock.now + 120.0
    while clock.now < end:
        for rig in rigs:
            while clock.now >= rig.next_feed:
                for number, (ip, mac) in rig.players.items():
                    rig.hear(number, ip, mac)
                rig.next_feed += 1.5
        waits = [rig.step() for rig in rigs]
        clock.now += max(min(waits), 0.01)
    states = [rig.announcer.snapshot() for rig in rigs]
    assert [s.state for s in states] == [AnnounceState.ANNOUNCING] * 2
    assert states[0].device_number != states[1].device_number


def test_the_send_rate_stays_bounded_under_permanent_collisions() -> None:
    """A device that copies every number we claim: bursts of at most 12, then 5 s silence."""

    def copycat(rig: Rig, data: bytes) -> None:
        if data[0x0A] in (AnnouncePacketType.CLAIM_STAGE_2, AnnouncePacketType.KEEP_ALIVE):
            rig.hear(number_of(data), "169.254.9.66", "02:00:00:00:09:66", name="COPY")

    rig = player_rig(on_send=copycat)
    rig.drive(300.0)
    times = rig.times()
    assert times
    assert min(b - a for a, b in itertools.pairwise(times)) >= 0.25 - 1e-9
    for start in times:
        assert sum(1 for t in times if start <= t < start + 5.0) <= 12
    assert len(times) <= 1.5 * 300
    assert rig.announcer.snapshot().collisions > 10


def test_two_datagrams_are_never_closer_than_250_ms(monkeypatch: pytest.MonkeyPatch) -> None:
    """The floor in the send path holds even if the timing constants were broken."""
    monkeypatch.setattr(announcer_module, "CLAIM_INTERVAL_S", 0.0)
    monkeypatch.setattr(announcer_module, "KEEP_ALIVE_INTERVAL_S", 0.0)
    rig = player_rig()
    rig.drive(30.0)
    times = rig.times()
    assert len(times) > 20
    assert min(b - a for a, b in itertools.pairwise(times)) >= 0.25 - 1e-9
    assert len(times) <= 30.0 / 0.25 + 1


# --- address changes -----------------------------------------------------------------------


def test_an_address_change_needs_two_checks_in_a_row() -> None:
    rig = player_rig()
    rig.drive(12.0)
    assert rig.state() is AnnounceState.ANNOUNCING
    rig.addresses = [ipaddress.IPv4Interface("169.254.40.50/16")]
    rig.drive(9.0)  # the first check after the change: kept
    assert rig.announcer.snapshot().address == ipaddress.IPv4Address(OWN_IP)
    before = len(rig.sent)
    rig.drive(30.0)  # the second check: start over with the new address
    assert rig.opened == [
        ("eth0", ipaddress.IPv4Address(OWN_IP)),
        ("eth0", ipaddress.IPv4Address("169.254.40.50")),
    ]
    assert rig.sockets[0].closed
    assert rig.packets()[-1] == expected_own_keep_alive(DEVICE_NAME, OWN_MAC, "169.254.40.50", 7)
    assert any(data[0x0A] == AnnouncePacketType.HELLO for data in rig.packets()[before:])


def test_a_short_gap_without_players_keeps_the_address() -> None:
    rig = player_rig()
    rig.drive(12.0)
    players = dict(rig.players)
    rig.players.clear()
    rig.drive(12.0)  # one failed check
    rig.players.update(players)
    rig.drive(30.0)
    assert rig.opened == [("eth0", ipaddress.IPv4Address(OWN_IP))]
    assert rig.state() is AnnounceState.ANNOUNCING


def test_without_players_the_device_stops_announcing() -> None:
    rig = player_rig()
    rig.drive(12.0)
    rig.players.clear()
    rig.drive(40.0)
    assert rig.state() is AnnounceState.WAITING
    last = rig.times()[-1]
    rig.drive(30.0)
    assert rig.times()[-1] == last
    assert rig.sockets[0].closed


def test_the_network_with_most_devices_wins_then_link_local() -> None:
    addresses = [
        ipaddress.IPv4Interface("192.168.5.10/24"),
        ipaddress.IPv4Interface(OWN_IP + "/16"),
    ]
    rig = Rig(addresses=addresses)
    rig.players = {
        1: ("192.168.5.21", "02:00:00:00:01:01"),
        2: ("169.254.1.2", "02:00:00:00:01:02"),
    }
    rig.drive(3.0)
    assert rig.announcer.snapshot().address == ipaddress.IPv4Address(OWN_IP)
    rig = Rig(addresses=addresses)
    rig.players = {
        1: ("192.168.5.21", "02:00:00:00:01:01"),
        2: ("192.168.5.22", "02:00:00:00:01:02"),
        3: ("169.254.1.3", "02:00:00:00:01:03"),
    }
    rig.drive(3.0)
    assert rig.announcer.snapshot().address == ipaddress.IPv4Address("192.168.5.10")


# --- failures ------------------------------------------------------------------------------


def test_a_send_failure_closes_the_socket_and_waits_before_starting_over(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig = player_rig()
    rig.drive(12.0)
    count = len(rig.sent)
    rig.send_error[0] = OSError("network is unreachable")
    with caplog.at_level(logging.WARNING):
        rig.drive(2.0)
    snapshot = rig.announcer.snapshot()
    assert snapshot.state is AnnounceState.ERROR
    assert snapshot.last_error is not None and "unreachable" in snapshot.last_error
    assert rig.sockets[0].closed
    assert rig.step() > 2.5, "no busy loop while waiting after an error"
    rig.drive(4.0)
    assert rig.state() is AnnounceState.ERROR
    rig.send_error[0] = None
    rig.drive(20.0)
    assert len(rig.sent) > count
    assert rig.state() is AnnounceState.ANNOUNCING
    assert rig.announcer.snapshot().last_error is None
    assert len(rig.opened) == 2
    assert sum("trying again" in r.getMessage() for r in caplog.records) == 1


def test_a_permanent_send_failure_costs_one_attempt_per_retry_cycle() -> None:
    rig = player_rig()
    attempts: list[float] = []

    def failing(interface: str, address: ipaddress.IPv4Address) -> RecordingSocket:
        sock = Rig._open(rig, interface, address)

        def sendto(data: bytes, target: tuple[str, int], /) -> int:
            attempts.append(rig.clock.now)
            raise OSError("no route")

        sock.sendto = sendto  # type: ignore[method-assign]
        return sock

    rig.announcer._socket_factory = failing
    rig.drive(120.0)
    assert rig.sent == []
    # Each cycle: 5 s pause, 5 s watching, one attempt.
    assert 10 <= len(attempts) <= 13
    gaps = [b - a for a, b in itertools.pairwise(attempts)]
    assert min(gaps) >= 10.0 - 1e-6


def test_a_socket_that_cannot_be_opened_is_retried_calmly() -> None:
    rig = player_rig(open_error=OSError("cannot assign requested address"))
    rig.drive(60.0)
    assert rig.sent == []
    assert rig.steps < 60
    rig.open_error = None
    rig.drive(30.0)
    assert rig.state() is AnnounceState.ANNOUNCING


def test_no_busy_loop_in_any_state() -> None:
    """A second step at the same moment sends nothing and asks to wait."""
    rig = player_rig()
    seen: set[AnnounceState] = set()
    for _ in range(400):
        rig.drive(0.1)
        seen.add(rig.state())
        count = len(rig.sent)
        assert rig.step() > 0 or rig.state() is AnnounceState.WAITING
        assert len(rig.sent) == count
    assert {AnnounceState.OBSERVING, AnnounceState.CLAIMING, AnnounceState.ANNOUNCING} <= seen


def test_constructor_checks() -> None:
    with pytest.raises(ValueError, match="virtual"):
        Announcer("eth0", preferred_number=6)
    with pytest.raises(ValueError, match="interface"):
        Announcer("../eth0")


# --- every packet it can send (invariants 2 and 3) -----------------------------------------


def test_every_datagram_is_a_join_or_keep_alive_broadcast_for_a_virtual_number() -> None:
    """Drive through waiting, claims, collisions, failures and address changes."""
    chaos = random.Random(7)  # noqa: S311 - not used for security

    def troublemaker(rig: Rig, data: bytes) -> None:
        if chaos.random() < 0.05:
            rig.hear(number_of(data), "169.254.9.66", "02:00:00:00:09:66")

    rig = player_rig(on_send=troublemaker)
    for round_ in range(60):
        event = chaos.random()
        if event < 0.1:
            rig.send_error[0] = OSError("down")
        elif event < 0.3:
            rig.send_error[0] = None
        elif event < 0.4:
            rig.addresses = [ipaddress.IPv4Interface(f"169.254.20.{30 + round_ % 3}/16")]
        elif event < 0.45:
            rig.players[chaos.choice(list(VIRTUAL_DEVICE_NUMBERS))] = (
                "169.254.9.77",
                "02:00:00:00:09:77",
            )
        rig.drive(chaos.uniform(1.0, 12.0))
    assert len(rig.sent) > 50
    allowed_lengths = {
        AnnouncePacketType.HELLO: 0x26,
        AnnouncePacketType.CLAIM_STAGE_1: 0x2C,
        AnnouncePacketType.CLAIM_STAGE_2: 0x32,
        AnnouncePacketType.CLAIM_STAGE_3: 0x26,
        AnnouncePacketType.KEEP_ALIVE: 0x36,
    }
    for _, data, address in rig.sent:
        assert address == BROADCAST
        assert data.startswith(b"Qspt1WmJOL")
        packet_type = AnnouncePacketType(data[0x0A])
        assert len(data) == allowed_lengths[packet_type]
        assert len(data) in ANNOUNCE_PACKET_LENGTHS
        if packet_type in (
            AnnouncePacketType.CLAIM_STAGE_2,
            AnnouncePacketType.CLAIM_STAGE_3,
            AnnouncePacketType.KEEP_ALIVE,
        ):
            assert number_of(data) in VIRTUAL_DEVICE_NUMBERS
        assert data[0x0C:0x20].rstrip(b"\x00") == DEVICE_NAME.encode()
    assert KEEP_ALIVE_PORT == 50000


# --- the thread ----------------------------------------------------------------------------


def is_running(announcer: Announcer) -> bool:
    return announcer.running


def test_the_thread_steps_and_stops(caplog: pytest.LogCaptureFixture) -> None:
    rig = player_rig()
    for number, (ip, mac) in rig.players.items():
        rig.hear(number, ip, mac)
    rig.announcer.start()
    try:
        assert rig.announcer.running
        with pytest.raises(RuntimeError):
            rig.announcer.start()
        rig.clock.now += 5.0
        deadline = time.monotonic() + 5.0
        while not rig.sent:
            assert time.monotonic() < deadline, "the thread did not send"
            time.sleep(0.01)
        assert threading.current_thread().name != "prodj-announcer"
        assert any(t.name == "prodj-announcer" for t in threading.enumerate())
    finally:
        rig.announcer.stop()
    assert not is_running(rig.announcer)
    assert rig.sockets[0].closed
    rig.announcer.stop()  # twice is fine


def test_a_failing_step_does_not_end_the_thread(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(announcer_module, "ERROR_RETRY_S", 0.2)
    rig = Rig()
    calls: list[float] = []

    def broken(interface: str) -> Sequence[ipaddress.IPv4Interface]:
        calls.append(time.monotonic())
        raise RuntimeError("bug")

    rig.announcer._read_addresses = broken
    with caplog.at_level(logging.ERROR):
        rig.announcer.start()
        try:
            deadline = time.monotonic() + 5.0
            while len(calls) < 3:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert rig.announcer.running
        finally:
            rig.announcer.stop()
    failures = [r for r in caplog.records if "announcer step failed" in r.getMessage()]
    assert len(failures) == 1, "the same error is logged once"
    assert calls[1] - calls[0] >= 0.15  # it waits after a failure, no tight loop


# --- interface helpers ---------------------------------------------------------------------


def test_parse_ip_addresses_finds_every_address() -> None:
    text = (
        "2: eth0    inet 192.168.5.10/24 brd 192.168.5.255 scope global eth0\\ valid_lft 1\n"
        "2: eth0    inet 169.254.20.30/16 brd 169.254.255.255 scope link eth0\\ valid_lft x\n"
        "garbage inet 999.1.1.1/8\n"
    )
    assert parse_ip_addresses(text) == (
        ipaddress.IPv4Interface("192.168.5.10/24"),
        ipaddress.IPv4Interface("169.254.20.30/16"),
    )
    assert parse_ip_addresses("") == ()


def test_reading_addresses_of_a_bad_interface_gives_nothing() -> None:
    assert read_interface_addresses("bad name;") == ()


def test_reading_addresses_survives_a_missing_ip_command(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("ip")

    monkeypatch.setattr(subprocess, "run", missing)
    assert read_interface_addresses("eth0") == ()


def test_parse_mac() -> None:
    assert parse_mac("02:AB:cd:00:11:22\n") == bytes.fromhex("02abcd001122")
    for bad in ("", "02:ab:cd:00:11", "zz:ab:cd:00:11:22", "02-ab-cd-00-11-22"):
        with pytest.raises(ValueError):
            parse_mac(bad)


def test_read_interface_mac_checks_the_name() -> None:
    with pytest.raises(ValueError, match="interface"):
        read_interface_mac("../../etc/passwd")


def test_open_broadcast_socket_binds_the_address_and_allows_broadcast() -> None:
    sock = open_broadcast_socket("lo", ipaddress.IPv4Address("127.0.0.1"))
    try:
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST) == 1
        assert sock.getsockname()[0] == "127.0.0.1"
        assert sock.gettimeout() == 0.0
        assert sock.type == socket.SOCK_DGRAM
    finally:
        sock.close()


def test_open_broadcast_socket_refuses_a_foreign_address() -> None:
    with pytest.raises(OSError):
        open_broadcast_socket("lo", ipaddress.IPv4Address("192.0.2.1"))


def test_the_announcer_has_no_public_way_to_send_arbitrary_data() -> None:
    public = {name for name in dir(Announcer) if not name.startswith("_")}
    assert public == {"observe", "running", "snapshot", "start", "step", "stop"}
    assert isinstance(KeepAlive, type)
