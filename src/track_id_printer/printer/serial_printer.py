# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Printer back end: ESC/POS raster receipts over a serial port (UART or USB serial)."""

from __future__ import annotations

import enum
import time
from collections.abc import Callable
from typing import Final, Protocol

import serial
from PIL import Image

from track_id_printer.printer import escpos
from track_id_printer.printer.base import PrintInterruptedError

DEFAULT_PORT: Final = "/dev/serial0"
DEFAULT_BAUD_RATE: Final = 9600
DEFAULT_CHUNK_SIZE: Final = 256


class SerialTransport(Protocol):
    """The part of a serial port the printer needs."""

    def write(self, data: bytes, /) -> object:
        """Write bytes to the port."""
        ...

    def flush(self) -> None:
        """Block until everything written has left the port."""
        ...

    def close(self) -> None:
        """Release the port."""
        ...


class FlowControl(enum.Enum):
    """Flow control offered by the printer."""

    NONE = "none"
    RTS_CTS = "rts_cts"
    XON_XOFF = "xon_xoff"


class SerialPrinter:
    """Prints receipts over a serial port; the port is opened per receipt and always closed."""

    def __init__(
        self,
        *,
        port: str = DEFAULT_PORT,
        baud_rate: int = DEFAULT_BAUD_RATE,
        flow_control: FlowControl = FlowControl.NONE,
        timeout: float = 5.0,
        write_timeout: float = 30.0,
        paper_width_dots: int = 384,
        band_height: int = escpos.DEFAULT_BAND_HEIGHT,
        density: escpos.PrintDensity | None = None,
        feed_lines: int = 4,
        with_cut: bool = False,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        chunk_delay: float = 0.0,
        open_transport: Callable[[], SerialTransport] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Store the settings; nothing is opened until the first receipt is printed.

        `chunk_delay` is the pause in seconds between two chunks of `chunk_size` bytes, for
        printers without flow control. `open_transport` replaces the real port (tests).
        """
        if chunk_size < 1:
            raise ValueError("chunk_size must be at least 1")
        if chunk_delay < 0:
            raise ValueError("chunk_delay must not be negative")
        if not 0 < band_height <= escpos.MAX_BAND_HEIGHT:
            raise ValueError(f"band_height must be 1-{escpos.MAX_BAND_HEIGHT}")
        self._port = port
        self._baud_rate = baud_rate
        self._flow_control = flow_control
        self._timeout = timeout
        self._write_timeout = write_timeout
        self._paper_width_dots = paper_width_dots
        self._band_height = band_height
        self._density = density
        self._feed_lines = feed_lines
        self._with_cut = with_cut
        self._chunk_size = chunk_size
        self._chunk_delay = chunk_delay
        self._open_transport = open_transport or self._open_serial
        self._sleep = sleep

    def _open_serial(self) -> SerialTransport:
        return serial.Serial(
            port=self._port,
            baudrate=self._baud_rate,
            timeout=self._timeout,
            write_timeout=self._write_timeout,
            rtscts=self._flow_control is FlowControl.RTS_CTS,
            xonxoff=self._flow_control is FlowControl.XON_XOFF,
        )

    @property
    def target(self) -> str:
        """Port and speed, for the status page."""
        return f"{self._port} at {self._baud_rate} baud"

    def probe(self) -> None:
        """Open the port and close it again; raise :class:`OSError` if it cannot be opened.

        This only shows that the port exists and is accessible; a serial line
        cannot tell whether a printer listens on the other end.
        """
        self._open_transport().close()

    def print_receipt(self, image: Image.Image) -> int:
        """Print the receipt and return the number of bytes sent."""
        data = escpos.encode_receipt(
            image,
            paper_width_dots=self._paper_width_dots,
            band_height=self._band_height,
            density=self._density,
            feed_lines=self._feed_lines,
            with_cut=self._with_cut,
        )
        transport = self._open_transport()
        try:
            self._write_chunked(transport, data)
            transport.flush()
        except OSError as error:
            # Part of the receipt may be on paper already.
            raise PrintInterruptedError(error.errno, error.strerror or str(error)) from error
        finally:
            transport.close()
        return len(data)

    def _write_chunked(self, transport: SerialTransport, data: bytes) -> None:
        for start in range(0, len(data), self._chunk_size):
            if start and self._chunk_delay:
                self._sleep(self._chunk_delay)
            transport.write(data[start : start + self._chunk_size])
