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
reboot. :class:`TrustRenewal` therefore trusts the configured printer again
after every start, once the controller is powered, and after every change of
the address.

:class:`BluetoothctlSetup` runs the commands through an injectable runner, so
the parsing is tested without Bluetooth; :class:`FakeBluetoothSetup` serves the
development mode.
"""

from __future__ import annotations

import enum
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from track_id_printer.printer.bluetooth_printer import is_bluetooth_address
from track_id_printer.update.commands import CommandRunner, run_command

SCAN_SECONDS: Final = 8
"""How long a search runs; the reference printer shows up within a few seconds."""
MAX_DEVICES: Final = 50
"""At most this many devices are listed (a crowded room has many phones)."""

TRUST_POLL_S: Final = 5.0
"""How often the renewal looks again while the controller is off or a search runs."""
TRUST_RETRY_S: Final = 60.0
"""The first retry after a failed renewal; the delay doubles up to :data:`TRUST_RETRY_MAX_S`."""
TRUST_RETRY_MAX_S: Final = 300.0

_LOGGER = logging.getLogger(__name__)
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

    def powered(self) -> bool:
        """Return whether the Bluetooth controller is present and powered on (never raises)."""
        ...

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

    def powered(self) -> bool:
        """Ask ``bluetoothctl show``; no controller or a failing command counts as off."""
        try:
            output = self._run("asking the controller", ["show"], _COMMAND_TIMEOUT_S)
        except (BluetoothSetupError, OSError):
            return False
        return any(line.strip() == "Powered: yes" for line in output.splitlines())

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
    powered_on: bool = True

    def powered(self) -> bool:
        """Return :attr:`powered_on`."""
        return self.powered_on

    def scan(self) -> tuple[BluetoothDevice, ...]:
        """Return the configured devices at once."""
        self.scans += 1
        return self.devices

    def trust(self, address: str) -> None:
        """Record the address; fail for one that was never found."""
        if address not in {device.address for device in self.devices}:
            raise BluetoothSetupError(f"Device {address} not available")
        self.trusted.append(address)


class TrustState(enum.Enum):
    """Where the renewal of the trust stands, for the status page."""

    NONE = ""
    """Nothing to trust: no Bluetooth printer address is set."""
    PENDING = "pending"
    """Not tried yet, or running."""
    WAITING = "waiting"
    """The controller is not powered yet."""
    TRUSTED = "trusted"
    FAILED = "failed"


class TrustRenewal:
    """Keeps the configured printer trusted in ``bluetoothd``, best effort.

    ``bluetoothd`` keeps its devices and their trust under ``/var/lib/bluetooth``,
    which is in RAM on the read-only image, so a reboot forgets the trust given
    on the printer page. The service calls :meth:`want` at start and after
    every settings change, :meth:`due` from its main loop and runs :meth:`run`
    on a worker thread. A run waits for the powered controller, tries
    ``trust`` and, because ``bluetoothd`` only trusts a device it has seen
    since its start, searches and tries again. A failure is logged and shown
    on the status page; it never stops printing, which connects without
    ``bluetoothd``. It is retried after :data:`TRUST_RETRY_S`, doubling up to
    :data:`TRUST_RETRY_MAX_S`.

    ``lock`` is shared with the search and trust steps of the web interface, so
    that only one ``bluetoothctl`` search runs at a time.
    """

    def __init__(
        self,
        setup: BluetoothSetup,
        lock: threading.Lock,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Renew through ``setup``; nothing happens before :meth:`want` names an address."""
        self._setup = setup
        self._bluetooth_lock = lock
        self._clock = clock
        self._lock = threading.Lock()
        self._address = ""
        self._due = math.inf
        self._running = False
        self._delay = TRUST_RETRY_S
        self._state = TrustState.NONE
        self._detail = ""
        self._trusted_since_start: set[str] = set()

    def want(self, address: str) -> None:
        """Keep ``address`` trusted (empty: none); a new address is renewed at the next :meth:`due`.

        An address trusted through :meth:`note_trusted` since the start needs
        no renewal.
        """
        with self._lock:
            if address == self._address:
                return
            self._address = address
            self._delay = TRUST_RETRY_S
            self._detail = ""
            if not address:
                self._state, self._due = TrustState.NONE, math.inf
            elif address in self._trusted_since_start:
                self._state, self._due = TrustState.TRUSTED, math.inf
            else:
                self._state, self._due = TrustState.PENDING, -math.inf

    def note_trusted(self, address: str) -> None:
        """Record that the web interface has just trusted ``address``."""
        with self._lock:
            self._trusted_since_start.add(address)
            if address == self._address:
                self._state, self._detail, self._due = TrustState.TRUSTED, "", math.inf

    def due(self, now: float) -> str | None:
        """Return the address to renew now and mark the run as started, or ``None``."""
        with self._lock:
            if self._running or not self._address or now < self._due:
                return None
            self._running = True
            return self._address

    @property
    def state(self) -> tuple[TrustState, str]:
        """The state and, after a failure, why."""
        with self._lock:
            return self._state, self._detail

    def run(self, address: str) -> None:
        """Renew the trust of ``address`` (blocks for a search); never raises."""
        try:
            state, detail = self._attempt(address)
        except Exception as error:  # A broken renewal must not stop the worker thread.
            _LOGGER.exception("renewing the Bluetooth trust failed")
            state, detail = TrustState.FAILED, f"{type(error).__name__}: {error}"
        with self._lock:
            self._running = False
            if address != self._address:
                return  # the address changed meanwhile; the new one is due already
            before = self._state, self._detail
            if state is TrustState.TRUSTED:
                self._trusted_since_start.add(address)
                self._due = math.inf
            elif state is TrustState.FAILED:
                self._due = self._clock() + self._delay
                self._delay = min(self._delay * 2, TRUST_RETRY_MAX_S)
            else:  # the controller is off or the web interface is searching
                self._due = self._clock() + TRUST_POLL_S
                if state is TrustState.PENDING:
                    return  # keep showing what was there
            self._state, self._detail = state, detail
        # Only the change goes to the journal, not every retry.
        if (state, detail) == before:
            return
        if state is TrustState.TRUSTED:
            _LOGGER.info("Bluetooth printer %s trusted again", address)
        elif state is TrustState.FAILED:
            _LOGGER.warning("cannot trust the Bluetooth printer %s again: %s", address, detail)
        else:
            _LOGGER.info("waiting for the Bluetooth controller to trust %s", address)

    def _attempt(self, address: str) -> tuple[TrustState, str]:
        if not self._bluetooth_lock.acquire(blocking=False):
            return TrustState.PENDING, ""
        try:
            if not self._setup.powered():
                return TrustState.WAITING, "the Bluetooth controller is not powered on"
            try:
                self._setup.trust(address)
            except BluetoothSetupError:
                # After its start bluetoothd knows no device; a search introduces it.
                found = {device.address for device in self._setup.scan()}
                if address not in found:
                    return TrustState.FAILED, "the printer did not show up in a Bluetooth search"
                self._setup.trust(address)
        except BluetoothSetupError as error:
            return TrustState.FAILED, str(error)
        finally:
            self._bluetooth_lock.release()
        return TrustState.TRUSTED, ""


__all__ = [
    "MAX_DEVICES",
    "SCAN_SECONDS",
    "TRUST_POLL_S",
    "TRUST_RETRY_MAX_S",
    "TRUST_RETRY_S",
    "BluetoothDevice",
    "BluetoothSetup",
    "BluetoothSetupError",
    "BluetoothctlSetup",
    "FakeBluetoothSetup",
    "TrustRenewal",
    "TrustState",
    "parse_scan_output",
]
