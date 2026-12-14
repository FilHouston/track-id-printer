# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Download of the device log (journal excerpt) for diagnosing a device without SSH.

The service reads the system journal as member of the group ``systemd-journal``.
The download needs a login like every other page: the guard of the application
sends everybody else to the login or first-run page.
"""

from __future__ import annotations

from typing import Final

from flask import Blueprint, Response
from flask.typing import ResponseReturnValue

from track_id_printer.setup_ui.app import services
from track_id_printer.update.commands import CommandRunner

device_log = Blueprint("device_log", __name__)

JOURNAL_TIMEOUT_S: Final = 20.0
"""Upper limit for one journalctl call."""
LOG_LINES: Final = 3000
KERNEL_LOG_LINES: Final = 500
LOG_UNITS: Final = (
    "track-id-printer.service",
    "tip-action@*.service",
    "tip-boot-guard*.service",
    "tip-rtc-load.service",
    "tip-wifi-off.service",
    "tip-bluetooth-on.service",
    "NetworkManager.service",
)
"""Units whose messages are part of the download (journalctl accepts patterns)."""
LOG_FILE_NAME: Final = "track-id-printer-log{suffix}.txt"
BOOTS: Final = {"current": ("0", ""), "previous": ("-1", "-previous-boot")}
"""Boot selector for journalctl and file name suffix, by URL part."""


def _journal(runner: CommandRunner, boot: str, *selection: str, lines: int) -> str:
    args = ["journalctl", "--no-pager", "-o", "short-iso", f"--boot={boot}", "-n", str(lines)]
    result = runner([*args, *selection], JOURNAL_TIMEOUT_S)
    if result.returncode != 0:
        detail = result.tail() or f"journalctl exited with status {result.returncode}"
        return f"(The log could not be read: {detail})\n"
    return result.stdout if result.stdout.endswith("\n") else result.stdout + "\n"


def collect_log(runner: CommandRunner, boot: str) -> str:
    """Return the device log of ``boot`` (``"0"`` current, ``"-1"`` previous) as text.

    Never raises: a journal that cannot be read is described in the text.
    """
    units = [part for unit in LOG_UNITS for part in ("-u", unit)]
    sections = (
        ("Services", _journal(runner, boot, *units, lines=LOG_LINES)),
        ("Kernel", _journal(runner, boot, "-k", lines=KERNEL_LOG_LINES)),
    )
    return "".join(f"===== {title} (boot {boot}) =====\n{text}\n" for title, text in sections)


@device_log.get("/log/<which>.txt")
def download(which: str) -> ResponseReturnValue:
    """Send the log of the current or the previous boot as a text attachment."""
    selected = BOOTS.get(which)
    if selected is None:
        return Response("This log does not exist.\n", status=404, mimetype="text/plain")
    boot, suffix = selected
    text = collect_log(services().log_runner, boot)
    return Response(
        text,
        mimetype="text/plain",
        headers={
            "Content-Disposition": f'attachment; filename="{LOG_FILE_NAME.format(suffix=suffix)}"'
        },
    )
