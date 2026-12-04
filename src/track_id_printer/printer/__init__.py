# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Printer back ends.

ESC/POS over a serial UART for real hardware, and a simulation back end that
writes the rendered receipt to a PNG file.
"""

from track_id_printer.printer.base import ReceiptPrinter
from track_id_printer.printer.png import PngPrinter

__all__ = ["PngPrinter", "ReceiptPrinter"]
