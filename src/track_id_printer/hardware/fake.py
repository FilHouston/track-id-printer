# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fake peripherals for tests and the simulation."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from track_id_printer.hardware.button import Gesture, GestureRecogniser
from track_id_printer.hardware.rtc import RtcError


class FakeButton:
    """Scriptable button; implements :class:`~track_id_printer.hardware.button.GestureSource`.

    The test or simulation supplies the timestamps; :meth:`poll` ticks the
    recogniser at the latest time it has seen or been given.
    """

    def __init__(self, recogniser: GestureRecogniser | None = None) -> None:
        """Create a button around ``recogniser`` (default settings if omitted)."""
        self.recogniser = recogniser or GestureRecogniser()
        self._now = 0.0
        self._gestures: list[Gesture] = []

    def press(self, t: float) -> None:
        """Press the button at time ``t``."""
        self._edge(True, t)

    def release(self, t: float) -> None:
        """Release the button at time ``t``."""
        self._edge(False, t)

    def click(self, t: float, hold_s: float = 0.08) -> None:
        """Press at ``t`` and release ``hold_s`` seconds later."""
        self.press(t)
        self.release(t + hold_s)

    def play(self, edges: Iterable[tuple[bool, float]]) -> None:
        """Feed a script of ``(pressed, t)`` edges."""
        for pressed, t in edges:
            self._edge(pressed, t)

    def poll(self, now: float | None = None) -> tuple[Gesture, ...]:
        """Tick at ``now`` (default: the latest time seen) and return new gestures."""
        if now is not None:
            self._now = max(self._now, now)
        self._gestures.extend(self.recogniser.tick(self._now))
        gestures, self._gestures = tuple(self._gestures), []
        return gestures

    def _edge(self, pressed: bool, t: float) -> None:
        self._now = max(self._now, t)
        self._gestures.extend(self.recogniser.edge(pressed, t))


class FakeLed:
    """LED that records every brightness it is given; implements ``LedOutput``."""

    def __init__(self) -> None:
        """Create an LED that is off and has no history."""
        self.values: list[float] = []

    @property
    def brightness(self) -> float:
        """The last brightness set; 0 if none was set yet."""
        return self.values[-1] if self.values else 0.0

    def set_brightness(self, value: float) -> None:
        """Record ``value``."""
        self.values.append(value)


class FakeRtc:
    """Fake hardware clock that keeps both times in memory; implements ``RealTimeClock``."""

    def __init__(
        self, rtc_time: datetime, system_time: datetime, *, fail_on_load: bool = False
    ) -> None:
        """Create a clock pair with the given times; ``fail_on_load`` simulates a lost time."""
        self.fail_on_load = fail_on_load
        self.rtc_time = rtc_time
        self.system_time = system_time
        self.calls: list[str] = []  # Names of the methods called, in order.

    def load_system_time(self) -> None:
        """Copy the hardware time to the system time."""
        self.calls.append("load_system_time")
        if self.fail_on_load:
            raise RtcError("oscillator stopped, time lost")
        self.system_time = self.rtc_time

    def store_system_time(self) -> None:
        """Copy the system time to the hardware time."""
        self.calls.append("store_system_time")
        self.rtc_time = self.system_time
