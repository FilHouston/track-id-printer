# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Conversion of settings to the objects the runtime code uses."""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageFont, UnidentifiedImageError

from track_id_printer.selection import SelectionSettings
from track_id_printer.settings.schema import LOGO_IMAGE_FORMATS, ReceiptProfile, Settings
from track_id_printer.ticket import ReceiptLayout

_LOGGER = logging.getLogger(__name__)
_MAX_LOGO_PIXELS = 4_000_000
_MAX_FONT_BYTES = 2 * 1024 * 1024


def to_selection_settings(settings: Settings) -> SelectionSettings:
    """Return the parameters of the selection rule (ADR 0013)."""
    behaviour = settings.behaviour
    return SelectionSettings(
        max_tracks=behaviour.max_tracks,
        min_percent=float(behaviour.mid_track_min_percent),
        max_percent=float(behaviour.mid_track_max_percent),
    )


def to_cooldown_s(settings: Settings) -> float:
    """Cooldown after a print in seconds."""
    return float(settings.behaviour.cooldown_s)


def to_event_name(settings: Settings) -> str:
    """Event name of the active profile, for the ``{event}`` placeholder."""
    return settings.receipt.active.event_name


def load_logo(assets_dir: Path | None, name: str | None) -> Image.Image | None:
    """Load a logo from the assets directory; ``None`` if absent or unreadable."""
    if assets_dir is None or name is None:
        return None
    try:
        with Image.open(assets_dir / name, formats=LOGO_IMAGE_FORMATS) as image:
            if image.width * image.height > _MAX_LOGO_PIXELS:
                _LOGGER.warning("logo %s is too large and is ignored", name)
                return None
            return image.copy()
    except (OSError, UnidentifiedImageError, ValueError) as error:
        _LOGGER.warning("logo %s cannot be loaded: %s", name, error)
        return None


def load_font_file(assets_dir: Path | None, name: str | None) -> bytes | None:
    """Read an uploaded font from the assets directory; ``None`` if absent or unusable."""
    if assets_dir is None or name is None:
        return None
    try:
        with (assets_dir / name).open("rb") as handle:
            data = handle.read(_MAX_FONT_BYTES + 1)
        if len(data) > _MAX_FONT_BYTES:
            _LOGGER.warning("font %s is too large and is ignored", name)
            return None
        ImageFont.truetype(BytesIO(data), 12)
    except OSError as error:
        _LOGGER.warning("font %s cannot be loaded: %s", name, error)
        return None
    return data


def to_receipt_layout(
    settings: Settings, assets_dir: Path | None = None, profile: ReceiptProfile | None = None
) -> ReceiptLayout:
    """Layout of the given profile (default: the active one) with the logo loaded.

    A missing or broken logo or font file results in a receipt without logo or
    with the bundled font instead of an error, so a damaged settings partition
    never stops printing. An uploaded font overrides the bundled font choice
    (the only bundled font is the default).
    """
    chosen = profile if profile is not None else settings.receipt.active
    return ReceiptLayout(
        paper_width_dots=settings.printer.paper_width_dots,
        logo=load_logo(assets_dir, chosen.logo_file),
        logo_mode=chosen.logo_mode,
        logo_threshold=chosen.logo_threshold,
        logo_width_percent=chosen.logo_width_percent,
        logo_invert=chosen.logo_invert,
        header_text=chosen.header_text,
        footer_text=chosen.footer_text,
        fields=chosen.track_fields,
        master_mark=chosen.master_mark,
        date_format=chosen.date_format,
        clock_24h=chosen.clock_24h,
        qr_mode=chosen.qr_mode,
        qr_url=chosen.qr_url,
        qr_size=chosen.qr_size,
        qr_show_url=chosen.qr_show_url,
        title_size=chosen.title_size,
        artist_size=chosen.artist_size,
        text_size=chosen.text_size,
        font_data=load_font_file(assets_dir, chosen.font_file),
        language=chosen.language,
    )
