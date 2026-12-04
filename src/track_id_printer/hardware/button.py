# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Button gesture recognition.

:class:`GestureRecogniser` is a pure state machine: it is fed edge events and
the passage of time and returns the gestures that completed. It has no clock
and no threads; the caller passes timestamps (seconds, any common origin).
Gestures:

* ``SINGLE``: one short press. With double press enabled it is emitted only
  after the double-press window has expired without a second press; with it
  disabled it is emitted immediately on release, so printing is not delayed.
* ``DOUBLE``: a second press within the window after the first release. It is
  emitted on the second press itself.
* ``LONG``: held for at least :data:`LONG_PRESS_S`; emitted once while still
  held. Neither the press nor its release produces another gesture.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from typing import Protocol

DEBOUNCE_S = 0.03
"""Edges closer than this to the previous accepted edge are contact bounce."""

DOUBLE_PRESS_WINDOW_S = 0.4
"""Maximum time between the release of the first and the press of the second press."""

LONG_PRESS_S = 5.0
"""Hold time of a long press (opens the access point, ADR 0014)."""

Clock = Callable[[], float]
"""Returns the current time in seconds (monotonic)."""


class Gesture(enum.Enum):
    """A recognised button gesture."""

    SINGLE = "single"
    DOUBLE = "double"
    LONG = "long"


class GestureRecogniser:
    """Turns button edges and time into gestures."""

    def __init__(
        self,
        *,
        double_press_enabled: bool = True,
        debounce_s: float = DEBOUNCE_S,
        double_press_window_s: float = DOUBLE_PRESS_WINDOW_S,
        long_press_s: float = LONG_PRESS_S,
    ) -> None:
        """Create a recogniser; all timeouts are in seconds."""
        if debounce_s < 0 or double_press_window_s < 0 or long_press_s <= 0:
            raise ValueError("timeouts must not be negative and the long press must be positive")
        self._double_enabled = double_press_enabled
        self._debounce_s = debounce_s
        self._window_s = double_press_window_s
        self._long_s = long_press_s
        self._pressed = False
        self._last_edge_t: float | None = None
        self._press_t = 0.0
        self._long_emitted = False
        self._second_press = False  # The current press is the second half of a double press.
        self._single_due_t: float | None = None  # When a pending single becomes final.

    @property
    def double_press_enabled(self) -> bool:
        """Whether a second press is waited for; changeable while running (settings reload)."""
        return self._double_enabled

    @double_press_enabled.setter
    def double_press_enabled(self, enabled: bool) -> None:
        self._double_enabled = enabled

    @property
    def pressed(self) -> bool:
        """Whether the button is currently held (after debouncing)."""
        return self._pressed

    def next_deadline(self) -> float | None:
        """Return the time at which :meth:`tick` will next emit something, if any."""
        if self._single_due_t is not None:
            return self._single_due_t
        if self._pressed and not self._long_emitted and not self._second_press:
            return self._press_t + self._long_s
        return None

    def edge(self, pressed: bool, t: float) -> tuple[Gesture, ...]:
        """Feed an edge (``True`` = pressed) at time ``t``; return completed gestures."""
        gestures = list(self.tick(t))
        if pressed == self._pressed:
            return tuple(gestures)
        if self._last_edge_t is not None and t - self._last_edge_t < self._debounce_s:
            return tuple(gestures)
        self._last_edge_t = t
        self._pressed = pressed
        if pressed:
            self._press_t = t
            self._long_emitted = False
            if self._single_due_t is not None:
                self._single_due_t = None
                self._second_press = True
                gestures.append(Gesture.DOUBLE)
            return tuple(gestures)
        consumed = self._long_emitted or self._second_press
        self._second_press = False
        if consumed:
            return tuple(gestures)
        if self._double_enabled:
            self._single_due_t = t + self._window_s
        else:
            gestures.append(Gesture.SINGLE)
        return tuple(gestures)

    def tick(self, t: float) -> tuple[Gesture, ...]:
        """Advance time to ``t``; return gestures that became final."""
        gestures: list[Gesture] = []
        if self._single_due_t is not None and t >= self._single_due_t:
            self._single_due_t = None
            gestures.append(Gesture.SINGLE)
        if (
            self._pressed
            and not self._long_emitted
            and not self._second_press
            and t - self._press_t >= self._long_s
        ):
            self._long_emitted = True
            gestures.append(Gesture.LONG)
        return tuple(gestures)


class GestureSource(Protocol):
    """Anything the application loop can poll for button gestures."""

    def poll(self) -> tuple[Gesture, ...]:
        """Return the gestures completed since the last call."""
        ...
