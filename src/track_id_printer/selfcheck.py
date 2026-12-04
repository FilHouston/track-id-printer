# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""The self-check that an update runs before it is activated (ADR 0015).

It imports every module, loads the settings and renders a sample receipt. It
touches no hardware: no GPIO, no serial port, no network, no clock.
"""

from __future__ import annotations

import importlib
import pkgutil
from datetime import datetime
from pathlib import Path

import track_id_printer
from track_id_printer.settings import LoadStatus, SettingsStore, to_receipt_layout
from track_id_printer.ticket import ReceiptContent, ReceiptTrack, render_receipt


def run_self_check(settings_path: Path, assets_dir: Path | None = None) -> list[str]:
    """Return the problems found; an empty list means the check passed.

    A settings file that exists but cannot be read counts as a problem: the new
    version must read what the old one wrote.
    """
    problems: list[str] = []
    for module in pkgutil.walk_packages(track_id_printer.__path__, "track_id_printer."):
        try:
            importlib.import_module(module.name)
        except Exception as error:  # Any import failure is a finding, whatever its type.
            problems.append(f"import {module.name}: {type(error).__name__}: {error}")
    store = SettingsStore(settings_path, assets_dir=assets_dir)
    result = store.load()
    if result.status is LoadStatus.DEFAULTS_INVALID:
        problems.extend(f"settings: {problem}" for problem in result.problems)
    try:
        layout = to_receipt_layout(result.settings, store.assets_dir)
        content = ReceiptContent(
            tracks=(ReceiptTrack(title="Self check", artist="Sample"),),
            printed_at=datetime(2026, 1, 1, 12, 0),  # fixed sample time
        )
        render_receipt(content, layout)
    except Exception as error:
        problems.append(f"render: {type(error).__name__}: {error}")
    return problems
