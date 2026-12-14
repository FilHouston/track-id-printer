# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPIO back ends for the button and the LED ring (Raspberry Pi only).

Needs the optional extra ``pi`` (gpiozero with lgpio). The import happens when
a device is created, so this module can be imported anywhere; creating a
device without the extra raises :class:`GpioUnavailableError`. All logic lives
in the pure recogniser and pattern code; this module only reads pin levels and
writes the LED output.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from track_id_printer.hardware.button import Clock, Gesture, GestureRecogniser

BUTTON_PIN = 17
"""BCM number of the button input (header pin 11, internal pull-up, active low)."""

BUTTON_POLL_S = 0.01
"""Interval between two samples of the button level, in seconds."""

BUTTON_STABLE_SAMPLES = 3
"""Consecutive samples with the new level needed before a change is accepted."""

LED_PIN = 18
"""BCM number of the LED ring PWM output (header pin 12)."""


class GpioUnavailableError(RuntimeError):
    """gpiozero is not installed."""


def _gpiozero() -> Any:
    try:
        import gpiozero
    except ImportError as error:
        raise GpioUnavailableError(
            "gpiozero is not installed; install the extra: pip install 'track-id-printer[pi]'"
        ) from error
    return gpiozero


class LevelFilter:
    """Accept a new level only after several consecutive equal samples.

    Pure sampling step without threads or hardware, so it can be tested directly.
    """

    def __init__(
        self, stable_samples: int = BUTTON_STABLE_SAMPLES, *, initial: bool = False
    ) -> None:
        """Start with ``initial`` as the accepted level."""
        if stable_samples < 1:
            raise ValueError("stable_samples must be at least 1")
        self._stable_samples = stable_samples
        self._level = initial
        self._candidate = initial
        self._count = 0

    @property
    def level(self) -> bool:
        """The currently accepted level."""
        return self._level

    def sample(self, level: bool) -> bool | None:
        """Feed one sample; return the new level if it was just accepted, else ``None``."""
        if level == self._level:
            self._count = 0
            return None
        if level != self._candidate or self._count == 0:
            self._candidate = level
            self._count = 0
        self._count += 1
        if self._count < self._stable_samples:
            return None
        self._level = level
        self._count = 0
        return level


class GpioButton:
    """Push button on a GPIO pin; implements :class:`GestureSource`.

    The level is polled instead of observed through edge callbacks.
    ``gpiozero.Button`` always installs a ``when_changed`` handler, so lgpio
    reports every edge through its alert thread. On an unshielded line with only
    the internal pull-up, interference produces needles shorter than 1 us at very
    high rates (around 150 kHz observed); the alert path then saturates the CPU
    and real presses get lost. Polling does not see sub-microsecond needles, and
    requiring several consecutive equal samples (:class:`LevelFilter`) excludes
    the ones that are still seen.
    """

    def __init__(
        self,
        recogniser: GestureRecogniser,
        *,
        pin: int = BUTTON_PIN,
        clock: Clock = time.monotonic,
        poll_s: float = BUTTON_POLL_S,
        stable_samples: int = BUTTON_STABLE_SAMPLES,
    ) -> None:
        """Attach to ``pin`` with the internal pull-up; ``recogniser`` does the debouncing."""
        self._recogniser = recogniser
        self._clock = clock
        self._poll_s = poll_s
        self._lock = threading.Lock()
        self._gestures: list[Gesture] = []
        self._stop = threading.Event()
        # Plain input device: no edge detection, only level reads.
        self._button = _gpiozero().InputDevice(pin, pull_up=True)
        # With pull_up the value is True while the pin is low, i.e. pressed.
        self._filter = LevelFilter(stable_samples, initial=bool(self._button.value))
        self._thread = threading.Thread(target=self._run, name="gpio-button", daemon=True)
        self._thread.start()

    def poll(self) -> tuple[Gesture, ...]:
        """Advance time and return the gestures completed since the last call."""
        with self._lock:
            self._gestures.extend(self._recogniser.tick(self._clock()))
            gestures, self._gestures = tuple(self._gestures), []
        return gestures

    def close(self) -> None:
        """Stop the polling thread and release the pin."""
        self._stop.set()
        self._thread.join(timeout=1.0)
        self._button.close()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                accepted = self._filter.sample(bool(self._button.value))
            except Exception:  # device closed or read error: keep polling
                accepted = None
            if accepted is not None:
                self._on_edge(accepted)
            self._stop.wait(self._poll_s)

    def _on_edge(self, pressed: bool) -> None:
        # Runs in the polling thread, so under the lock.
        with self._lock:
            self._gestures.extend(self._recogniser.edge(pressed, self._clock()))


class GpioLed:
    """PWM LED on a GPIO pin; implements :class:`~track_id_printer.hardware.led.LedOutput`."""

    def __init__(self, pin: int = LED_PIN) -> None:
        """Attach to ``pin``; the LED starts off."""
        self._led = _gpiozero().PWMLED(pin)

    def set_brightness(self, value: float) -> None:
        """Set the PWM level, clamped to 0..1."""
        self._led.value = min(1.0, max(0.0, value))

    def close(self) -> None:
        """Switch the LED off and release the pin."""
        self._led.close()
