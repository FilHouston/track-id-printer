# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Invariants 2 and 3 for the whole service: what it may send on the Pro DJ Link ports.

Only the announcer sends there, and only the join sequence and keep-alives of
a virtual device number (7-15), as broadcasts to UDP port 50000. Nothing ever
goes to 50001 or 50002, and nothing is a beat, status, tempo-master or sync
packet. Without an Ethernet interface the service sends nothing there at all.
"""

from __future__ import annotations

import ipaddress
import random
import socket
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from packet_builders import build_keep_alive
from test_service import (
    LOCALHOST,
    Harness,
    build_harness,
    make_settings,
    server,
)
from track_id_printer.network.manager import FakeWifiManager
from track_id_printer.prodj.announcer import Announcer, AnnounceState
from track_id_printer.prodj.packets import (
    VIRTUAL_DEVICE_NUMBERS,
    AnnouncePacketType,
    parse_keep_alive,
)
from track_id_printer.service import PrinterKind, ServiceOptions
from track_id_printer.settings import NetworkSettings, WifiNetwork

__all__ = ["build_harness", "server"]  # Fixtures that pytest picks up from this module.

PRODJ_PORTS = range(50000, 50003)
BROADCAST = ("255.255.255.255", 50000)
OWN_MAC = bytes.fromhex("02000000aa01")
OTHER_MAC = "02:00:00:00:bb:01"

Recorded = list[tuple[str, str, int]]


def record_every_socket(monkeypatch: pytest.MonkeyPatch) -> tuple[Recorded, list[int]]:
    """Record every send and connect of every real socket: (method, host, port) and local port."""
    sent: Recorded = []
    local_ports: list[int] = []

    def peer(sock: socket.socket) -> tuple[str, int]:
        try:
            host, port = sock.getpeername()[:2]
        except OSError:
            return ("?", 0)
        return (str(host), int(port))

    def wrap(name: str) -> None:
        original = getattr(socket.socket, name)

        def recorder(self: socket.socket, *args: object, **kwargs: object) -> object:
            if name in ("sendto", "connect"):
                address = args[-1]
                host, port = str(address[0]), int(address[1])  # type: ignore[index]
            else:
                host, port = peer(self)
            sent.append((name, host, port))
            local_ports.append(int(self.getsockname()[1]))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(socket.socket, name, recorder)

    for method in ("send", "sendall", "sendto", "sendmsg", "connect"):
        wrap(method)
    return sent, local_ports


def test_without_an_interface_nothing_is_sent_to_the_pro_dj_link_ports(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every send and connect of every socket is checked; NFS traffic to the fake is fine."""
    sent, local_ports = record_every_socket(monkeypatch)

    # The packets of the "players" are sent through the unpatched C base class.
    harness = build_harness(
        make_settings(network=NetworkSettings(wifi=(WifiNetwork("known-net", "password-1234"),))),
        wifi=FakeWifiManager(visible_ssids=("known-net",), connectable={"known-net"}),
    )
    ports = harness.service.listener_ports
    harness.feed_deck(mixer=True)
    harness.wait_for_metadata()
    harness.press()
    harness.wait_for_printer()
    harness.advance(11.0)
    harness.feed_deck(mixer=True, play_state=2)  # a deck that is loading: reading pauses
    harness.press()
    harness.button.fake.press(harness.clock.now)
    harness.advance(5.1)
    harness.wait_for_printer()
    assert harness.service.status().announcer is None
    harness.service.shutdown()

    assert sent, "the NFS reads must have gone through the recorder"
    assert {host for _, host, _ in sent} == {LOCALHOST}
    forbidden = {*PRODJ_PORTS, ports.keep_alive, ports.status}
    assert [entry for entry in sent if entry[2] in forbidden] == []
    # Nor does any sending socket sit on one of those ports.
    assert [port for port in local_ports if port in forbidden] == []


# --- with an interface: the announcer ----------------------------------------------------


class RecordingSocket:
    def __init__(self, log: list[tuple[bytes, tuple[str, int]]]) -> None:
        self._log = log
        self.closed = False

    def sendto(self, data: bytes, address: tuple[str, int], /) -> int:
        self._log.append((bytes(data), address))
        return len(data)

    def close(self) -> None:
        self.closed = True


class ManualAnnouncer(Announcer):
    """Stepped by the test instead of its own thread, so that the fake clock rules."""

    started = False
    stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True
        super().stop()


class AnnouncerRig:
    def __init__(self) -> None:
        self.sent: list[tuple[bytes, tuple[str, int]]] = []
        self.created: list[tuple[str, ManualAnnouncer]] = []

    def factory(self, interface: str, clock: Callable[[], float]) -> Announcer:
        def read_addresses(name: str) -> Sequence[ipaddress.IPv4Interface]:
            return [ipaddress.IPv4Interface(LOCALHOST + "/8")]

        announcer = ManualAnnouncer(
            interface,
            clock=clock,
            socket_factory=lambda name, address: RecordingSocket(self.sent),
            read_addresses=read_addresses,
            read_mac=lambda name: OWN_MAC,
            rng=random.Random(3),  # noqa: S311 - not used for security
        )
        self.created.append((interface, announcer))
        return announcer

    @property
    def announcer(self) -> ManualAnnouncer:
        return self.created[0][1]


