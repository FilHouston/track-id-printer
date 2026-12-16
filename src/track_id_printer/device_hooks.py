# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the web interface may ask of the running device service.

:class:`DeviceHooks` implements the :class:`~track_id_printer.setup_ui.SetupHooks`
protocol on top of :class:`~track_id_printer.service.DeviceService`. It is an
adapter because the service's own methods return richer types (a future for the
test print, a status object) and raise other errors than the web interface
expects. Every method is called from a web server thread.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from track_id_printer import __version__
from track_id_printer.printer.bluetooth_setup import BluetoothDevice, BluetoothSetupError
from track_id_printer.settings import Settings
from track_id_printer.setup_ui.hooks import HookError
from track_id_printer.status import to_dict

if TYPE_CHECKING:
    from track_id_printer.service import DeviceService


class DeviceHooks:
    """The :class:`~track_id_printer.setup_ui.SetupHooks` of a device service."""

    def __init__(self, service: DeviceService) -> None:
        """Serve the hooks of ``service``."""
        self._service = service

    @property
    def version(self) -> str:
        """Software version."""
        return __version__

    def test_print(self) -> None:
        """Queue a sample receipt with the active profile; the print worker does the rest."""
        try:
            self._service.test_print()
        except RuntimeError as error:
            raise HookError(str(error)) from error

    def restart(self) -> None:
        """Reboot the whole device shortly after this returns, so the web response goes out."""
        try:
            self._service.schedule_reboot()
        except RuntimeError as error:
            # Der Timer-Thread liess sich nicht starten.
            raise HookError(str(error)) from error

    def factory_reset(self) -> None:
        """Delete the settings and all assets, then restart."""
        try:
            self._service.factory_reset()
        except OSError as error:
            raise HookError(error.strerror or str(error)) from error

    def note_activity(self) -> None:
        """Keep the access point open for another window."""
        self._service.note_activity()

    def set_clock(self, moment: datetime) -> None:
        """Set the system clock and the real-time clock."""
        try:
            self._service.set_clock(moment)
        except (ValueError, OSError) as error:
            raise HookError(getattr(error, "strerror", None) or str(error)) from error

    def settings_changed(self, settings: Settings) -> None:
        """Apply saved settings to the running service without a restart where possible."""
        self._service.settings_changed(settings)

    def bluetooth_scan(self) -> tuple[BluetoothDevice, ...]:
        """Search for Bluetooth devices nearby (blocks for the search)."""
        try:
            return self._service.scan_bluetooth()
        except BluetoothSetupError as error:
            raise HookError(str(error)) from error

    def bluetooth_trust(self, address: str) -> None:
        """Trust the Bluetooth device ``address``."""
        try:
            self._service.trust_bluetooth(address)
        except BluetoothSetupError as error:
            raise HookError(str(error)) from error

    def status(self) -> dict[str, object]:
        """Return the status of the device as plain data for the status page."""
        try:
            result: dict[str, object] = to_dict(self._service.status())
            return result
        except RuntimeError as error:
            raise HookError(str(error)) from error
