# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""LED ring patterns.

The ring is dimmed with PWM. Everything here is a pure function of time, so
patterns are testable without a clock or hardware; :class:`LedRing` only
writes the computed brightness to an :class:`LedOutput`.

Meaning of the patterns (architecture, ADR 0014):

* ``BREATHING``: a press would print.
* ``BLINK``: the setup access point is open.
* ``PAPER_OUT``: the printer reports that the paper is out (optional).
* ``OFF``: nothing to print, cooldown running, or idle.
"""

from __future__ import annotations

import enum
import math
from typing import Protocol

MIN_BRIGHTNESS = 0.1
MAX_BRIGHTNESS = 1.0
BLINK_PERIOD_S = 2.0
BLINK_ON_S = 0.15
PAPER_OUT_PERIOD_S = 0.6
PAPER_OUT_ON_S = 0.3
BREATHING_GAMMA = 2.0
"""Exponent that makes the linear PWM duty look like an even fade."""


class LedPattern(enum.Enum):
    """What the LED ring shows."""

    OFF = "off"
    BREATHING = "breathing"
    BLINK = "blink"
    PAPER_OUT = "paper_out"


class BreathingSpeed(enum.Enum):
    """Breathing speed setting; the value is the period of one breath in seconds."""

    SLOW = 6.0
    NORMAL = 4.0
    FAST = 2.0


def brightness_at(
    pattern: LedPattern,
    t: float,
    *,
    brightness: float = 0.8,
    speed: BreathingSpeed = BreathingSpeed.NORMAL,
) -> float:
    """Return the PWM level (0..1) of ``pattern`` at time ``t`` seconds.

    ``brightness`` (0.1..1.0) is the peak level. A breath starts and ends dark
    and peaks at ``brightness``; the blink patterns are fully on or off.
    """
    if not MIN_BRIGHTNESS <= brightness <= MAX_BRIGHTNESS:
        raise ValueError(f"brightness must be within {MIN_BRIGHTNESS}..{MAX_BRIGHTNESS}")
    if pattern is LedPattern.OFF:
        return 0.0
    if pattern is LedPattern.BREATHING:
        phase = (t % speed.value) / speed.value
        level = (1.0 - math.cos(2.0 * math.pi * phase)) / 2.0
        return float(brightness * level**BREATHING_GAMMA)
    if pattern is LedPattern.BLINK:
        return brightness if t % BLINK_PERIOD_S < BLINK_ON_S else 0.0
    return brightness if t % PAPER_OUT_PERIOD_S < PAPER_OUT_ON_S else 0.0


def choose_pattern(
    *,
    printable: bool,
    cooldown: bool = False,
    access_point_open: bool = False,
    paper_out: bool = False,
) -> LedPattern:
    """Combine the device states into the one pattern to show.

    Priority, highest first: an open access point (the blink replaces
    breathing), paper out, cooldown (off), a printable selection (breathing),
    otherwise off.
    """
    if access_point_open:
        return LedPattern.BLINK
    if paper_out:
        return LedPattern.PAPER_OUT
    if cooldown:
        return LedPattern.OFF
    return LedPattern.BREATHING if printable else LedPattern.OFF


class LedOutput(Protocol):
    """A dimmable LED."""

    def set_brightness(self, value: float) -> None:
        """Set the PWM level, 0 (off) to 1 (full)."""
        ...


class LedRing:
    """Shows a pattern on an :class:`LedOutput`; call :meth:`update` regularly."""

    def __init__(
        self,
        output: LedOutput,
        *,
        brightness: float = 0.8,
        speed: BreathingSpeed = BreathingSpeed.NORMAL,
    ) -> None:
        """Create a ring, initially off; ``brightness`` and ``speed`` come from the settings."""
        brightness_at(LedPattern.OFF, 0.0, brightness=brightness)  # validates the range
        self._output = output
        self._brightness = brightness
        self._speed = speed
        self.pattern = LedPattern.OFF
        """The pattern shown from the next :meth:`update` on."""

    def configure(self, *, brightness: float, speed: BreathingSpeed) -> None:
        """Use a new peak ``brightness`` and breathing ``speed`` from the next update on."""
        brightness_at(LedPattern.OFF, 0.0, brightness=brightness)  # validates the range
        self._brightness = brightness
        self._speed = speed

    def update(self, t: float) -> float:
        """Write the brightness of the current pattern at time ``t``; return it."""
        value = brightness_at(self.pattern, t, brightness=self._brightness, speed=self._speed)
        self._output.set_brightness(value)
        return value
