# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Receipt previews: the print renderer applied to invented sample content."""

from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image

from track_id_printer.settings import ReceiptProfile, Settings, to_receipt_layout
from track_id_printer.ticket import (
    ReceiptContent,
    ReceiptTrack,
    TracklistEntry,
    render_receipt,
    render_tracklist,
)

SAMPLE_TRACKS = (
    ReceiptTrack(
        title="Sample Title One",
        artist="Example Artist One",
        album="Example Album",
        label="Example Label",
        genre="Techno",
        bpm=132.0,
        key="8A",
        year=2024,
        is_master=True,
    ),
    ReceiptTrack(
        title="Sample Title Two",
        artist="Example Artist Two",
        album="Another Album",
        label="Another Label",
        genre="House",
        bpm=131.5,
        key="9A",
        year=2023,
    ),
)
"""Two tracks, the first with the tempo-master mark, so the mark is visible."""


def _now(settings: Settings) -> datetime:
    """Local wall-clock time without time zone, as the receipt shows it."""
    try:
        zone = ZoneInfo(settings.system.time_zone)
    except (ValueError, OSError, ZoneInfoNotFoundError):
        return datetime.now()
    return datetime.now(zone).replace(tzinfo=None)


def receipt_preview(settings: Settings, assets_dir: Path, profile: ReceiptProfile) -> Image.Image:
    """Render the track receipt of ``profile`` with sample tracks."""
    layout = to_receipt_layout(settings, assets_dir, profile)
    content = ReceiptContent(
        tracks=SAMPLE_TRACKS, printed_at=_now(settings), event_name=profile.event_name
    )
    return render_receipt(content, layout)


def tracklist_preview(settings: Settings, assets_dir: Path, profile: ReceiptProfile) -> Image.Image:
    """Render the tracklist receipt of ``profile`` with as many sample entries as configured."""
    layout = to_receipt_layout(settings, assets_dir, profile)
    now = _now(settings)
    length = settings.tracklist.length
    entries = [
        TracklistEntry(
            played_at=now - timedelta(minutes=7 * number),
            title=f"Sample Title {number + 1}",
            artist=f"Example Artist {number + 1}",
        )
        for number in range(length)
    ]
    return render_tracklist(entries, layout, length, printed_at=now, event_name=profile.event_name)


def to_png(image: Image.Image) -> bytes:
    """Encode a rendered receipt as PNG."""
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
