# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interface between the web interface and the device service.

The web interface never touches the printer, the clock or the process itself;
it calls these hooks, which the device service implements. :class:`FakeHooks`
records the calls for tests and for the development command.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from track_id_printer import __version__
from track_id_printer.settings import Settings


class HookError(RuntimeError):
    """A hook could not do its job; the message is shown to the user."""


class SetupHooks(Protocol):
    """What the device service offers to the web interface."""

    @property
    def version(self) -> str:
        """Software version shown on the system page."""
        ...

    def test_print(self) -> None:
        """Print a test receipt (and the density test pattern) with the saved settings."""
        ...

    def restart(self) -> None:
        """Restart the device; must return quickly (schedule the restart)."""
        ...

    def factory_reset(self) -> None:
        """Delete the settings so that the device starts as new."""
        ...

    def note_activity(self) -> None:
        """Tell the service that someone uses the interface (extends the access point window)."""
        ...

    def set_clock(self, moment: datetime) -> None:
        """Set the system clock (and the hardware clock) to a timezone-aware time."""
        ...

    def settings_changed(self, settings: Settings) -> None:
        """Tell the service that new settings were saved, so it can apply them."""
        ...

    def status(self) -> dict[str, object]:
        """Read-only information for the status page."""
        ...


class FakeHooks:
    """Hooks that only record what was called; ``fail`` makes an action raise."""

    def __init__(
        self,
        *,
        version: str = __version__,
        status: dict[str, object] | None = None,
        on_factory_reset: Callable[[], None] | None = None,
    ) -> None:
        """Create hooks; ``on_factory_reset`` lets the development command delete the file."""
        self._version = version
        self._status = status if status is not None else {}
        self.on_factory_reset = on_factory_reset
        self.calls: list[str] = []
        self.clock_values: list[datetime] = []
        self.saved: list[Settings] = []
        self.fail: dict[str, HookError] = {}
        """Action name to the error it raises, for example ``{"test_print": HookError("…")}``."""

    @property
    def version(self) -> str:
        """Software version."""
        return self._version

    def _record(self, name: str) -> None:
        self.calls.append(name)
        error = self.fail.get(name)
        if error is not None:
            raise error

    def test_print(self) -> None:
        """Record a test print."""
        self._record("test_print")

    def restart(self) -> None:
        """Record a restart."""
        self._record("restart")

    def factory_reset(self) -> None:
        """Record a factory reset and run the optional callback."""
        self._record("factory_reset")
        if self.on_factory_reset is not None:
            self.on_factory_reset()

    def note_activity(self) -> None:
        """Record activity."""
        self.calls.append("note_activity")

    def set_clock(self, moment: datetime) -> None:
        """Record the new time."""
        self._record("set_clock")
        self.clock_values.append(moment)

    def settings_changed(self, settings: Settings) -> None:
        """Record the saved settings."""
        self.calls.append("settings_changed")
        self.saved.append(settings)

    def status(self) -> dict[str, object]:
        """Return the configured status."""
        return dict(self._status)
