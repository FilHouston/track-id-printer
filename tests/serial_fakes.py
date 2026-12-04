# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""A fake serial port that records everything written to it."""

from __future__ import annotations


class RecordingTransport:
    """Implements `SerialTransport`; keeps every write call and the call order."""

    def __init__(self, *, fail_on_write: int | None = None) -> None:
        self.writes: list[bytes] = []
        self.events: list[str] = []
        self.flushed = 0
        self.closed = 0
        self._fail_on_write = fail_on_write

    def write(self, data: bytes, /) -> int:
        if self._fail_on_write is not None and len(self.writes) == self._fail_on_write:
            raise OSError("write failed")
        self.writes.append(data)
        self.events.append("write")
        return len(data)

    def flush(self) -> None:
        self.flushed += 1
        self.events.append("flush")

    def close(self) -> None:
        self.closed += 1
        self.events.append("close")

    @property
    def stream(self) -> bytes:
        return b"".join(self.writes)
