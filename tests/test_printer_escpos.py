# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Byte-exact tests for the ESC/POS encoder."""

from __future__ import annotations

import pytest
from PIL import Image

from track_id_printer.printer import escpos


def test_initialize_and_feed_and_cut() -> None:
    assert escpos.initialize() == b"\x1b@"
    assert escpos.feed(4) == b"\x1bd\x04"
    assert escpos.feed(0) == b""
    assert escpos.feed(999) == b"\x1bd\xff"
    assert escpos.cut() == b"\x1dV\x42\x00"


def test_density_is_encoded_and_clamped() -> None:
    assert escpos.print_density(escpos.PrintDensity(11, 80, 2)) == b"\x1b7\x0b\x50\x02"
    assert escpos.print_density(escpos.PrintDensity(-5, 300, 255)) == b"\x1b7\x00\xff\xff"


def test_black_is_one_and_msb_is_leftmost() -> None:
    image = Image.new("1", (8, 1), 1)
    image.putpixel((0, 0), 0)
    image.putpixel((7, 0), 0)
    data = escpos.raster_image(image, paper_width_dots=384)
    assert data == b"\x1dv0\x00\x01\x00\x01\x00" + b"\x81"


def test_width_not_multiple_of_eight_is_padded_white() -> None:
    image = Image.new("1", (10, 2), 0)  # all black
    data = escpos.raster_image(image, paper_width_dots=384)
    assert data == b"\x1dv0\x00\x02\x00\x02\x00" + b"\xff\xc0\xff\xc0"


def test_white_image_is_all_zero() -> None:
    data = escpos.raster_image(Image.new("1", (16, 3), 1), paper_width_dots=384)
    assert data[8:] == bytes(6)


def test_bands_split_with_remainder() -> None:
    image = Image.new("1", (8, 50), 1)
    image.putpixel((0, 49), 0)
    data = escpos.raster_image(image, paper_width_dots=384, band_height=24)
    header = b"\x1dv0\x00\x01\x00"
    first = header + b"\x18\x00" + bytes(24)
    second = header + b"\x18\x00" + bytes(24)
    third = header + b"\x02\x00" + b"\x00\x80"
    assert data == first + second + third


def test_band_height_larger_than_image_gives_one_band() -> None:
    data = escpos.raster_image(Image.new("1", (8, 5), 1), paper_width_dots=384, band_height=255)
    assert data == b"\x1dv0\x00\x01\x00\x05\x00" + bytes(5)


def test_full_width_header_has_48_bytes_per_row() -> None:
    data = escpos.raster_image(Image.new("1", (384, 1), 1), paper_width_dots=384)
    assert data[:8] == b"\x1dv0\x00\x30\x00\x01\x00"
    assert len(data) == 8 + 48


def test_too_wide_image_is_rejected() -> None:
    with pytest.raises(ValueError, match="wide"):
        escpos.raster_image(Image.new("1", (392, 1)), paper_width_dots=384)


@pytest.mark.parametrize("band_height", [0, 256, -1])
def test_invalid_band_height_is_rejected(band_height: int) -> None:
    with pytest.raises(ValueError, match="band height"):
        escpos.raster_image(Image.new("1", (8, 1)), paper_width_dots=384, band_height=band_height)


def test_other_modes_are_converted() -> None:
    rgb = Image.new("RGB", (8, 1), (255, 255, 255))
    rgb.putpixel((0, 0), (0, 0, 0))
    assert escpos.raster_image(rgb, paper_width_dots=384)[8:] == b"\x80"
    gray = Image.new("L", (8, 1), 255)
    gray.putpixel((7, 0), 10)
    assert escpos.raster_image(gray, paper_width_dots=384)[8:] == b"\x01"


def test_transparent_pixels_print_white() -> None:
    rgba = Image.new("RGBA", (8, 1), (0, 0, 0, 0))
    assert escpos.raster_image(rgba, paper_width_dots=384)[8:] == b"\x00"


def test_empty_image_has_no_raster() -> None:
    assert escpos.raster_image(Image.new("1", (8, 0)), paper_width_dots=384) == b""


def test_encode_receipt_order() -> None:
    image = Image.new("1", (8, 1), 1)
    density = escpos.PrintDensity(1, 2, 3)
    data = escpos.encode_receipt(
        image, paper_width_dots=384, density=density, feed_lines=3, with_cut=True
    )
    assert data == (
        b"\x1b@"
        + b"\x1b7\x01\x02\x03"
        + b"\x1dv0\x00\x01\x00\x01\x00\x00"
        + b"\x1bd\x03"
        + b"\x1dV\x42\x00"
    )
    minimal = escpos.encode_receipt(image, paper_width_dots=384, feed_lines=0)
    assert minimal == b"\x1b@" + b"\x1dv0\x00\x01\x00\x01\x00\x00"
