# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interfaces every printer back end implements."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from PIL import Image


class PrintInterruptedError(OSError):
    """The link broke while a receipt was being sent.

    Unlike a connection that never came up, part of the receipt may already be
    on paper, so a back end never repeats the print by itself after this error
    and the service treats the receipt as printed for the cooldown and the
    rate limit.
    """


class ReceiptPrinter(Protocol):
    """Prints a rendered receipt (a 1-bit image of the printer width)."""

    def print_receipt(self, image: Image.Image) -> object:
        """Print the receipt and return a back-end specific result."""
        ...


@runtime_checkable
class ProbedPrinter(Protocol):
    """A printer whose reachability can be checked without printing anything.

    No connection stays open between two receipts, so a back end of this kind
    cannot know by itself whether the printer is switched on and in range.
    :meth:`probe` finds out by opening the connection and closing it again.
    """

    @property
    def target(self) -> str:
        """What the printer is, for the status page (an address or a port)."""
        ...

    def print_receipt(self, image: Image.Image) -> object:
        """Print the receipt and return a back-end specific result."""
        ...

    def probe(self) -> None:
        """Open the connection and close it again without sending anything.

        Raises :class:`OSError` if the printer cannot be reached.
        """
        ...
