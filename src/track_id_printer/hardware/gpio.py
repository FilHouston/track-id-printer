# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPIO back ends for the button and the LED ring (Raspberry Pi only).

Needs the optional extra ``pi`` (gpiozero with lgpio). The import happens when
a device is created, so this module can be imported anywhere; creating a
device without the extra raises :class:`GpioUnavailableError`. All logic lives
in the pure recogniser and pattern code; this module only translates pin
events.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from track_id_printer.hardware.button import Clock, Gesture, GestureRecogniser

BUTTON_PIN = 17
"""BCM number of the button input (header pin 11, internal pull-up, active low)."""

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


class GpioButton:
    """Push button on a GPIO pin; implements :class:`GestureSource`."""

    def __init__(
        self,
        recogniser: GestureRecogniser,
        *,
        pin: int = BUTTON_PIN,
        clock: Clock = time.monotonic,
    ) -> None:
        """Attach to ``pin`` with the internal pull-up; ``recogniser`` does the debouncing."""
        self._recogniser = recogniser
        self._clock = clock
        self._lock = threading.Lock()
        self._gestures: list[Gesture] = []
        self._button = _gpiozero().Button(pin, pull_up=True, bounce_time=None)
        self._button.when_pressed = self._on_pressed
        self._button.when_released = self._on_released

    def poll(self) -> tuple[Gesture, ...]:
        """Advance time and return the gestures completed since the last call."""
        with self._lock:
            self._gestures.extend(self._recogniser.tick(self._clock()))
            gestures, self._gestures = tuple(self._gestures), []
        return gestures

    def close(self) -> None:
        """Release the pin."""
        self._button.close()

    def _on_pressed(self) -> None:
        self._on_edge(True)

    def _on_released(self) -> None:
        self._on_edge(False)

    def _on_edge(self, pressed: bool) -> None:
        # Läuft im Thread von gpiozero, daher unter Lock.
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
