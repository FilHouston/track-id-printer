# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the serial printer with a fake transport, and an end-to-end stream check."""

from __future__ import annotations

from datetime import datetime

import pytest
from PIL import Image

from serial_fakes import RecordingTransport
from track_id_printer.printer import ReceiptPrinter, SerialPrinter, escpos
from track_id_printer.ticket import (
    ReceiptContent,
    ReceiptLayout,
    ReceiptTrack,
    render_receipt,
)


def image(height: int = 30) -> Image.Image:
    return Image.new("1", (384, height), 1)


def test_implements_protocol_and_returns_byte_count() -> None:
    transport = RecordingTransport()
    printer: ReceiptPrinter = SerialPrinter(open_transport=lambda: transport)
    assert printer.print_receipt(image()) == len(transport.stream)


def test_writes_stream_then_flushes_and_closes() -> None:
    transport = RecordingTransport()
    SerialPrinter(open_transport=lambda: transport, chunk_size=100_000).print_receipt(image())
    assert transport.stream == escpos.encode_receipt(image(), paper_width_dots=384)
    assert transport.events == ["write", "flush", "close"]


def test_chunking_and_delay_without_real_sleeping() -> None:
    transport = RecordingTransport()
    sleeps: list[float] = []
    printer = SerialPrinter(
        open_transport=lambda: transport, chunk_size=500, chunk_delay=0.05, sleep=sleeps.append
    )
    printer.print_receipt(image())
    assert len(transport.writes) > 2
    assert all(len(chunk) == 500 for chunk in transport.writes[:-1])
    assert 0 < len(transport.writes[-1]) <= 500
    assert sleeps == [0.05] * (len(transport.writes) - 1)


def test_no_delay_by_default() -> None:
    sleeps: list[float] = []
    printer = SerialPrinter(open_transport=RecordingTransport, chunk_size=10, sleep=sleeps.append)
    printer.print_receipt(image())
    assert sleeps == []


def test_port_is_closed_when_writing_fails() -> None:
    transport = RecordingTransport(fail_on_write=1)
    printer = SerialPrinter(open_transport=lambda: transport, chunk_size=100)
    with pytest.raises(OSError, match="write failed"):
        printer.print_receipt(image())
    assert transport.closed == 1
    assert transport.flushed == 0


def test_port_is_not_opened_for_invalid_image() -> None:
    opened: list[RecordingTransport] = []

    def opener() -> RecordingTransport:
        opened.append(RecordingTransport())
        return opened[-1]

    with pytest.raises(ValueError, match="wide"):
        SerialPrinter(open_transport=opener).print_receipt(Image.new("1", (400, 4)))
    assert opened == []


def test_port_is_opened_per_receipt() -> None:
    transports: list[RecordingTransport] = []

    def opener() -> RecordingTransport:
        transports.append(RecordingTransport())
        return transports[-1]

    printer = SerialPrinter(open_transport=opener)
    printer.print_receipt(image())
    printer.print_receipt(image())
    assert len(transports) == 2
    assert all(t.closed == 1 for t in transports)


def test_options_reach_the_stream() -> None:
    transport = RecordingTransport()
    printer = SerialPrinter(
        open_transport=lambda: transport,
        density=escpos.PrintDensity(11, 120, 2),
        feed_lines=6,
        with_cut=True,
        band_height=24,
        chunk_size=100_000,
    )
    printer.print_receipt(image(30))
    stream = transport.stream
    assert stream.startswith(b"\x1b@\x1b7\x0b\x78\x02")
    assert stream.endswith(b"\x1bd\x06\x1dV\x42\x00")
    assert stream.count(b"\x1dv0\x00\x30\x00") == 2


def test_invalid_settings_are_rejected() -> None:
    with pytest.raises(ValueError, match="chunk_size"):
        SerialPrinter(chunk_size=0)
    with pytest.raises(ValueError, match="chunk_delay"):
        SerialPrinter(chunk_delay=-1.0)
    with pytest.raises(ValueError, match="band_height"):
        SerialPrinter(band_height=0)


def test_end_to_end_rendered_receipt_stream() -> None:
    content = ReceiptContent(
        tracks=(ReceiptTrack(title="Strobe", artist="Example Artist"),),
        printed_at=datetime(2026, 12, 4, 23, 5),
    )
    receipt = render_receipt(content, ReceiptLayout())
    transport = RecordingTransport()
    SerialPrinter(open_transport=lambda: transport, band_height=100, feed_lines=4).print_receipt(
        receipt
    )

    stream = transport.stream
    assert stream.startswith(b"\x1b@\x1dv0\x00\x30\x00")
    assert stream.endswith(b"\x1bd\x04")
    # Walk the bands: each is a header plus 48 bytes per row, and the rows add up to the height.
    position, total_rows = 2, 0
    while position < len(stream) - 3:
        assert stream[position : position + 6] == b"\x1dv0\x00\x30\x00"
        rows = stream[position + 6] | (stream[position + 7] << 8)
        assert 0 < rows <= 100
        total_rows += rows
        position += 8 + 48 * rows
    assert position == len(stream) - 3
    assert total_rows == receipt.height
    assert any(stream[2:-3])
