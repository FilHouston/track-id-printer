# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Invariant: the service never sends anything to the Pro DJ Link ports (ADR 0005)."""

from __future__ import annotations

import socket
from collections.abc import Callable

import pytest

from test_service import (
    LOCALHOST,
    Harness,
    build_harness,
    make_settings,
    server,
)
from track_id_printer.network.manager import FakeWifiManager
from track_id_printer.settings import NetworkSettings, WifiNetwork

__all__ = ["build_harness", "server"]  # Fixtures that pytest picks up from this module.

PRODJ_PORTS = range(50000, 50003)


def test_no_socket_of_the_service_sends_to_the_pro_dj_link_ports(
    build_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every send and connect of every socket is checked; NFS traffic to the fake is fine."""
    sent: list[tuple[str, str, int]] = []  # (method, host, port)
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
    harness.service.shutdown()

    assert sent, "the NFS reads must have gone through the recorder"
    assert {host for _, host, _ in sent} == {LOCALHOST}
    forbidden = {*PRODJ_PORTS, ports.keep_alive, ports.status}
    assert [entry for entry in sent if entry[2] in forbidden] == []
    # Nor does any sending socket sit on one of those ports.
    assert [port for port in local_ports if port in forbidden] == []
