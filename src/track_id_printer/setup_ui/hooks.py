# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interface between the web interface and the device service.

The web interface never touches the printer, the clock or the process itself;
it calls these hooks, which the device service implements. :class:`FakeHooks`
records the calls for tests and for the development command.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from track_id_printer import __version__
from track_id_printer.printer.bluetooth_setup import BluetoothDevice
from track_id_printer.selection import Reason
from track_id_printer.settings import Settings
from track_id_printer.status import (
    AnnouncerStatus,
    DeckStatus,
    MediaReadState,
    MediaStatus,
    PlayerStatus,
    PrinterStatus,
    PrintStatus,
    ServiceStatus,
    WifiStatus,
    to_dict,
)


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
        """Reboot the device; must return quickly (schedule the reboot)."""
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

    def bluetooth_scan(self) -> tuple[BluetoothDevice, ...]:
        """Search for Bluetooth devices nearby for a few seconds and return them (blocks)."""
        ...

    def bluetooth_trust(self, address: str) -> None:
        """Trust the Bluetooth device ``address`` (found by a search shortly before)."""
        ...

    def status(self) -> dict[str, object]:
        """Read-only information for the status page.

        The dictionary is ``track_id_printer.status.to_dict`` of a
        :class:`~track_id_printer.status.ServiceStatus`. The page copes with
        missing keys, so a partial dictionary only shows less.
        """
        ...


def sample_status() -> dict[str, object]:
    """Return a realistic status for tests and the development command."""
    data = ServiceStatus(
        version=__version__,
        uptime_s=3 * 3600 + 25 * 60 + 7,
        decks=(
            DeckStatus(
                device_number=1,
                reason=Reason.SELECTED,
                selected=True,
                playing=True,
                on_air=True,
                tempo_master=True,
                title="Sample Title One",
                artist="Example Artist One",
            ),
            DeckStatus(
                device_number=2,
                reason=Reason.NOT_ON_AIR,
                selected=False,
                playing=True,
                on_air=False,
                tempo_master=False,
                title="Sample Title Two",
                artist="Example Artist Two",
            ),
        ),
        mixer_present=True,
        printable=True,
        cooldown_running=False,
        rate_limited=False,
        media=(
            MediaStatus(source_player=1, slot=3, state=MediaReadState.READY),
            MediaStatus(
                source_player=2,
                slot=2,
                state=MediaReadState.FAILED,
                error="export.pdb not found",
            ),
        ),
        media_paused=False,
        printer=PrinterStatus(
            backend="bluetooth",
            busy=False,
            last=PrintStatus(
                ok=True, at=datetime(2026, 1, 2, 22, 41, 5, tzinfo=UTC), detail="sent 412 bytes"
            ),
            target="02:00:00:00:00:01, channel 1",
            checked=True,
            reachable=True,
            reachability_at=datetime(2026, 1, 2, 22, 43, 20, tzinfo=UTC),
            ready=True,
            trust="trusted",
        ),
        wifi=WifiStatus(
            enabled=True,
            state="access_point",
            access_point_ssid="track-id-printer-a1b2",
            access_point_remaining_s=734.0,
        ),
        healthy_reported=True,
        players=(
            PlayerStatus(device_number=1, name="CDJ-900NXS", kind="player", address="169.254.8.11"),
            PlayerStatus(device_number=2, name="CDJ-900NXS", kind="player", address="169.254.8.12"),
            PlayerStatus(
                device_number=33, name="DJM-900NXS2", kind="mixer", address="169.254.8.20"
            ),
        ),
        recent_prints=(
            PrintStatus(
                ok=True, at=datetime(2026, 1, 2, 22, 41, 5, tzinfo=UTC), detail="sent 412 bytes"
            ),
            PrintStatus(
                ok=False, at=datetime(2026, 1, 2, 22, 12, 40, tzinfo=UTC), detail="paper out"
            ),
        ),
        announcer=AnnouncerStatus(
            state="announcing", device_number=7, address="169.254.8.30", collisions=0
        ),
    )
    result: dict[str, object] = to_dict(data)
    return result


class FakeHooks:
    """Hooks that only record what was called; ``fail`` makes an action raise."""

    def __init__(
        self,
        *,
        version: str = __version__,
        status: dict[str, object] | None = None,
        on_factory_reset: Callable[[], None] | None = None,
        bluetooth_devices: tuple[BluetoothDevice, ...] = (
            BluetoothDevice("02:00:00:00:00:01", "Receipt printer (simulated)"),
        ),
    ) -> None:
        """Create hooks; ``status`` defaults to :func:`sample_status`.

        ``on_factory_reset`` lets the development command delete the file;
        ``bluetooth_devices`` is what a Bluetooth search finds.
        """
        self._version = version
        self._status = status if status is not None else sample_status()
        self.on_factory_reset = on_factory_reset
        self.bluetooth_devices = bluetooth_devices
        self.trusted: list[str] = []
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
        """Record a reboot of the device (named ``restart`` in the protocol)."""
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

    def bluetooth_scan(self) -> tuple[BluetoothDevice, ...]:
        """Record a search and return the configured devices."""
        self._record("bluetooth_scan")
        return self.bluetooth_devices

    def bluetooth_trust(self, address: str) -> None:
        """Record the trusted address."""
        self._record("bluetooth_trust")
        self.trusted.append(address)

    def status(self) -> dict[str, object]:
        """Return the configured status."""
        return dict(self._status)
