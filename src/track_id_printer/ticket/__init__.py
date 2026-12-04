# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Receipt layout.

Turns selected tracks, a timestamp and the user settings (logo, header and
footer text, QR target) into a 1-bit raster image of the printer width.
"""

from track_id_printer.ticket.layout import (
    PAPER_58MM_DOTS,
    PAPER_80MM_DOTS,
    LogoMode,
    QrMode,
    QrSize,
    ReceiptContent,
    ReceiptLayout,
    ReceiptTrack,
    TrackField,
    build_qr_url,
    fill_text_placeholders,
    prepare_logo,
    render_receipt,
)

__all__ = [
    "PAPER_58MM_DOTS",
    "PAPER_80MM_DOTS",
    "LogoMode",
    "QrMode",
    "QrSize",
    "ReceiptContent",
    "ReceiptLayout",
    "ReceiptTrack",
    "TrackField",
    "build_qr_url",
    "fill_text_placeholders",
    "prepare_logo",
    "render_receipt",
]
