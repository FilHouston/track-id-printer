# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the Bluetooth (RFCOMM) printer with a fake link and a fake clock."""

from __future__ import annotations

import errno
import socket
from typing import Any, ClassVar, cast

import pytest
from PIL import Image

from bluetooth_fakes import FakeRfcomm, FakeTime, busy, host_down
from serial_fakes import RecordingTransport
from track_id_printer.printer import (
    BluetoothPrinter,
    PrintInterruptedError,
    ProbedPrinter,
    ReceiptPrinter,
    SerialPrinter,
    UnconfiguredPrinter,
    escpos,
)
from track_id_printer.printer import bluetooth_printer as module
from track_id_printer.printer.bluetooth_printer import (
    CHANNEL_SETTLE_S,
    CONNECT_TIMEOUT_S,
    PRINT_ATTEMPTS,
    PROBE_TIMEOUT_S,
    RETRY_DELAY_S,
    PrinterNotConfiguredError,
    connect_rfcomm,
    is_bluetooth_address,
)

ADDRESS = "02:00:00:00:00:0A"


def image(height: int = 30) -> Image.Image:
    return Image.new("1", (384, height), 1)


def printer_with(
    *outcomes: OSError | tuple[str, OSError] | None,
) -> tuple[BluetoothPrinter, FakeRfcomm, FakeTime]:
    time = FakeTime()
    link = FakeRfcomm(*outcomes, time=time)
    printer = BluetoothPrinter(ADDRESS, connect=link, sleep=time.sleep, clock=time.clock)
    return printer, link, time


def test_implements_both_protocols_and_returns_byte_count() -> None:
    printer, link, _ = printer_with()
    as_receipt_printer: ReceiptPrinter = printer
    assert isinstance(printer, ProbedPrinter)
    assert as_receipt_printer.print_receipt(image()) == len(link.stream)
    assert printer.target == f"{ADDRESS}, channel 1"


def test_sends_the_escpos_stream_once_and_closes() -> None:
    printer, link, _ = printer_with()
    printer.print_receipt(image())
    assert link.stream == escpos.encode_receipt(image(), paper_width_dots=384)
    assert len(link.connections) == 1
    assert link.connections[0].closed == 1
    assert link.attempts[0][:3] == (ADDRESS, 1, CONNECT_TIMEOUT_S)


def test_print_options_reach_the_stream() -> None:
    time = FakeTime()
    link = FakeRfcomm(time=time)
    density = escpos.PrintDensity(7, 100, 2)
    printer = BluetoothPrinter(
        ADDRESS,
        channel=4,
        density=density,
        feed_lines=2,
        with_cut=True,
        connect=link,
        sleep=time.sleep,
        clock=time.clock,
    )
    printer.print_receipt(image())
    expected = escpos.encode_receipt(
        image(), paper_width_dots=384, density=density, feed_lines=2, with_cut=True
    )
    assert link.stream == expected
    assert link.attempts[0][1] == 4


def test_every_receipt_gets_a_fresh_connection() -> None:
    printer, link, time = printer_with()
    printer.print_receipt(image())
    time.now += 60
    printer.print_receipt(image())
    assert len(link.connections) == 2
    assert all(connection.closed == 1 for connection in link.connections)
    assert time.sleeps == []  # long enough apart: no waiting


def test_a_busy_channel_is_retried_after_a_pause() -> None:
    printer, link, time = printer_with(busy())
    printer.print_receipt(image())
    assert len(link.attempts) == 2
    assert time.sleeps == [RETRY_DELAY_S]
    assert link.stream == escpos.encode_receipt(image(), paper_width_dots=384)


def test_gives_up_after_the_last_attempt_and_raises_the_last_error() -> None:
    printer, link, time = printer_with(busy(), host_down(), host_down(), None)
    with pytest.raises(OSError) as raised:
        printer.print_receipt(image())
    assert raised.value.errno == errno.EHOSTDOWN
    assert len(link.attempts) == PRINT_ATTEMPTS == 3  # no fourth attempt
    assert link.connections == []
    assert time.sleeps == [RETRY_DELAY_S, 2 * RETRY_DELAY_S]  # 2 s, then 4 s


