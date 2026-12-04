# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Uploaded logos and fonts: validation before anything is written, names, clean-up.

The name the browser sends is never used. A stored file gets a name made of a
fixed prefix, random hex digits and a suffix that follows from the *content*,
so no path or odd character from the client reaches the file system.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Final

from PIL import Image, ImageFont, UnidentifiedImageError

from track_id_printer.settings import Settings
from track_id_printer.settings.schema import FONT_SUFFIXES, LOGO_SUFFIXES, asset_name_problem
from track_id_printer.settings.transfer import (
    MAX_ASSETS_BYTES,
    MAX_FONT_BYTES,
    MAX_LOGO_BYTES,
    MAX_LOGO_PIXELS,
    referenced_assets,
)

LOGO_FORMATS: Final = {"PNG": ".png", "JPEG": ".jpg"}
"""Image formats the device decodes and the suffix stored for them.

SVG is not accepted: Pillow cannot draw it and a pure-Python SVG renderer that
is safe against hostile files and GPL-compatible is not available, so a vector
logo has to be exported as PNG first.
"""
_FONT_MAGIC: Final = {
    b"\x00\x01\x00\x00": ".ttf",
    b"true": ".ttf",
    b"OTTO": ".otf",
}
_FONT_SAMPLE: Final = "Ag"
_LOGO_PREFIX: Final = "logo-"
_FONT_PREFIX: Final = "font-"
_RANDOM_BYTES: Final = 6


class UploadError(ValueError):
    """An upload was rejected; the message is shown to the user."""


@dataclass(frozen=True, slots=True)
class ValidAsset:
    """A validated upload with the unique name it will be stored under."""

    name: str
    data: bytes


def read_limited(stream: object, limit: int) -> bytes:
    """Read at most ``limit`` bytes; more means the upload is too large."""
    read = getattr(stream, "read", None)
    if read is None:
        raise UploadError("Choose a file to upload.")
    data = bytes(read(limit + 1))
    if not data:
        raise UploadError("Choose a file to upload.")
    if len(data) > limit:
        raise UploadError(f"The file is larger than {limit // 1024} KiB.")
    return data


def validate_logo(data: bytes) -> ValidAsset:
    """Check a logo upload (PNG or JPEG, limited size and pixel count) and name it."""
    if len(data) > MAX_LOGO_BYTES:
        raise UploadError(f"The logo is larger than {MAX_LOGO_BYTES // 1024} KiB.")
    try:
        with Image.open(BytesIO(data), formats=tuple(LOGO_FORMATS)) as image:
            suffix = LOGO_FORMATS.get(image.format or "")
            if suffix is None:
                raise UploadError("The logo must be a PNG or JPEG image.")
            if image.width * image.height > MAX_LOGO_PIXELS:
                raise UploadError(
                    f"The logo has more than {MAX_LOGO_PIXELS // 1_000_000} million pixels. "
                    "Scale it down first."
                )
            image.load()
    except UploadError:
        raise
    except UnidentifiedImageError:
        if b"<svg" in data[:4096].lower():
            raise UploadError(
                "SVG logos are not supported on the device. Export the logo as PNG and upload that."
            ) from None
        raise UploadError("The file is not a usable PNG or JPEG image.") from None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise UploadError("The file is not a usable PNG or JPEG image.") from None
    return ValidAsset(_new_name(_LOGO_PREFIX, suffix), data)


def validate_font(data: bytes) -> ValidAsset:
    """Check a font upload (TrueType or OpenType, loadable by Pillow) and name it."""
    if len(data) > MAX_FONT_BYTES:
        raise UploadError(f"The font is larger than {MAX_FONT_BYTES // 1024} KiB.")
    suffix = _FONT_MAGIC.get(data[:4])
    if suffix is None:
        raise UploadError("The file is not a TrueType (.ttf) or OpenType (.otf) font.")
    try:
        font = ImageFont.truetype(BytesIO(data), 20)
        font.getlength(_FONT_SAMPLE)
        font.getmask(_FONT_SAMPLE)
    except (OSError, ValueError):
        raise UploadError("The font file cannot be loaded.") from None
    return ValidAsset(_new_name(_FONT_PREFIX, suffix), data)


def _new_name(prefix: str, suffix: str) -> str:
    return f"{prefix}{secrets.token_hex(_RANDOM_BYTES)}{suffix}"


def check_total_size(settings: Settings, assets_dir: Path, new: ValidAsset | None) -> None:
    """Reject an upload that would make all referenced assets exceed the total limit."""
    total = len(new.data) if new is not None else 0
    for name in referenced_assets(settings):
        if new is not None and name == new.name:
            continue
        try:
            total += (assets_dir / name).stat().st_size
        except OSError:
            continue
    if total > MAX_ASSETS_BYTES:
        raise UploadError(
            f"All logos and fonts together may use {MAX_ASSETS_BYTES // (1024 * 1024)} MiB. "
            "Remove one that is not needed first."
        )


def unreferenced_assets(settings: Settings, assets_dir: Path) -> tuple[str, ...]:
    """Names of asset files in the directory that no profile refers to.

    Only files that look like assets are listed, so nothing else that happens
    to live in the directory is ever removed.
    """
    keep = set(referenced_assets(settings))
    try:
        entries = sorted(assets_dir.iterdir())
    except OSError:
        return ()
    stale: list[str] = []
    for path in entries:
        name = path.name
        if name in keep or not path.is_file() or path.is_symlink():
            continue
        if asset_name_problem(name, LOGO_SUFFIXES + FONT_SUFFIXES) is None:
            stale.append(name)
    return tuple(stale)
