# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""A fake RFCOMM link and a fake clock for the Bluetooth printer, without Bluetooth."""

from __future__ import annotations

import errno
from dataclasses import dataclass, field


class FakeTime:
    """A monotonic clock whose ``sleep`` only moves the clock and records the pause."""

    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@dataclass
class FakeConnection:
    """One connection: what was sent and whether it was closed."""

    address: str
    channel: int
    timeout: float
    fail_on_send: OSError | None = None
    sent: list[bytes] = field(default_factory=list)
    closed: int = 0

    def sendall(self, data: bytes, /) -> None:
        if self.fail_on_send is not None:
            raise self.fail_on_send
        self.sent.append(data)

    def close(self) -> None:
        self.closed += 1


def busy() -> OSError:
    """The error of a channel that is still busy right after the last connection closed."""
    return OSError(errno.EBUSY, "Device or resource busy")


def host_down() -> OSError:
    """The error of a printer that is switched off or out of range."""
    return OSError(errno.EHOSTDOWN, "Host is down")


class FakeRfcomm:
    """Stands in for ``connect_rfcomm``; each connect pops the next planned outcome.

    An outcome is ``None`` (connects), an :class:`OSError` (the connect raises
    it) or ``("send", error)`` (connects, then the send raises ``error``).
    Without a plan every connect succeeds.
    """

    def __init__(self, *outcomes: OSError | tuple[str, OSError] | None, time: FakeTime) -> None:
        self.plan = list(outcomes)
        self.time = time
        self.connections: list[FakeConnection] = []
        self.attempts: list[tuple[str, int, float, float]] = []
        """``(address, channel, timeout, clock)`` of every connect, also the failed ones."""

    def __call__(self, address: str, channel: int, timeout: float) -> FakeConnection:
        self.attempts.append((address, channel, timeout, self.time.now))
        outcome = self.plan.pop(0) if self.plan else None
        if isinstance(outcome, OSError):
            raise outcome
        connection = FakeConnection(address, channel, timeout)
        if isinstance(outcome, tuple):
            connection.fail_on_send = outcome[1]
        self.connections.append(connection)
        return connection

    @property
    def stream(self) -> bytes:
        """Everything sent over all connections."""
        return b"".join(b"".join(connection.sent) for connection in self.connections)
