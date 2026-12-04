# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Simulation back end: writes every receipt to its own PNG file."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image


class PngPrinter:
    """Writes receipts as `receipt-<UTC time>-<number>.png`; never overwrites a file."""

    def __init__(
        self,
        directory: Path,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Remember the target directory, which is created on the first print."""
        self._directory = directory
        self._clock = clock
        self._counter = 0

    def print_receipt(self, image: Image.Image) -> Path:
        """Save the receipt and return the path of the new file."""
        self._directory.mkdir(parents=True, exist_ok=True)
        stamp = self._clock().strftime("%Y%m%d-%H%M%S")
        while True:
            self._counter += 1
            path = self._directory / f"receipt-{stamp}-{self._counter:04d}.png"
            try:
                # Modus "x": schlägt fehl, statt eine vorhandene Datei zu überschreiben.
                with path.open("xb") as handle:
                    image.save(handle, format="PNG")
            except FileExistsError:
                continue
            return path
