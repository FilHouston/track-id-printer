# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Printer address from a text file on the boot partition, for a freshly flashed device.

A new device has no printer address, so it cannot print the credentials
receipt of its access point, and without that receipt nobody can open the
web interface to choose the printer. The way out is a file that anyone can
edit on the microSD card from any computer before the first start: the boot
partition is FAT. The image ships it with every line commented out
(``image/files/boot/firmware/track-id-printer.txt``)::

    printer_bluetooth_address=AA:BB:CC:DD:EE:FF
    printer_bluetooth_channel=1

At start the service copies the address (and the channel, if given and valid)
into the settings, but only while the settings have no address. The web
interface stays authoritative: once an address is saved there, the file is
ignored. Lines starting with ``#`` and empty lines are skipped; a byte order
mark and Windows line ends are fine. Invalid values are reported and ignored,
never fatal.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Final

from track_id_printer.printer.bluetooth_printer import (
    RFCOMM_CHANNEL_MAX,
    RFCOMM_CHANNEL_MIN,
    is_bluetooth_address,
)
from track_id_printer.settings.schema import Settings

DEFAULT_BOOT_FILE: Final = Path("/boot/firmware/track-id-printer.txt")
"""Where the image keeps the file (the FAT boot partition)."""
MAX_BOOT_FILE_BYTES: Final = 4096

ADDRESS_KEY: Final = "printer_bluetooth_address"
CHANNEL_KEY: Final = "printer_bluetooth_channel"
_KNOWN_KEYS: Final = (ADDRESS_KEY, CHANNEL_KEY)


def parse_boot_file(text: str) -> tuple[dict[str, str], list[str]]:
    """Return the known ``key=value`` pairs and the problems found (unknown keys, bad lines)."""
    values: dict[str, str] = {}
    problems: list[str] = []
    for number, raw in enumerate(text.lstrip("﻿").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key = key.strip().lower()
        if not separator:
            problems.append(f"line {number}: expected key=value")
        elif key not in _KNOWN_KEYS:
            problems.append(f"line {number}: unknown key {key[:40]!r}")
        else:
            values[key] = value.strip()
    return values, problems


def apply_boot_file(settings: Settings, path: Path) -> tuple[Settings, list[str]]:
    """Take the printer address from ``path`` if the settings have none.

    Returns the (possibly) changed settings and the problems to log. A
    missing file is not a problem.
    """
    if settings.printer.bluetooth_address:
        return settings, []
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_BOOT_FILE_BYTES + 1)
    except FileNotFoundError:
        return settings, []
    except OSError as error:
        return settings, [f"cannot be read: {error}"]
    if len(data) > MAX_BOOT_FILE_BYTES:
        return settings, [f"is larger than {MAX_BOOT_FILE_BYTES} bytes and is ignored"]
    values, problems = parse_boot_file(data.decode("utf-8", errors="replace"))
    raw_address = values.get(ADDRESS_KEY, "")
    if not raw_address:
        return settings, problems
    address = raw_address.upper().replace("-", ":")
    if not is_bluetooth_address(address):
        problems.append(
            f"{ADDRESS_KEY} must look like AA:BB:CC:DD:EE:FF, got {raw_address[:40]!r}; ignored"
        )
        return settings, problems
    printer = replace(settings.printer, bluetooth_address=address)
    raw_channel = values.get(CHANNEL_KEY)
    if raw_channel is not None:
        try:
            channel = int(raw_channel)
        except ValueError:
            channel = 0
        if RFCOMM_CHANNEL_MIN <= channel <= RFCOMM_CHANNEL_MAX:
            printer = replace(printer, bluetooth_channel=channel)
        else:
            problems.append(
                f"{CHANNEL_KEY} must be {RFCOMM_CHANNEL_MIN} to {RFCOMM_CHANNEL_MAX}, "
                f"got {raw_channel[:40]!r}; the channel stays {printer.bluetooth_channel}"
            )
    return replace(settings, printer=printer), problems


__all__ = [
    "ADDRESS_KEY",
    "CHANNEL_KEY",
    "DEFAULT_BOOT_FILE",
    "MAX_BOOT_FILE_BYTES",
    "apply_boot_file",
    "parse_boot_file",
]
