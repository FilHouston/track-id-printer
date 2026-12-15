# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the receive-only Pro DJ Link listener, on localhost with real sockets."""

from __future__ import annotations

import queue
import socket
from collections.abc import Iterator

import pytest

from packet_builders import build_keep_alive, build_mixer_status, build_player_status
from track_id_printer.prodj.listener import (
    ListenerPorts,
    ProDjListener,
    ReceiveOnlySocket,
    open_receive_only,
)
from track_id_printer.prodj.packets import KeepAlive, MixerStatus, Packet, PlayerStatus

WAIT_S = 5.0
LOCALHOST = "127.0.0.1"
RANDOM_PORTS = ListenerPorts(keep_alive=0, status=0)

Received = queue.Queue[tuple[Packet, float]]


def send(data: bytes, port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(data, (LOCALHOST, port))


@pytest.fixture
def received() -> Received:
    return queue.Queue()


@pytest.fixture
def listener(received: Received) -> Iterator[ProDjListener]:
    clock_value = iter(range(1000, 2000))
    started = ProDjListener(
        lambda packet, now: received.put((packet, now)),
        ports=RANDOM_PORTS,
        bind_address=LOCALHOST,
        clock=lambda: float(next(clock_value)),
    )
    started.start()
    yield started
    started.stop()


def test_packets_of_both_ports_are_parsed_and_timestamped(
    listener: ProDjListener, received: Received
) -> None:
    ports = listener.bound_ports
    send(build_keep_alive(device_number=3, ip="169.254.1.3"), ports.keep_alive)
    first, first_time = received.get(timeout=WAIT_S)
    assert isinstance(first, KeepAlive)
    assert first.device_number == 3
    assert first_time == 1000.0

    send(build_player_status(device_number=3, rekordbox_id=77), ports.status)
    second, second_time = received.get(timeout=WAIT_S)
    assert isinstance(second, PlayerStatus)
    assert second.rekordbox_id == 77
    assert second_time == 1001.0

    send(build_mixer_status(), ports.status)
    third, _ = received.get(timeout=WAIT_S)
    assert isinstance(third, MixerStatus)


def test_the_port_decides_how_a_packet_is_parsed(
    listener: ProDjListener, received: Received
) -> None:
    # A status packet on the keep-alive port is not a keep-alive packet: ignored.
    send(build_player_status(), listener.bound_ports.keep_alive)
    send(build_keep_alive(device_number=4), listener.bound_ports.keep_alive)
    packet, _ = received.get(timeout=WAIT_S)
    assert isinstance(packet, KeepAlive)
    assert packet.device_number == 4


def test_garbage_is_ignored_and_the_listener_keeps_running(
    listener: ProDjListener, received: Received
) -> None:
    ports = listener.bound_ports
    send(b"", ports.status)
    send(b"not a pro dj link packet", ports.status)
    send(b"\x00" * 5000, ports.status)
    send(build_keep_alive(device_number=5), ports.keep_alive)
    packet, _ = received.get(timeout=WAIT_S)
    assert isinstance(packet, KeepAlive)
    assert received.empty()
    assert listener.running


def test_a_failing_callback_does_not_stop_the_listener() -> None:
    calls: queue.Queue[int] = queue.Queue()

    def handler(packet: Packet, now: float) -> None:
        calls.put(1)
        raise RuntimeError("boom")

    failing = ProDjListener(handler, ports=RANDOM_PORTS, bind_address=LOCALHOST)
    failing.start()
    try:
        send(build_keep_alive(), failing.bound_ports.keep_alive)
        send(build_keep_alive(), failing.bound_ports.keep_alive)
        calls.get(timeout=WAIT_S)
        calls.get(timeout=WAIT_S)
    finally:
        failing.stop()


def test_stop_releases_the_ports_and_is_repeatable(received: Received) -> None:
    listener = ProDjListener(
        lambda packet, now: received.put((packet, now)),
        ports=RANDOM_PORTS,
        bind_address=LOCALHOST,
    )
    listener.start()
    port = listener.bound_ports.status
    listener.stop()
    listener.stop()
    assert not listener.running
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((LOCALHOST, port))  # free again


def test_start_twice_is_refused(listener: ProDjListener) -> None:
    with pytest.raises(RuntimeError, match="already"):
        listener.start()


def test_bound_ports_need_a_started_listener() -> None:
    with pytest.raises(RuntimeError, match="not started"):
        _ = ProDjListener(lambda packet, now: None).bound_ports


def test_listeners_coexist_on_the_same_ports(listener: ProDjListener) -> None:
    other = open_receive_only(listener.bound_ports.status, bind_address=LOCALHOST)
    other.close()


def test_failed_bind_leaves_nothing_open() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
        # Without SO_REUSEADDR on the blocker the listener cannot share the port.
        blocker.bind((LOCALHOST, 0))
        busy = int(blocker.getsockname()[1])
        failing = ProDjListener(
            lambda packet, now: None,
            ports=ListenerPorts(keep_alive=0, status=busy),
            bind_address=LOCALHOST,
        )
        with pytest.raises(OSError, match=r"."):
            failing.start()
        assert not failing.running


@pytest.mark.skipif(not hasattr(socket, "SO_BINDTODEVICE"), reason="SO_BINDTODEVICE is Linux only")
def test_interface_binding_needs_root(monkeypatch: pytest.MonkeyPatch) -> None:
    options: list[tuple[int, object]] = []
    original = socket.socket.setsockopt
    bind_to_device = socket.SO_BINDTODEVICE

    def record(self: socket.socket, level: int, option: int, value: object) -> None:
        options.append((option, value))
        if option != bind_to_device:  # The test is not root; do not really bind.
            original(self, level, option, value)  # type: ignore[call-overload]

    monkeypatch.setattr(socket.socket, "setsockopt", record)

    open_receive_only(0, bind_address=LOCALHOST).close()
    assert all(option != bind_to_device for option, _ in options)

    open_receive_only(0, interface="eth0", bind_address=LOCALHOST).close()
    assert (bind_to_device, b"eth0") in options
    assert (socket.SO_REUSEADDR, 1) in options


def test_missing_capability_for_interface_binding_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = socket.socket.setsockopt
    bind_to_device = socket.SO_BINDTODEVICE

    def refuse(self: socket.socket, level: int, option: int, value: object) -> None:
        if option == bind_to_device:
            raise PermissionError(1, "Operation not permitted")
        original(self, level, option, value)  # type: ignore[call-overload]

    monkeypatch.setattr(socket.socket, "setsockopt", refuse)
    sock = open_receive_only(0, interface="eth0", bind_address=LOCALHOST)
    sock.close()


# --- The listener never sends -----------------------------------------------------


SEND_METHODS = ("send", "sendall", "sendto", "sendmsg")


def test_the_wrapper_has_no_way_to_send() -> None:
    sock = open_receive_only(0, bind_address=LOCALHOST)
    try:
        public = {name for name in dir(sock) if not name.startswith("_")}
        assert not [name for name in public if "send" in name or "write" in name]
        assert not any(isinstance(getattr(sock, name), socket.socket) for name in public)
    finally:
        sock.close()
    assert isinstance(sock, ReceiveOnlySocket)


def test_the_listener_never_sends(monkeypatch: pytest.MonkeyPatch, received: Received) -> None:
    sent: list[str] = []

    def forbid(name: str) -> object:
        def refuse(self: socket.socket, *args: object, **kwargs: object) -> int:
            sent.append(name)
            raise AssertionError(f"socket.{name} called")

        return refuse

    listener = ProDjListener(
        lambda packet, now: received.put((packet, now)),
        ports=RANDOM_PORTS,
        bind_address=LOCALHOST,
    )
    # The test's own sender goes through the unpatched C base class.
    base = socket.socket.__mro__[1]
    send_to = base.sendto  # type: ignore[attr-defined]
    for name in SEND_METHODS:
        monkeypatch.setattr(socket.socket, name, forbid(name))
    listener.start()
    try:
        ports = listener.bound_ports
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            send_to(sender, build_keep_alive(), (LOCALHOST, ports.keep_alive))
            send_to(sender, build_player_status(), (LOCALHOST, ports.status))
            send_to(sender, build_mixer_status(), (LOCALHOST, ports.status))
        for _ in range(3):
            received.get(timeout=WAIT_S)
    finally:
        listener.stop()
    assert sent == []


def test_keep_alive_carries_the_sender_address(listener: ProDjListener, received: Received) -> None:
    send(build_keep_alive(ip="10.9.9.9"), listener.bound_ports.keep_alive)
    packet, _ = received.get(timeout=WAIT_S)
    assert isinstance(packet, KeepAlive)
    assert str(packet.ip) == "10.9.9.9"  # claimed in the payload
    assert str(packet.sender) == LOCALHOST  # where it really came from
