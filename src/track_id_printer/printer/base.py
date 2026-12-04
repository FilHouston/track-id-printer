# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interface every printer back end implements."""

from __future__ import annotations

from typing import Protocol

from PIL import Image


class ReceiptPrinter(Protocol):
    """Prints a rendered receipt (a 1-bit image of the printer width)."""

    def print_receipt(self, image: Image.Image) -> object:
        """Print the receipt and return a back-end specific result."""
        ...