def announcing_harness(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> tuple[Harness, AnnouncerRig]:
    rig = AnnouncerRig()
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json",
        printer=PrinterKind.PNG,
        png_dir=tmp_path / "png",
        interface="lo",
    )
    # The simulated player sits on the loopback address, which the real check rejects.
    return (
        build_harness(
            options=options,
            announcer_factory=rig.factory,
            host_check_factory=lambda interface: lambda packet: True,
        ),
        rig,
    )


def run(harness: Harness, rig: AnnouncerRig, seconds: float) -> None:
    """Step the announcer in 0.1 s steps; player 1 sends a keep-alive every 1.5 s."""
    ports = harness.service.listener_ports
    for index in range(round(seconds / 0.1)):
        if index % 15 == 0:
            harness.send(build_keep_alive(device_number=1, ip=LOCALHOST), ports.keep_alive)
        harness.clock.now += 0.1
        rig.announcer.step()


def test_with_an_interface_only_join_and_keep_alive_broadcasts_are_sent(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_sends, local_ports = record_every_socket(monkeypatch)
    harness, rig = announcing_harness(build_harness, tmp_path)
    ports = harness.service.listener_ports
    assert [interface for interface, _ in rig.created] == ["lo"]
    assert rig.announcer.started

    harness.feed_deck(mixer=True)
    harness.wait_for_metadata()
    run(harness, rig, 12.0)
    status = harness.service.status().announcer
    assert status is not None
    assert (status.state, status.device_number, status.address) == ("announcing", 7, LOCALHOST)

    # The device's own keep-alive comes back: dropped, not listed as a device.
    harness.send(rig.sent[-1][0], ports.keep_alive)
    assert [player.device_number for player in harness.service.status().players] == [1]

    # Another device takes number 7: silence, then another number.
    count = len(rig.sent)
    harness.send(
        build_keep_alive(device_number=7, name="OTHER", mac=OTHER_MAC, ip="127.0.0.2"),
        ports.keep_alive,
    )
    status = harness.service.status().announcer
    assert status is not None
    assert (status.state, status.collisions, status.last_collision_number) == (
        AnnounceState.OBSERVING.value,
        1,
        7,
    )
    run(harness, rig, 4.5)
    assert len(rig.sent) == count
    run(harness, rig, 10.0)
    status = harness.service.status().announcer
    assert status is not None
    assert status.state == "announcing"
    assert status.device_number in VIRTUAL_DEVICE_NUMBERS
    assert status.device_number != 7

    harness.press()
    harness.wait_for_printer()
    harness.service.shutdown()
    assert rig.announcer.stopped

    # Everything the announcer sent: join sequence and keep-alives, broadcast to 50000.
    assert len(rig.sent) > 20
    allowed = {
        AnnouncePacketType.HELLO: 0x26,
        AnnouncePacketType.CLAIM_STAGE_1: 0x2C,
        AnnouncePacketType.CLAIM_STAGE_2: 0x32,
        AnnouncePacketType.CLAIM_STAGE_3: 0x26,
        AnnouncePacketType.KEEP_ALIVE: 0x36,
    }
    for data, address in rig.sent:
        assert address == BROADCAST
        assert len(data) == allowed[AnnouncePacketType(data[0x0A])]
        if data[0x0A] == AnnouncePacketType.KEEP_ALIVE:
            keep_alive = parse_keep_alive(data)
            assert keep_alive is not None
            assert keep_alive.device_number in VIRTUAL_DEVICE_NUMBERS
    # No real socket of the service sent anything to the Pro DJ Link ports.
    forbidden = {*PRODJ_PORTS, ports.keep_alive, ports.status}
    assert [entry for entry in real_sends if entry[2] in forbidden] == []
    assert [port for port in local_ports if port in forbidden] == []


def test_the_status_reports_the_announcer_only_with_an_interface(
    build_harness: Callable[..., Harness], tmp_path: Path
) -> None:
    harness, rig = announcing_harness(build_harness, tmp_path)
    status = harness.service.status().announcer
    assert status is not None
    assert (status.state, status.device_number, status.collisions) == ("waiting", None, 0)
    harness.service.shutdown()
    assert rig.announcer.stopped


def test_a_player_address_outside_the_dj_network_is_not_used_for_track_data(
    build_harness: Callable[..., Harness],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig = AnnouncerRig()
    options = ServiceOptions(
        settings_path=tmp_path / "settings" / "settings.json",
        printer=PrinterKind.PNG,
        png_dir=tmp_path / "png",
        interface="lo",
    )
    # The default check applies; the loopback "player" is not a valid NFS target.
    harness = build_harness(options=options, announcer_factory=rig.factory)
    with caplog.at_level("WARNING"):
        harness.feed_deck(mixer=True)
    assert "ignoring the address 127.0.0.1" in caplog.text
