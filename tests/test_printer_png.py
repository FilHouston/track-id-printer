# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the PNG simulation printer."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from track_id_printer.printer import PngPrinter, ReceiptPrinter

FIXED_TIME = datetime(2026, 12, 4, 23, 5, 9, tzinfo=UTC)


def sample(width: int = 384, height: int = 40) -> Image.Image:
    image = Image.new("1", (width, height), 1)
    image.putpixel((3, 3), 0)
    return image


def test_writes_a_readable_png(tmp_path: Path) -> None:
    printer = PngPrinter(tmp_path, clock=lambda: FIXED_TIME)
    path = printer.print_receipt(sample())
    assert path.parent == tmp_path
    assert path.name == "receipt-20261204-230509-0001.png"
    with Image.open(path) as reopened:
        assert reopened.mode == "1"
        assert reopened.size == (384, 40)
        assert reopened.getpixel((3, 3)) == 0


def test_creates_missing_directory(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b"
    path = PngPrinter(target).print_receipt(sample())
    assert path.is_file()


def test_never_overwrites_files_with_the_same_timestamp(tmp_path: Path) -> None:
    printer = PngPrinter(tmp_path, clock=lambda: FIXED_TIME)
    first = printer.print_receipt(sample())
    second = printer.print_receipt(sample(height=80))
    assert first != second
    assert len(list(tmp_path.glob("*.png"))) == 2
    with Image.open(first) as image:
        assert image.height == 40


def test_a_new_printer_skips_existing_files(tmp_path: Path) -> None:
    paths = {
        PngPrinter(tmp_path, clock=lambda: FIXED_TIME).print_receipt(sample()) for _ in range(3)
    }
    assert len(paths) == 3
    assert len(list(tmp_path.glob("*.png"))) == 3


def test_png_printer_implements_the_protocol(tmp_path: Path) -> None:
    printer: ReceiptPrinter = PngPrinter(tmp_path)
    result = printer.print_receipt(sample())
    assert isinstance(result, Path)