def test_the_worst_case_stays_well_below_the_budget() -> None:
    worst = PRINT_ATTEMPTS * CONNECT_TIMEOUT_S + sum(
        RETRY_DELAY_S * 2**n for n in range(PRINT_ATTEMPTS - 1)
    )
    assert worst < 45


@pytest.mark.parametrize(
    "code",
    [errno.EHOSTDOWN, errno.EBUSY, errno.ETIMEDOUT, errno.ECONNREFUSED],
)
def test_transient_errors_are_retried(code: int) -> None:
    printer, link, _ = printer_with(OSError(code, "transient"), OSError(code, "transient"), None)
    printer.print_receipt(image())
    assert len(link.attempts) == 3


def test_a_timeout_without_errno_is_retried() -> None:
    printer, link, _ = printer_with(TimeoutError("timed out"), None)
    printer.print_receipt(image())
    assert len(link.attempts) == 2


def test_an_error_that_cannot_pass_is_raised_at_once() -> None:
    printer, link, time = printer_with(OSError(errno.EACCES, "Permission denied"), None)
    with pytest.raises(OSError, match="Permission denied"):
        printer.print_receipt(image())
    assert len(link.attempts) == 1
    assert time.sleeps == []


def test_a_failed_send_is_not_repeated_by_itself() -> None:
    # Part of the receipt may be on paper already: a retry would print a duplicate.
    printer, link, time = printer_with(("send", OSError(errno.ECONNRESET, "reset")), None)
    with pytest.raises(PrintInterruptedError) as raised:
        printer.print_receipt(image())
    assert raised.value.errno == errno.ECONNRESET
    assert len(link.attempts) == 1
    assert link.connections[0].closed == 1
    assert time.sleeps == []


def test_a_timeout_while_sending_is_not_repeated_either() -> None:
    printer, link, _ = printer_with(("send", TimeoutError("timed out")), None)
    with pytest.raises(PrintInterruptedError):
        printer.print_receipt(image())
    assert len(link.attempts) == 1


def test_a_connect_failure_is_no_interruption() -> None:
    printer, _, _ = printer_with(host_down(), host_down(), host_down())
    with pytest.raises(OSError) as raised:
        printer.print_receipt(image())
    assert not isinstance(raised.value, PrintInterruptedError)


def test_waits_until_the_channel_is_free_after_a_probe() -> None:
    printer, link, time = printer_with()
    printer.probe()
    time.now += 0.5
    printer.print_receipt(image())
    assert time.sleeps == [pytest.approx(CHANNEL_SETTLE_S - 0.5)]
    assert link.attempts[1][3] - link.attempts[0][3] >= CHANNEL_SETTLE_S


def test_probe_connects_with_the_short_timeout_and_sends_nothing() -> None:
    printer, link, _ = printer_with()
    printer.probe()
    assert link.attempts[0][:3] == (ADDRESS, 1, PROBE_TIMEOUT_S)
    assert link.connections[0].sent == []
    assert link.connections[0].closed == 1


def test_probe_raises_when_the_printer_cannot_be_reached() -> None:
    printer, link, time = printer_with(host_down())
    with pytest.raises(OSError, match="Host is down"):
        printer.probe()
    assert len(link.attempts) == 1  # a probe is never retried
    assert time.sleeps == []


def test_a_failing_close_is_not_an_error() -> None:
    printer, link, _ = printer_with()

    def broken_close() -> None:
        raise OSError("already gone")

    original = link.__call__

    def connect(address: str, channel: int, timeout: float) -> Any:
        connection = original(address, channel, timeout)
        connection.close = broken_close  # type: ignore[method-assign]
        return connection

    printer._connect = connect
    assert printer.print_receipt(image()) > 0


