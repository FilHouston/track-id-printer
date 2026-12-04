# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the web interface needs to install an update bundle (ADR 0015).

The web interface does not know how a bundle is verified or installed; the
device service hands it an :class:`UpdateSupport` with three functions. Without
one the System page has no update form.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Final

from track_id_printer.update.apply import ApplyResult
from track_id_printer.update.bundle import MAX_BUNDLE_BYTES

QUIET_PERIOD_S: Final = 60.0
"""An update is refused if a Pro DJ Link device was seen on Ethernet within this time."""

BUNDLE_SUFFIX: Final = ".tipbundle"
_CHUNK: Final = 1024 * 1024


@dataclass(frozen=True, slots=True)
class UpdateSupport:
    """Hooks and limits for the update form."""

    apply: Callable[[Path], ApplyResult]
    """Verify and install the bundle file; raises ``UpdateRejected`` or ``UpdateFailed``."""
    dj_link_seen_within: Callable[[float], bool]
    """Whether a Pro DJ Link device was seen on Ethernet within the given seconds."""
    request_reboot: Callable[[], None]
    """Reboot the device shortly from now; raises ``OSError`` if that is not possible."""
    max_bytes: int = MAX_BUNDLE_BYTES
    work_dir: Path | None = None
    """Where the upload is stored while it is checked (default: the temporary directory)."""
    lock: threading.Lock = field(default_factory=threading.Lock, compare=False)
    """Held while an update runs; there is never more than one."""


class UploadTooLargeError(ValueError):
    """The upload is larger than the limit."""


def save_upload(source: IO[bytes], target: Path, max_bytes: int) -> int:
    """Copy ``source`` to ``target`` in chunks and return the size.

    Raises :class:`UploadTooLargeError` as soon as the limit is exceeded; the
    partial file is left for the caller's temporary directory to remove.
    """
    size = 0
    with target.open("wb") as handle:
        while chunk := source.read(_CHUNK):
            size += len(chunk)
            if size > max_bytes:
                raise UploadTooLargeError(
                    f"The file is larger than {max_bytes // (1024 * 1024)} MiB"
                )
            handle.write(chunk)
    return size
