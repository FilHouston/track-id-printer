# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Real printer back end: ESC/POS raster receipts over Bluetooth Classic (SPP, RFCOMM).

The printer is reached through a plain RFCOMM socket of the kernel
(``AF_BLUETOOTH``, ``BTPROTO_RFCOMM``) with its address and channel: no
``rfcomm bind``, no device file, no Bluetooth library and no root.

Why it is built this way:

- **A fresh connection per receipt.** A link that stays open between two
  receipts can die unnoticed; with these printers the documented failure is a
  connection that looks fine while nothing arrives. Connecting takes 0.2 to
  0.7 seconds on the reference printer, which is nothing next to the print
  itself.
- **Two retries after growing pauses, then give up.** A single failed attempt
  is common with cheap printers, endless retries would pile up late receipts.
  Only errors that usually pass are retried (:data:`RETRYABLE_ERRNOS`), and only
  while no byte has been handed over: a link that breaks during the send may
  have printed part of the receipt, so that is raised as
  :class:`~track_id_printer.printer.base.PrintInterruptedError` and never repeated
  (a duplicate on paper is worse than a missing receipt). The pause
  matters: right after a connection is closed, the printer's RFCOMM channel is
  still busy for a moment and a new connection fails with ``EBUSY``
  (errno 16). For the same reason every connection waits until
  :data:`CHANNEL_SETTLE_S` have passed since the previous one was closed.
- **Reachability is checked, not assumed.** :meth:`BluetoothPrinter.probe`
  connects and closes again without sending a byte, so the printer neither
  feeds paper nor beeps. The service calls it regularly on the printer thread
  (``service.py``), never at the same time as a print.

The connection function is injectable, so everything here is tested without
Bluetooth (``tests/bluetooth_fakes.py``).
"""

from __future__ import annotations

import errno
import logging
import re
import socket
import time
from collections.abc import Callable
from typing import Final, NoReturn, Protocol

from PIL import Image

from track_id_printer.printer import escpos
from track_id_printer.printer.base import PrintInterruptedError

_LOGGER = logging.getLogger(__name__)

RFCOMM_CHANNEL_MIN: Final = 1
RFCOMM_CHANNEL_MAX: Final = 30
"""RFCOMM channels are 1 to 30; receipt printers almost always use channel 1."""
DEFAULT_CHANNEL: Final = 1

CONNECT_TIMEOUT_S: Final = 10.0
"""Longest wait for a connection when printing; generous against the measured 0.2-0.7 s."""
PROBE_TIMEOUT_S: Final = 3.0
"""Longest wait for a connection when probing: a printer that is off must not hold the thread."""
SEND_TIMEOUT_S: Final = 30.0
"""Longest a single send may block once connected (the printer slows the sender down)."""
PRINT_ATTEMPTS: Final = 3
"""A first attempt and two retries."""
RETRY_DELAY_S: Final = 2.0
"""Pause before the first retry; every further pause doubles (2 s, then 4 s).

