# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""What this device offers to an update bundle (the ``target`` of the manifest)."""

from __future__ import annotations

import platform
import sys
from typing import Final

from track_id_printer.update.manifest import Target

IMAGE_API: Final = 1
"""Raised by the image build when the application needs something new from the image."""

MANYLINUX: Final = "manylinux_2_28"
"""Wheel platform generation the release build produces (Bookworm has glibc 2.36)."""


def device_target() -> Target:
    """Return the target of the running interpreter and image.

    The Python tag follows the interpreter (``cp311`` on Raspberry Pi OS
    Bookworm), the platform tag its CPU (``manylinux_2_28_aarch64`` on the Pi).
    """
    python_tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    return Target(python_tag, f"{MANYLINUX}_{platform.machine()}", IMAGE_API)