def test_nothing_is_opened_for_an_image_that_does_not_fit() -> None:
    printer, link, _ = printer_with()
    with pytest.raises(ValueError, match="wide"):
        printer.print_receipt(Image.new("1", (400, 4)))
    assert link.attempts == []


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"address": "02:00:00:00:00"}, "not a Bluetooth address"),
        ({"address": "02:00:00:00:00:0a"}, "not a Bluetooth address"),
        ({"channel": 0}, "channel"),
        ({"channel": 31}, "channel"),
        ({"attempts": 0}, "attempts"),
        ({"band_height": 256}, "band_height"),
    ],
)
def test_invalid_settings_are_refused(kwargs: dict[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {"address": ADDRESS, **kwargs}
    address = arguments.pop("address")
    with pytest.raises(ValueError, match=message):
        BluetoothPrinter(address, **arguments)


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        ("AA:BB:CC:DD:EE:FF", True),
        ("02:00:00:00:00:0A", True),
        ("aa:bb:cc:dd:ee:ff", False),
        ("AA-BB-CC-DD-EE-FF", False),
        ("AA:BB:CC:DD:EE", False),
        ("AA:BB:CC:DD:EE:FF\n", False),
        ("", False),
    ],
)
def test_address_format(text: str, valid: bool) -> None:
    assert is_bluetooth_address(text) is valid


def test_unconfigured_printer_is_never_reachable() -> None:
    printer = UnconfiguredPrinter()
    assert isinstance(printer, ProbedPrinter)
    with pytest.raises(PrinterNotConfiguredError, match="no Bluetooth printer address"):
        printer.probe()
    with pytest.raises(OSError):
        printer.print_receipt(image())


# --- the real socket function, with a fake socket ---------------------------------------


class FakeSocket:
    instances: ClassVar[list[FakeSocket]] = []

    def __init__(self, family: int, kind: int, protocol: int, *, fail: OSError | None) -> None:
        self.args = (family, kind, protocol)
        self.timeouts: list[float] = []
        self.connected_to: tuple[str, int] | None = None
        self.closed = False
        self._fail = fail
        FakeSocket.instances.append(self)

    def settimeout(self, value: float) -> None:
        self.timeouts.append(value)

    def connect(self, address: tuple[str, int]) -> None:
        if self._fail is not None:
            raise self._fail
        self.connected_to = address

    def close(self) -> None:
        self.closed = True


def _patch_socket(monkeypatch: pytest.MonkeyPatch, fail: OSError | None) -> None:
    FakeSocket.instances = []
    monkeypatch.setattr(socket, "AF_BLUETOOTH", 31, raising=False)
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    monkeypatch.setattr(socket, "socket", lambda *args: FakeSocket(*args, fail=fail))


def test_connect_rfcomm_opens_an_rfcomm_stream_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_socket(monkeypatch, None)
    connection = connect_rfcomm(ADDRESS, 1, 3.0)
    (sock,) = FakeSocket.instances
    assert cast(object, connection) is sock
    assert sock.args == (31, socket.SOCK_STREAM, 3)
    assert sock.connected_to == (ADDRESS, 1)
    assert sock.timeouts == [3.0, module.SEND_TIMEOUT_S]
    assert not sock.closed


def test_connect_rfcomm_closes_the_socket_when_connecting_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_socket(monkeypatch, host_down())
    with pytest.raises(OSError, match="Host is down"):
        connect_rfcomm(ADDRESS, 1, 3.0)
    assert FakeSocket.instances[0].closed


def test_connect_rfcomm_without_bluetooth_support_is_an_os_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(socket, "AF_BLUETOOTH", raising=False)
    with pytest.raises(OSError, match="no Bluetooth socket support"):
        connect_rfcomm(ADDRESS, 1, 3.0)


# --- the serial printer can be probed as well -------------------------------------------


def test_serial_printer_probe_opens_and_closes_the_port() -> None:
    transport = RecordingTransport()
    printer = SerialPrinter(port="/dev/ttyUSB0", open_transport=lambda: transport)
    assert isinstance(printer, ProbedPrinter)
    printer.probe()
    assert transport.events == ["close"]
    assert printer.target == "/dev/ttyUSB0 at 9600 baud"


def test_serial_printer_probe_fails_when_the_port_cannot_be_opened() -> None:
    def missing() -> RecordingTransport:
        raise FileNotFoundError(errno.ENOENT, "No such file or directory", "/dev/ttyUSB0")

    with pytest.raises(OSError):
        SerialPrinter(open_transport=missing).probe()
