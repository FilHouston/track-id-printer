# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Finding and trusting the Bluetooth printer from the web interface.

The device has no login, so the printer cannot be set up with ``bluetoothctl``
in a shell. The web interface offers the two steps instead: search for nearby
devices (to learn the printer's address) and trust the chosen one. Both run
``bluetoothctl`` as the service's own user; ``bluetoothd`` admits it through
its D-Bus policy (the image puts the user in the ``bluetooth`` group), so no
root action is needed.

Printing does not depend on any of this: :mod:`.bluetooth_printer` connects to
the address directly with an RFCOMM socket, without ``bluetoothd``. The
reference printer accepts that without pairing. Trusting is the documented
extra step for printers that ask ``bluetoothd`` for an authorisation; on the
read-only image ``bluetoothd`` keeps it in RAM only, so it lasts until the next
reboot.

:class:`BluetoothctlSetup` runs the commands through an injectable runner, so
the parsing is tested without Bluetooth; :class:`FakeBluetoothSetup` serves the
development mode.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from track_id_printer.printer.bluetooth_printer import is_bluetooth_address
from track_id_printer.update.commands import CommandRunner, run_command

SCAN_SECONDS: Final = 8
"""How long a search runs; the reference printer shows up within a few seconds."""
MAX_DEVICES: Final = 50
"""At most this many devices are listed (a crowded room has many phones)."""

_COMMAND_TIMEOUT_S: Final = 15.0
_ANSI: Final = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x01|\x02")
_NEW_DEVICE: Final = re.compile(r"\[NEW\] Device ([0-9A-F:]{17})(?: (.*))?$")
_LISTED_DEVICE: Final = re.compile(r"^Device ([0-9A-F:]{17})(?: (.*))?$")
_MAX_NAME: Final = 64


class BluetoothSetupError(RuntimeError):
    """A search or the trust step failed; the message is shown to the user."""


@dataclass(frozen=True, slots=True)
class BluetoothDevice:
    """A device found nearby."""

    address: str
    name: str = ""
    """The name the device announces; empty if it announced none."""


class BluetoothSetup(Protocol):
    """Search for devices and trust one."""

    def scan(self) -> tuple[BluetoothDevice, ...]:
        """Search for :data:`SCAN_SECONDS` seconds (blocks) and return what was found."""
        ...

    def trust(self, address: str) -> None:
        """Mark the device as trusted; raise :class:`BluetoothSetupError` on failure."""
        ...


def _clean_name(raw: str | None, address: str) -> str:
    name = "".join(ch for ch in (raw or "").strip() if ch.isprintable())[:_MAX_NAME]
    # bluetoothd shows a device without a name as its address with dashes.
    return "" if name.upper() == address.replace(":", "-") else name


def parse_devices(output: str, pattern: re.Pattern[str]) -> dict[str, str]:
    """Return address to name for every device line of ``bluetoothctl`` output."""
    found: dict[str, str] = {}
    for raw_line in output.splitlines():
        # An interactive prompt such as "[bluetooth]# " can precede a [NEW] line,
        # so that pattern is not anchored at the start of the line.
        match = pattern.search(_ANSI.sub("", raw_line).strip())
        if match is None:
            continue
        address = match.group(1)
        if not is_bluetooth_address(address):
            continue
        name = _clean_name(match.group(2), address)
        if name or address not in found:
            found[address] = name
    return found


def parse_scan_output(scan_output: str, list_output: str) -> tuple[BluetoothDevice, ...]:
    """Combine the devices announced during ``scan on`` with the ``devices`` list.

    Named devices come first (by name), then the unnamed ones (by address).
    """
    found = parse_devices(list_output, _LISTED_DEVICE)
    for address, name in parse_devices(scan_output, _NEW_DEVICE).items():
        if name or address not in found:
            found[address] = name or found.get(address, "")
    devices = [BluetoothDevice(address, name) for address, name in found.items()]
    devices.sort(key=lambda device: (device.name == "", device.name.lower(), device.address))
    return tuple(devices[:MAX_DEVICES])


class BluetoothctlSetup:
    """Runs ``bluetoothctl`` in its non-interactive mode."""

    def __init__(self, runner: CommandRunner = run_command, *, scan_seconds: int = SCAN_SECONDS):
        """Use ``runner`` for the commands (replaced in tests)."""
        self._runner = runner
        self._scan_seconds = scan_seconds

    def _run(self, what: str, args: Sequence[str], timeout_s: float) -> str:
        result = self._runner(["bluetoothctl", *args], timeout_s)
        if result.returncode != 0:
            detail = _ANSI.sub("", result.tail()).strip() or f"exit status {result.returncode}"
            raise BluetoothSetupError(f"{what} failed: {detail}")
        return _ANSI.sub("", result.stdout)

    def scan(self) -> tuple[BluetoothDevice, ...]:
        """Search, then list what ``bluetoothd`` knows (it forgets unpaired devices soon)."""
        seconds = self._scan_seconds
        scan_output = self._run(
            "the search", ["--timeout", str(seconds), "scan", "on"], seconds + _COMMAND_TIMEOUT_S
        )
        list_output = self._run("listing the devices", ["devices"], _COMMAND_TIMEOUT_S)
        return parse_scan_output(scan_output, list_output)

    def trust(self, address: str) -> None:
        """Trust ``address``; the device must have been seen by a search shortly before."""
        if not is_bluetooth_address(address):
            raise BluetoothSetupError(f"not a Bluetooth address: {address!r}")
        output = self._run("trusting the printer", ["trust", address], _COMMAND_TIMEOUT_S)
        if "succeeded" not in output:
            raise BluetoothSetupError(output.strip()[-200:] or "bluetoothctl trust failed")


@dataclass
class FakeBluetoothSetup:
    """Pretends to find ``devices``; records trusted addresses (development and tests)."""

    devices: tuple[BluetoothDevice, ...] = (
        BluetoothDevice("02:00:00:00:00:01", "Receipt printer (simulated)"),
        BluetoothDevice("02:00:00:00:00:02", ""),
    )
    trusted: list[str] = field(default_factory=list)
    scans: int = 0

    def scan(self) -> tuple[BluetoothDevice, ...]:
        """Return the configured devices at once."""
        self.scans += 1
        return self.devices

    def trust(self, address: str) -> None:
        """Record the address; fail for one that was never found."""
        if address not in {device.address for device in self.devices}:
            raise BluetoothSetupError(f"Device {address} not available")
        self.trusted.append(address)


__all__ = [
    "MAX_DEVICES",
    "SCAN_SECONDS",
    "BluetoothDevice",
    "BluetoothSetup",
    "BluetoothSetupError",
    "BluetoothctlSetup",
    "FakeBluetoothSetup",
    "parse_scan_output",
]
