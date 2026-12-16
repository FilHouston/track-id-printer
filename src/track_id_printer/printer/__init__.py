# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Printer back ends.

ESC/POS over Bluetooth Classic (RFCOMM) or a serial port for real hardware,
and a simulation back end that writes the rendered receipt to a PNG file.
"""

from track_id_printer.printer.base import PrintInterruptedError, ProbedPrinter, ReceiptPrinter
from track_id_printer.printer.bluetooth_printer import (
    BluetoothPrinter,
    RfcommConnection,
    UnconfiguredPrinter,
)
from track_id_printer.printer.png import PngPrinter
from track_id_printer.printer.serial_printer import FlowControl, SerialPrinter, SerialTransport

__all__ = [
    "BluetoothPrinter",
    "FlowControl",
    "PngPrinter",
    "PrintInterruptedError",
    "ProbedPrinter",
    "ReceiptPrinter",
    "RfcommConnection",
    "SerialPrinter",
    "SerialTransport",
    "UnconfiguredPrinter",
]
