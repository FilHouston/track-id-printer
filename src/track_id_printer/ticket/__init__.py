# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Receipt layout.

Turns selected tracks, a timestamp and the user settings (logo, header and
footer text, QR target) into a 1-bit raster image of the printer width.
"""

from track_id_printer.ticket.layout import (
    LABEL_LANGUAGES,
    MAX_TRACKLIST_LENGTH,
    MIN_TRACKLIST_LENGTH,
    PAPER_58MM_DOTS,
    PAPER_80MM_DOTS,
    LogoMode,
    QrMode,
    QrSize,
    ReceiptContent,
    ReceiptLayout,
    ReceiptTrack,
    TrackField,
    TracklistEntry,
    build_qr_url,
    fill_text_placeholders,
    prepare_logo,
    render_receipt,
    render_text_receipt,
    render_tracklist,
)

__all__ = [
    "LABEL_LANGUAGES",
    "MAX_TRACKLIST_LENGTH",
    "MIN_TRACKLIST_LENGTH",
    "PAPER_58MM_DOTS",
    "PAPER_80MM_DOTS",
    "LogoMode",
    "QrMode",
    "QrSize",
    "ReceiptContent",
    "ReceiptLayout",
    "ReceiptTrack",
    "TrackField",
    "TracklistEntry",
    "build_qr_url",
    "fill_text_placeholders",
    "prepare_logo",
    "render_receipt",
    "render_text_receipt",
    "render_tracklist",
]