Worst case with a printer that never answers: three connection timeouts of
:data:`CONNECT_TIMEOUT_S` plus both pauses, 36 s.
"""
RETRYABLE_ERRNOS: Final = frozenset(
    {
        errno.EHOSTDOWN,  # "Host is down": the printer did not answer the page
        errno.EBUSY,  # the RFCOMM channel is still held after the last connection
        errno.ETIMEDOUT,
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.ECONNABORTED,
        errno.EPIPE,
        errno.EIO,
        errno.ENOTCONN,
        errno.EHOSTUNREACH,
        errno.ENETDOWN,
        errno.ENETUNREACH,
    }
)
"""Errors that usually pass: the print is tried again. Others (no permission, no Bluetooth
support, bad address) would fail every time and are raised at once."""
CHANNEL_SETTLE_S: Final = 2.0
"""Minimum time between closing a connection and opening the next one (``EBUSY`` otherwise)."""

BLUETOOTH_ADDRESS: Final = re.compile(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}")
"""A Bluetooth device address in its canonical form: six upper-case hex pairs and colons."""


def is_bluetooth_address(text: str) -> bool:
    """Whether ``text`` is a Bluetooth address like ``AA:BB:CC:DD:EE:FF`` (upper case)."""
    return BLUETOOTH_ADDRESS.fullmatch(text) is not None


class RfcommConnection(Protocol):
    """The part of a connected RFCOMM socket the printer needs."""

    def sendall(self, data: bytes, /) -> None:
        """Send all bytes or raise :class:`OSError`."""
        ...

    def close(self) -> None:
        """Release the connection."""
        ...


ConnectFunction = Callable[[str, int, float], RfcommConnection]
"""Opens a connection to ``(address, channel)`` within ``timeout`` seconds."""


def is_retryable(error: OSError) -> bool:
    """Whether a failed connection or send may work on the next attempt."""
    return isinstance(error, TimeoutError) or error.errno in RETRYABLE_ERRNOS


def connect_rfcomm(address: str, channel: int, timeout: float) -> RfcommConnection:
    """Open an RFCOMM connection with a kernel socket; raise :class:`OSError` on failure."""
    family = getattr(socket, "AF_BLUETOOTH", None)
    protocol = getattr(socket, "BTPROTO_RFCOMM", None)
    if family is None or protocol is None:
        raise OSError("this Python has no Bluetooth socket support")
    sock = socket.socket(family, socket.SOCK_STREAM, protocol)
    try:
        sock.settimeout(timeout)
        sock.connect((address, channel))
        sock.settimeout(SEND_TIMEOUT_S)
    except BaseException:
        # Otherwise every failed attempt would leak a file descriptor.
        sock.close()
        raise
    return sock


class PrinterNotConfiguredError(OSError):
    """The printer cannot be reached because its address is not set."""


class UnconfiguredPrinter:
    """Stands in for a Bluetooth printer whose address is not set yet.

    Every print and every probe fails, so the status shows the printer as not
    reachable and the LED ring stays dark until an address is saved.
    """

    target = "no Bluetooth address set"

    def print_receipt(self, image: Image.Image) -> NoReturn:
        """Fail: there is nothing to print to."""
        raise PrinterNotConfiguredError("no Bluetooth printer address is set")

    def probe(self) -> None:
        """Fail: there is nothing to reach."""
        raise PrinterNotConfiguredError("no Bluetooth printer address is set")


class BluetoothPrinter:
    """Prints receipts over RFCOMM; a fresh connection per receipt, retried on transient errors."""

    def __init__(
        self,
        address: str,
        *,
        channel: int = DEFAULT_CHANNEL,
        paper_width_dots: int = 384,
        band_height: int = escpos.DEFAULT_BAND_HEIGHT,
        density: escpos.PrintDensity | None = None,
        feed_lines: int = 4,
        with_cut: bool = False,
        connect: ConnectFunction = connect_rfcomm,
        connect_timeout: float = CONNECT_TIMEOUT_S,
        probe_timeout: float = PROBE_TIMEOUT_S,
        attempts: int = PRINT_ATTEMPTS,
        retry_delay: float = RETRY_DELAY_S,
        settle: float = CHANNEL_SETTLE_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Store the settings; nothing is opened until the first receipt or probe.

        ``connect``, ``sleep`` and ``clock`` replace the socket and the time in tests.
        """
        if not is_bluetooth_address(address):
            raise ValueError(f"not a Bluetooth address: {address!r}")
        if not RFCOMM_CHANNEL_MIN <= channel <= RFCOMM_CHANNEL_MAX:
            raise ValueError(f"channel must be {RFCOMM_CHANNEL_MIN}-{RFCOMM_CHANNEL_MAX}")
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        if not 0 < band_height <= escpos.MAX_BAND_HEIGHT:
            raise ValueError(f"band_height must be 1-{escpos.MAX_BAND_HEIGHT}")
        self._address = address
        self._channel = channel
        self._paper_width_dots = paper_width_dots
        self._band_height = band_height
        self._density = density
        self._feed_lines = feed_lines
        self._with_cut = with_cut
        self._connect = connect
        self._connect_timeout = connect_timeout
        self._probe_timeout = probe_timeout
        self._attempts = attempts
        self._retry_delay = retry_delay
        self._settle = settle
        self._sleep = sleep
        self._clock = clock
        self._closed_at: float | None = None

    @property
    def target(self) -> str:
        """Address and channel, for the status page."""
        return f"{self._address}, channel {self._channel}"

    def print_receipt(self, image: Image.Image) -> int:
        """Print the receipt and return the number of bytes sent.

        Raises the :class:`OSError` of the last attempt if every attempt to connect fails.
        A failure while sending raises :class:`PrintInterruptedError` at once, without a retry.
        An image that does not fit the paper raises :class:`ValueError` before
        anything is opened.
        """
        data = escpos.encode_receipt(
            image,
            paper_width_dots=self._paper_width_dots,
            band_height=self._band_height,
            density=self._density,
            feed_lines=self._feed_lines,
            with_cut=self._with_cut,
        )
        attempt = 1
        while True:
            try:
                self._send(data)
            except OSError as error:
                _LOGGER.warning(
                    "printing over Bluetooth: attempt %d of %d failed: %s",
                    attempt,
                    self._attempts,
                    error,
                )
                if (
                    isinstance(error, PrintInterruptedError)
                    or attempt >= self._attempts
                    or not is_retryable(error)
                ):
                    raise
                self._sleep(self._retry_delay * 2 ** (attempt - 1))
                attempt += 1
                continue
            return len(data)

    def probe(self) -> None:
        """Connect and close again at once without sending; raise :class:`OSError` on failure."""
        self._wait_for_channel()
        connection = self._connect(self._address, self._channel, self._probe_timeout)
        self._close(connection)

    def _send(self, data: bytes) -> None:
        self._wait_for_channel()
        connection = self._connect(self._address, self._channel, self._connect_timeout)
        try:
            connection.sendall(data)
        except OSError as error:
            # Part of the data may have reached the printer: never send it again by itself.
            raise PrintInterruptedError(error.errno, error.strerror or str(error)) from error
        finally:
            self._close(connection)

    def _wait_for_channel(self) -> None:
        """Wait until the channel is free again after the last connection."""
        if self._closed_at is None:
            return
        wait = self._settle - (self._clock() - self._closed_at)
        if wait > 0:
            self._sleep(wait)

    def _close(self, connection: RfcommConnection) -> None:
        try:
            connection.close()
        except OSError:
            _LOGGER.debug("closing the Bluetooth connection failed", exc_info=True)
        finally:
            self._closed_at = self._clock()
