# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pure ESC/POS encoding: the few commands needed to print a raster receipt.

Every function returns bytes and touches no hardware (ADR 0012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PIL import Image

ESC: Final = 0x1B
GS: Final = 0x1D

MAX_BAND_HEIGHT: Final = 255
"""Largest band height; the printers in question reject more rows per command."""
DEFAULT_BAND_HEIGHT: Final = 128

_MAX_PARAMETER: Final = 255


@dataclass(frozen=True)
class PrintDensity:
    """Parameters of `ESC 7`; values are clamped to 0-255 when encoded.

    The usual printer defaults are 11 (heating dots, in units of 8 dots),
    80 (heating time, 10 us units) and 2 (heating interval, 10 us units).
    """

    heating_dots: int
    heating_time: int
    heating_interval: int


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def initialize() -> bytes:
    """Reset the printer to its power-on state (`ESC @`)."""
    return bytes((ESC, 0x40))


def print_density(density: PrintDensity) -> bytes:
    """Set heating dots, heating time and heating interval (`ESC 7 n1 n2 n3`)."""
    return bytes(
        (
            ESC,
            0x37,
            _clamp(density.heating_dots, 0, _MAX_PARAMETER),
            _clamp(density.heating_time, 0, _MAX_PARAMETER),
            _clamp(density.heating_interval, 0, _MAX_PARAMETER),
        )
    )


def feed(lines: int) -> bytes:
    """Feed the paper by `lines` lines (`ESC d n`); empty for zero, clamped to 255."""
    lines = _clamp(lines, 0, _MAX_PARAMETER)
    return bytes((ESC, 0x64, lines)) if lines else b""


def cut() -> bytes:
    """Feed to the cutting position and cut (`GS V 66 0`)."""
    return bytes((GS, 0x56, 66, 0))


def to_bilevel(image: Image.Image) -> Image.Image:
    """Return the image as mode "1"; transparent areas become white."""
    if image.mode == "1":
        return image
    if image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba)
    return image.convert("L").convert("1")


def _pack_rows(image: Image.Image) -> tuple[bytes, int]:
    """Pack a mode "1" image into printer rows: MSB leftmost, black is 1, padding is white."""
    width, height = image.size
    row_bytes = (width + 7) // 8
    # Pillow packs mode "1" row by row, MSB first, with white as 1; the printer wants black as 1.
    packed = bytearray(byte ^ 0xFF for byte in image.tobytes())
    padding = row_bytes * 8 - width
    if padding:
        mask = (0xFF << padding) & 0xFF
        for row in range(height):
            packed[row * row_bytes + row_bytes - 1] &= mask
    return bytes(packed), row_bytes


def raster_band(rows: bytes, row_bytes: int, band_rows: int) -> bytes:
    """Encode one band as `GS v 0 m xL xH yL yH d1...dk` with normal density (m = 0)."""
    if not 0 < row_bytes <= 0xFFFF:
        raise ValueError(f"row width of {row_bytes} bytes is out of range")
    if not 0 < band_rows <= MAX_BAND_HEIGHT:
        raise ValueError(f"band height of {band_rows} rows is out of range")
    if len(rows) != row_bytes * band_rows:
        raise ValueError("band data does not match the given dimensions")
    header = bytes(
        (GS, 0x76, 0x30, 0, row_bytes & 0xFF, row_bytes >> 8, band_rows & 0xFF, band_rows >> 8)
    )
    return header + rows


def raster_image(
    image: Image.Image,
    *,
    paper_width_dots: int,
    band_height: int = DEFAULT_BAND_HEIGHT,
) -> bytes:
    """Encode the image as a sequence of raster bands of at most `band_height` rows."""
    if not 0 < band_height <= MAX_BAND_HEIGHT:
        raise ValueError(f"band height must be 1-{MAX_BAND_HEIGHT}, got {band_height}")
    bilevel = to_bilevel(image)
    width, height = bilevel.size
    if width > paper_width_dots:
        raise ValueError(f"image is {width} dots wide, paper allows {paper_width_dots}")
    if width == 0 or height == 0:
        return b""
    packed, row_bytes = _pack_rows(bilevel)
    bands = []
    for top in range(0, height, band_height):
        count = min(band_height, height - top)
        chunk = packed[top * row_bytes : (top + count) * row_bytes]
        bands.append(raster_band(chunk, row_bytes, count))
    return b"".join(bands)


def encode_receipt(
    image: Image.Image,
    *,
    paper_width_dots: int,
    band_height: int = DEFAULT_BAND_HEIGHT,
    density: PrintDensity | None = None,
    feed_lines: int = 4,
    with_cut: bool = False,
) -> bytes:
    """Build the complete byte stream for one receipt."""
    parts = [initialize()]
    if density is not None:
        parts.append(print_density(density))
    parts.append(raster_image(image, paper_width_dots=paper_width_dots, band_height=band_height))
    parts.append(feed(feed_lines))
    if with_cut:
        parts.append(cut())
    return b"".join(parts)
