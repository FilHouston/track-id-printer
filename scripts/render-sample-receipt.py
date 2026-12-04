# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render the sample receipt shown in the README (docs/images/sample-receipt.png).

All content is invented. Run: python scripts/render-sample-receipt.py
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from track_id_printer.ticket import (
    QrMode,
    ReceiptContent,
    ReceiptLayout,
    ReceiptTrack,
    TrackField,
    render_receipt,
)

OUTPUT = Path(__file__).resolve().parent.parent / "docs" / "images" / "sample-receipt.png"


def main() -> None:
    """Render the sample receipt and write it as PNG."""
    logo = Image.new("L", (300, 90), 255)
    draw = ImageDraw.Draw(logo)
    draw.ellipse((10, 10, 80, 80), fill=0)
    draw.rectangle((100, 30, 290, 60), fill=0)
    content = ReceiptContent(
        tracks=(
            ReceiptTrack(
                title="Night Drive (Extended Mix)",
                artist="Example Artist",
                album="Synthetic Album",
                bpm=132.0,
                is_master=True,
            ),
            ReceiptTrack(title="Пример — Second Track", artist="Another Artist"),
        ),
        printed_at=datetime(2026, 12, 4, 23, 42),
        event_name="Example Night",
    )
    layout = ReceiptLayout(
        logo=logo,
        header_text="NOW PLAYING\n{event}",
        footer_text="Thanks for dancing",
        fields=frozenset({TrackField.ALBUM, TrackField.BPM}),
        qr_mode=QrMode.TEMPLATE,
        qr_url="https://www.example.org/search?q={artist}%20{title}",
        qr_show_url=False,
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    render_receipt(content, layout).save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()
